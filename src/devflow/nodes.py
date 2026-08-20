"""Os nós do grafo.

Cada função aqui é um passo do DevFlow. O contrato do LangGraph é sempre o
mesmo: recebe o estado e devolve um dicionário com as chaves que mudaram.

As dependências externas (o motor de LLM e a base de conhecimento) entram por
parâmetro; `graph.py` amarra tudo com `functools.partial`. Isso mantém os nós
testáveis isoladamente e livres de estado global.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

from langgraph.types import interrupt

from .config import CONSULTA_POLITICA, MAX_CICLOS_REVISAO, TOP_K_POLITICA, TOP_K_RAG
from .guardrails import guardrail_de_entrada, guardrail_de_saida
from .llm import Motor
from .models import DecisaoHumana, Issue, Plano, ResultadoGuardrail, Triagem
from .rag import BaseConhecimento
from .state import EstadoDevFlow


def _agora() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _log(mensagem: str) -> List[str]:
    return [f"[{_agora()}] {mensagem}"]


# --------------------------------------------------------------------------- #
# 1. Guardrail de entrada
# --------------------------------------------------------------------------- #


def no_guardrail_entrada(estado: EstadoDevFlow) -> Dict[str, Any]:
    """Primeira barreira: valida esquema, bloqueia segredo/injeção e mascara PII.

    Roda ANTES de qualquer chamada de modelo — uma issue maliciosa é rejeitada
    sem custo de token e sem nunca entrar em um prompt.
    """
    # No CLI a chave sempre existe; no LangGraph Studio é comum colar o JSON da
    # issue sem o invólucro `issue_bruta`, e o `input_schema` descarta as chaves
    # que não reconhece. Sem esta guarda, isso vira um KeyError e a interface só
    # mostra "Error running graph".
    issue_bruta = estado.get("issue_bruta")
    if not isinstance(issue_bruta, dict) or not issue_bruta:
        veredito = ResultadoGuardrail(
            aprovado=False,
            violacoes=[
                "entrada vazia ou fora do formato: esperava um objeto na chave "
                "`issue_bruta`. No Studio, o valor de entrada deve ser "
                '{"issue_bruta": { ...conteúdo do arquivo da issue... }} — colar '
                "o JSON da issue direto, sem esse invólucro, faz o schema de "
                "entrada descartá-lo."
            ],
        )
        return {
            "guardrail_entrada": veredito.model_dump(),
            "status": "bloqueado_na_entrada",
            "log": _log("guardrail de entrada: REPROVADO — entrada malformada"),
        }

    veredito, issue_saneada = guardrail_de_entrada(issue_bruta)

    atualizacao: Dict[str, Any] = {
        "guardrail_entrada": veredito.model_dump(),
        "log": _log(
            "guardrail de entrada: "
            + ("aprovado" if veredito.aprovado else "REPROVADO")
            + (f" — {len(veredito.avisos)} aviso(s)" if veredito.avisos else "")
        ),
    }
    if veredito.aprovado:
        atualizacao["issue"] = issue_saneada
        atualizacao["status"] = "em_analise"
    else:
        atualizacao["status"] = "bloqueado_na_entrada"
    return atualizacao


def rota_apos_guardrail_entrada(estado: EstadoDevFlow) -> str:
    """Aresta condicional: segue para o RAG ou encerra imediatamente."""
    return "recuperar_contexto" if estado["guardrail_entrada"]["aprovado"] else "encerrar"


# --------------------------------------------------------------------------- #
# 2. RAG local
# --------------------------------------------------------------------------- #


def no_recuperar_contexto(estado: EstadoDevFlow, base: BaseConhecimento) -> Dict[str, Any]:
    """Busca na base local os trechos que sustentam triagem e plano.

    Duas consultas, não uma:

    1. o texto da própria issue, que traz o contexto técnico do problema;
    2. uma consulta fixa pela política de classificação, que a triagem sempre
       precisa mas que jamais seria recuperada por similaridade — o usuário não
       escreve "severidade" nem "esforço" ao relatar um bug.

    Recuperar por intenção, e não só por similaridade com a pergunta, é o que
    evita o agente classificar "no achismo" com a base ali do lado.
    """
    issue = Issue.model_validate(estado["issue"])
    consulta = " ".join([issue.titulo, issue.descricao, *issue.criterios_aceite])

    trechos = base.buscar(consulta, k=TOP_K_RAG)
    vistos = {t["id"] for t in trechos}
    for trecho in base.buscar(CONSULTA_POLITICA, k=TOP_K_POLITICA):
        if trecho["id"] not in vistos:
            trechos.append(trecho)
            vistos.add(trecho["id"])

    return {
        "contexto": trechos,
        "log": _log(
            f"RAG: {len(trechos)} trecho(s) recuperado(s) — "
            + ", ".join(t["id"] for t in trechos)
        ),
    }


# --------------------------------------------------------------------------- #
# 3. Triagem
# --------------------------------------------------------------------------- #


def no_triar(estado: EstadoDevFlow, motor: Motor) -> Dict[str, Any]:
    issue = Issue.model_validate(estado["issue"])
    triagem = motor.triar(issue, estado.get("contexto", []))
    return {
        "triagem": triagem.model_dump(),
        "log": _log(
            f"triagem: {triagem.tipo} / severidade {triagem.severidade} / "
            f"{triagem.prioridade} / esforço {triagem.esforco}"
        ),
    }


# --------------------------------------------------------------------------- #
# 4. Plano
# --------------------------------------------------------------------------- #


def no_planejar(estado: EstadoDevFlow, motor: Motor) -> Dict[str, Any]:
    """Gera (ou regera) o plano técnico.

    Este nó é o alvo de todos os laços de correção: o revisor automático, o
    guardrail de saída e a pessoa revisora podem devolver o fluxo para cá,
    sempre acompanhados de um `feedback` que entra no prompt.
    """
    issue = Issue.model_validate(estado["issue"])
    triagem = Triagem.model_validate(estado["triagem"])
    feedback = estado.get("feedback")

    plano = motor.planejar(issue, estado.get("contexto", []), triagem, feedback)
    ciclos = estado.get("ciclos", 0) + 1

    return {
        "plano": plano.model_dump(),
        "ciclos": ciclos,
        "feedback": None,  # consumido
        "log": _log(
            f"plano (ciclo {ciclos}): {len(plano.passos)} passo(s), "
            f"{len(plano.testes)} teste(s)"
        ),
    }


# --------------------------------------------------------------------------- #
# 5. Revisão automática
# --------------------------------------------------------------------------- #


def no_revisar(estado: EstadoDevFlow, motor: Motor) -> Dict[str, Any]:
    """Crítico automático: um segundo olhar antes de gastar o tempo do humano."""
    issue = Issue.model_validate(estado["issue"])
    triagem = Triagem.model_validate(estado["triagem"])
    plano = Plano.model_validate(estado["plano"])

    revisao = motor.revisar(issue, estado.get("contexto", []), triagem, plano)
    atualizacao: Dict[str, Any] = {
        "revisao": revisao.model_dump(),
        "log": _log(
            f"revisão automática: nota {revisao.nota}/10, "
            + ("aprovada" if revisao.aprovado else f"{len(revisao.problemas)} problema(s)")
        ),
    }
    if not revisao.aprovado:
        # O feedback vira insumo do próximo planejamento.
        atualizacao["feedback"] = " | ".join(revisao.problemas)
    return atualizacao


def rota_apos_revisao(estado: EstadoDevFlow) -> str:
    """Reprovado e ainda há ciclo disponível? Replaneja. Senão, segue."""
    revisao = estado.get("revisao") or {}
    if revisao.get("aprovado"):
        return "guardrail_saida"
    if estado.get("ciclos", 0) < MAX_CICLOS_REVISAO:
        return "planejar"
    # Estourou o teto: não fica em loop. Vai para o humano com as ressalvas.
    return "guardrail_saida"


# --------------------------------------------------------------------------- #
# 6. Guardrail de saída
# --------------------------------------------------------------------------- #


def no_guardrail_saida(estado: EstadoDevFlow) -> Dict[str, Any]:
    """Segunda barreira: confere o que o modelo produziu.

    Checa alucinação de fonte, cobertura dos critérios de aceite, vazamento de
    credencial e coerência com a política de severidade.
    """
    issue = Issue.model_validate(estado["issue"])
    triagem = Triagem.model_validate(estado["triagem"])
    plano = Plano.model_validate(estado["plano"])
    ids_contexto = {t["id"] for t in estado.get("contexto", [])}

    veredito = guardrail_de_saida(issue, triagem, plano, ids_contexto)
    atualizacao: Dict[str, Any] = {
        "guardrail_saida": veredito.model_dump(),
        "log": _log(
            "guardrail de saída: "
            + ("aprovado" if veredito.aprovado else "REPROVADO — " + "; ".join(veredito.violacoes))
        ),
    }
    if not veredito.aprovado:
        atualizacao["feedback"] = " | ".join(veredito.violacoes)
    return atualizacao


def rota_apos_guardrail_saida(estado: EstadoDevFlow) -> str:
    """Reprovou e há ciclo sobrando? Volta a planejar. Senão, vai ao humano.

    Note que o guardrail reprovado NÃO encerra o fluxo: ele leva o problema
    junto para a pessoa revisora, que decide o que fazer.
    """
    if estado["guardrail_saida"]["aprovado"]:
        return "revisao_humana"
    if estado.get("ciclos", 0) < MAX_CICLOS_REVISAO:
        return "planejar"
    return "revisao_humana"


# --------------------------------------------------------------------------- #
# 7. Revisão humana — o ponto de parada obrigatório
# --------------------------------------------------------------------------- #


def no_revisao_humana(estado: EstadoDevFlow) -> Dict[str, Any]:
    """Pausa o grafo e devolve o dossiê para uma pessoa decidir.

    `interrupt()` levanta uma exceção especial que o LangGraph intercepta: o
    estado é gravado no checkpointer e a execução para. Ela só continua quando
    alguém invocar o grafo de novo com `Command(resume=<decisão>)` — inclusive
    em outro processo, outro dia. É isso que garante o requisito "só termina
    depois de uma decisão humana explícita": não existe caminho até o fim que
    não passe por aqui.

    Atenção: ao retomar, o LangGraph reexecuta este nó do começo. Por isso o
    corpo é barato e idempotente — nada de chamada de modelo ou escrita em disco
    antes do `interrupt`.
    """
    dossie = {
        "issue": {
            "id": estado["issue"]["id"],
            "titulo": estado["issue"]["titulo"],
            "criterios_aceite": estado["issue"]["criterios_aceite"],
        },
        "triagem": estado.get("triagem"),
        "plano": estado.get("plano"),
        "revisao_automatica": estado.get("revisao"),
        "guardrail_entrada": estado.get("guardrail_entrada"),
        "guardrail_saida": estado.get("guardrail_saida"),
        "ciclos_de_replanejamento": estado.get("ciclos", 0),
        "acoes_possiveis": ["aprovar", "revisar", "rejeitar"],
    }

    # A execução para exatamente nesta linha.
    resposta = interrupt(dossie)

    # Daqui para baixo só roda depois do Command(resume=...).
    decisao = DecisaoHumana.model_validate(resposta)
    atualizacao: Dict[str, Any] = {
        "decisao_humana": decisao.model_dump(),
        "log": _log(f"decisão humana ({decisao.revisor}): {decisao.acao}"),
    }
    if decisao.acao == "revisar":
        atualizacao["feedback"] = decisao.comentario or "revisar conforme comentário humano"
        # O humano reabre o orçamento de ciclos automáticos.
        atualizacao["ciclos"] = 0
    return atualizacao


def rota_apos_decisao_humana(estado: EstadoDevFlow) -> str:
    acao = (estado.get("decisao_humana") or {}).get("acao")
    if acao == "aprovar":
        return "finalizar"
    if acao == "revisar":
        return "planejar"
    return "encerrar"


# --------------------------------------------------------------------------- #
# 8. Terminais
# --------------------------------------------------------------------------- #


def no_finalizar(estado: EstadoDevFlow) -> Dict[str, Any]:
    return {
        "status": "aprovado",
        "log": _log("fluxo concluído com aprovação humana"),
    }


def no_encerrar(estado: EstadoDevFlow) -> Dict[str, Any]:
    """Saída para issue bloqueada na entrada ou rejeitada pela pessoa revisora."""
    decisao = estado.get("decisao_humana") or {}
    if decisao.get("acao") == "rejeitar":
        status, motivo = "rejeitado", "rejeitado na revisão humana"
    else:
        status, motivo = estado.get("status", "encerrado"), "bloqueado pelo guardrail de entrada"
    return {"status": status, "log": _log(f"fluxo encerrado: {motivo}")}
