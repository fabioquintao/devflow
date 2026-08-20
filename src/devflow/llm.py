"""O "motor" do agente: quem efetivamente raciocina.

Os nós do grafo não conhecem a Anthropic nem o LangChain — eles conhecem a
interface `Motor`, com três operações: `triar`, `planejar` e `revisar`. Duas
implementações:

* `MotorClaude`   — usa Claude via `langchain-anthropic`, com saída estruturada
                    (o modelo é obrigado a responder no formato Pydantic).
* `MotorSimulado` — heurísticas determinísticas, sem rede. Serve para rodar o
                    grafo, os guardrails e a aprovação humana sem chave de API,
                    e para testar o fluxo em CI.

Trocar de motor não muda uma linha do grafo.
"""

from __future__ import annotations

import json
from typing import List, Protocol

from .config import CONFIG_MODELO
from .models import Issue, PassoPlano, Plano, Revisao, Triagem
from .prompts import (
    SISTEMA_PLANO,
    SISTEMA_REVISAO,
    SISTEMA_TRIAGEM,
    prompt_plano,
    prompt_revisao,
    prompt_triagem,
)
from .state import TrechoRAG


class Motor(Protocol):
    """Contrato mínimo que qualquer cérebro do DevFlow precisa cumprir."""

    nome: str

    def triar(self, issue: Issue, contexto: List[TrechoRAG]) -> Triagem: ...

    def planejar(
        self,
        issue: Issue,
        contexto: List[TrechoRAG],
        triagem: Triagem,
        feedback: str | None,
    ) -> Plano: ...

    def revisar(
        self, issue: Issue, contexto: List[TrechoRAG], triagem: Triagem, plano: Plano
    ) -> Revisao: ...


# --------------------------------------------------------------------------- #
# Motor real
# --------------------------------------------------------------------------- #


class MotorClaude:
    """Implementação com Claude.

    `with_structured_output(Schema)` faz o LangChain declarar o schema Pydantic
    como uma ferramenta e forçar o modelo a preenchê-la, devolvendo já a
    instância validada. É isso que garante que `triagem.severidade` só possa ser
    um dos valores do Literal — o parsing de texto livre some do código.
    """

    nome = "claude"

    def __init__(self, modelo: str | None = None, max_tokens: int | None = None) -> None:
        # Import tardio: quem roda em modo simulado não precisa ter o pacote.
        from langchain_anthropic import ChatAnthropic

        self._llm = ChatAnthropic(
            model=modelo or CONFIG_MODELO.nome,
            max_tokens=max_tokens or CONFIG_MODELO.max_tokens,
            # Não configuramos `thinking`: no Claude Opus 5 o raciocínio já vem
            # ligado por padrão e `max_tokens` cobre raciocínio + resposta.
            # (Em Amazon Bedrock, saída estruturada com tool_choice forçado exige
            #  thinking desligado; na API da Anthropic não é necessário.)
        )

    def _chamar(self, schema, sistema: str, usuario: str):
        from langchain_core.messages import HumanMessage, SystemMessage

        estruturado = self._llm.with_structured_output(schema)
        return estruturado.invoke(
            [SystemMessage(content=sistema), HumanMessage(content=usuario)]
        )

    def triar(self, issue: Issue, contexto: List[TrechoRAG]) -> Triagem:
        return self._chamar(Triagem, SISTEMA_TRIAGEM, prompt_triagem(issue, contexto))

    def planejar(self, issue, contexto, triagem, feedback):
        usuario = prompt_plano(
            issue, contexto, triagem.model_dump_json(indent=2), feedback
        )
        return self._chamar(Plano, SISTEMA_PLANO, usuario)

    def revisar(self, issue, contexto, triagem, plano):
        usuario = prompt_revisao(
            issue,
            contexto,
            triagem.model_dump_json(indent=2),
            plano.model_dump_json(indent=2),
        )
        return self._chamar(Revisao, SISTEMA_REVISAO, usuario)


# --------------------------------------------------------------------------- #
# Motor simulado (offline)
# --------------------------------------------------------------------------- #

_TERMOS_BUG = ("erro", "bug", "falha", "não funciona", "duas vezes", "incorret", "defeito")
_TERMOS_GRAVES = ("prejuízo", "prejuizo", "cobrado", "pedidos afetados", "financeir",
                  "vazamento", "indisponib")


