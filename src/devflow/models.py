"""Contratos de dados do DevFlow.

Todo dado que entra ou sai do agente passa por um modelo Pydantic. Isso dá três
garantias: a issue de entrada é validada antes de qualquer chamada de modelo; a
saída do LLM é forçada a um formato conhecido (structured output); e os
guardrails têm um objeto tipado para inspecionar em vez de texto solto.
"""

from __future__ import annotations

from typing import List, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

# --------------------------------------------------------------------------- #
# Entrada
# --------------------------------------------------------------------------- #


class Issue(BaseModel):
    """A issue fictícia que entra no sistema.

    Os quatro blocos pedidos pelo caso de uso:
      - identidade: id, projeto, autor, criada_em, labels
      - título
      - descrição
      - critérios de aceite
    """

    id: str = Field(description="Identificador único, ex.: ISSUE-1042")
    projeto: str
    autor: str
    criada_em: str
    labels: List[str] = Field(default_factory=list)
    titulo: str = Field(min_length=5)
    descricao: str = Field(min_length=20)
    criterios_aceite: List[str] = Field(min_length=1)

    @field_validator("criterios_aceite")
    @classmethod
    def _criterios_nao_vazios(cls, valor: List[str]) -> List[str]:
        limpos = [c.strip() for c in valor if c and c.strip()]
        if not limpos:
            raise ValueError("a issue precisa de pelo menos um critério de aceite")
        return limpos

    def criterios_numerados(self) -> List[str]:
        """Devolve os critérios prefixados com CA1, CA2... para o modelo citar."""
        return [f"CA{i}: {c}" for i, c in enumerate(self.criterios_aceite, start=1)]

    def ids_criterios(self) -> List[str]:
        return [f"CA{i}" for i in range(1, len(self.criterios_aceite) + 1)]


# --------------------------------------------------------------------------- #
# Saídas geradas pelo modelo (structured output)
# --------------------------------------------------------------------------- #


class Triagem(BaseModel):
    """Classificação da issue."""

    tipo: Literal["bug", "feature", "debito_tecnico", "documentacao", "suporte"]
    severidade: Literal["baixa", "media", "alta", "critica"]
    prioridade: Literal["P0", "P1", "P2", "P3"]
    componentes: List[str] = Field(
        description="Serviços/módulos afetados, ex.: pricing-service"
    )
    esforco: Literal["XS", "S", "M", "L", "XL"]
    justificativa: str = Field(
        description="Por que essa classificação, citando a política de engenharia"
    )
    fontes: List[str] = Field(
        default_factory=list,
        description="IDs dos trechos da base de conhecimento usados, ex.: politica-de-engenharia#2",
    )


class PassoPlano(BaseModel):
    ordem: int
    titulo: str
    detalhe: str
    criterios_atendidos: List[str] = Field(
        default_factory=list,
        description="IDs de critérios de aceite cobertos por este passo, ex.: ['CA1','CA3']",
    )


class Plano(BaseModel):
    """Plano técnico de resolução."""

    resumo: str
    passos: List[PassoPlano] = Field(min_length=1)
    testes: List[str] = Field(min_length=1)
    riscos: List[str] = Field(default_factory=list)
    fontes: List[str] = Field(default_factory=list)


class Revisao(BaseModel):
    """Parecer do revisor automático sobre triagem + plano."""

    aprovado: bool
    nota: int = Field(ge=0, le=10)
    problemas: List[str] = Field(
        default_factory=list,
        description="Defeitos que EXIGEM correção. Se houver algum, aprovado=false.",
    )
    sugestoes: List[str] = Field(
        default_factory=list, description="Melhorias opcionais, não bloqueiam"
    )

    @model_validator(mode="after")
    def _coerencia_do_parecer(self) -> "Revisao":
        """Um parecer com problemas não pode estar aprovado.

        Isso não é preciosismo: na primeira execução contra a API real o revisor
        devolveu `aprovado=True` junto de quatro problemas concretos — e o laço
        de replanejamento nunca disparou. Instrução no prompt ajuda, mas quem
        garante a invariante é o código. `problemas` é o campo bloqueante;
        `sugestoes` é o campo para o que não impede seguir.
        """
        if self.problemas and self.aprovado:
            object.__setattr__(self, "aprovado", False)
        return self


# --------------------------------------------------------------------------- #
# Guardrails e decisão humana
# --------------------------------------------------------------------------- #


class ResultadoGuardrail(BaseModel):
    """Veredito de uma barreira determinística (não usa LLM)."""

    aprovado: bool
    violacoes: List[str] = Field(default_factory=list)
    avisos: List[str] = Field(default_factory=list)


class DecisaoHumana(BaseModel):
    """O que a pessoa revisora respondeu quando o grafo pausou."""

    acao: Literal["aprovar", "revisar", "rejeitar"]
    comentario: str = ""
    revisor: str = "humano"