class MotorSimulado:
    """Gera saídas plausíveis e determinísticas a partir da issue e do contexto.

    Não é um modelo: é um conjunto de regras. Existe para que o grafo, os
    guardrails e o ponto de parada humano possam ser demonstrados e testados sem
    chave de API e sem variação entre execuções.
    """

    nome = "simulado"

    @staticmethod
    def _ids(contexto: List[TrechoRAG], quantos: int = 3) -> List[str]:
        return [t["id"] for t in contexto[:quantos]]

    def triar(self, issue: Issue, contexto: List[TrechoRAG]) -> Triagem:
        texto = f"{issue.titulo} {issue.descricao}".lower()
        tipo = "bug" if any(t in texto for t in _TERMOS_BUG) else "feature"
        severidade = "alta" if any(t in texto for t in _TERMOS_GRAVES) else "media"
        prioridade = {"critica": "P0", "alta": "P1", "media": "P2", "baixa": "P3"}[severidade]

        # Componentes: nomes de serviço que aparecem tanto na issue quanto na base.
        candidatos = ["pricing-service", "checkout-api", "checkout-web", "payment-gateway"]
        corpus = texto + " " + " ".join(t["texto"].lower() for t in contexto)
        componentes = [c for c in candidatos if c in corpus] or ["a definir"]

        return Triagem(
            tipo=tipo,
            severidade=severidade,
            prioridade=prioridade,
            componentes=componentes,
            esforco="M",
            justificativa=(
                f"Classificada como {tipo} de severidade {severidade}: o relato indica "
                "erro de cálculo visível ao cliente com impacto financeiro, o que a "
                "política de engenharia enquadra como severidade alta e prioridade "
                f"{prioridade}. Componentes prováveis: {', '.join(componentes)}."
            ),
            fontes=self._ids(contexto, 2),
        )

    def planejar(self, issue, contexto, triagem, feedback):
        ids = issue.ids_criterios()
        passos: List[PassoPlano] = [
            PassoPlano(
                ordem=1,
                titulo="Reproduzir o defeito em teste automatizado",
                detalhe=(
                    "Escrever um teste que percorra o cenário descrito na issue e "
                    "falhe antes da correção, seguindo o padrão de teste de "
                    "regressão de preço da base de conhecimento."
                ),
                criterios_atendidos=[ids[-1]] if ids else [],
            )
        ]
        for posicao, (cid, criterio) in enumerate(
            zip(ids, issue.criterios_aceite), start=2
        ):
            passos.append(
                PassoPlano(
                    ordem=posicao,
                    titulo=f"Atender {cid}",
                    detalhe=(
                        f"Implementar e verificar o comportamento: {criterio} "
                        "Usar os componentes indicados na triagem "
                        f"({', '.join(triagem.componentes)})."
                    ),
                    criterios_atendidos=[cid],
                )
            )

        resumo = (
            f"Corrigir '{issue.titulo}' em {', '.join(triagem.componentes)}, "
            "com teste de regressão que falhe antes da correção e liberação "
            "protegida por feature flag."
        )
        if feedback:
            resumo += f" Replanejado após revisão: {feedback}"

        return Plano(
            resumo=resumo,
            passos=passos,
            testes=[
                "Teste unitário reproduzindo o cenário exato da issue",
                "Teste do caminho de recálculo disparado por mudança de estado",
                "Teste de regressão para os cenários mínimos da base de conhecimento",
            ],
            riscos=[
                "Mudança em regra de preço exige revisão do time de Pagamentos",
                "Liberação deve ser gradual por feature flag",
            ],
            fontes=self._ids(contexto, 3),
        )

    def revisar(self, issue, contexto, triagem, plano) -> Revisao:
        esperados = set(issue.ids_criterios())
        cobertos = {c for p in plano.passos for c in p.criterios_atendidos}
        faltando = sorted(esperados - cobertos)
        problemas = []
        if faltando:
            problemas.append("critérios sem passo correspondente: " + ", ".join(faltando))
        if not plano.testes:
            problemas.append("plano sem teste declarado")
        return Revisao(
            aprovado=not problemas,
            nota=9 if not problemas else 5,
            problemas=problemas,
            sugestoes=["Confirmar o nome da feature flag com o time de Pagamentos"],
        )


# --------------------------------------------------------------------------- #
# Fábrica
# --------------------------------------------------------------------------- #


def criar_motor(simulado: bool = False) -> Motor:
    """Escolhe o motor e valida a credencial antes de qualquer chamada.

    A validação é de forma, não de validade: dá para saber de graça que
    `sk-ant-...` é o placeholder do `.env.example`, e falhar aqui com uma
    mensagem clara vale mais do que um 401 no meio da execução do grafo.
    """
    import os

    if simulado:
        return MotorSimulado()

    chave = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    if not chave:
        raise RuntimeError(
            "ANTHROPIC_API_KEY não definida.\n"
            "  Preencha a chave no arquivo .env (veja .env.example) "
            "ou rode com --simulado."
        )
    if "..." in chave or len(chave) < 40:
        raise RuntimeError(
            "ANTHROPIC_API_KEY parece ser um placeholder, não uma chave real.\n"
            f"  Valor atual começa com '{chave[:12]}' e tem {len(chave)} caracteres.\n"
            "  Substitua pela chave de console.anthropic.com no seu .env "
            "ou rode com --simulado."
        )
    return MotorClaude()


def json_compacto(obj) -> str:
    """Serialização estável usada nos logs e no dossiê."""
    if hasattr(obj, "model_dump"):
        obj = obj.model_dump()
    return json.dumps(obj, ensure_ascii=False, indent=2)
