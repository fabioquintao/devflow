"""Estado compartilhado do grafo.

No LangGraph, todo nó recebe o estado e devolve um *dicionário parcial* com as
chaves que quer alterar. O framework aplica esse delta ao estado global. Por
padrão a atualização é "sobrescreve"; para acumular usamos `Annotated` com uma
função redutora — é o caso do `log`, que só cresce.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, Dict, List, Optional

from typing_extensions import TypedDict


class TrechoRAG(TypedDict):
    """Um pedaço da base de conhecimento recuperado pelo retriever."""

    id: str
    documento: str
    titulo: str
    texto: str
    score: float


class EntradaDevFlow(TypedDict):
    """O que o grafo precisa receber para começar: só a issue crua.

    Declarar isso como `input_schema` tem efeito prático no LangGraph Studio: o
    formulário de nova execução passa a pedir **um** campo em vez de listar o
    estado inteiro. Todo o resto (contexto, triagem, plano, ciclos, log) é
    produzido pelos nós, não informado por quem dispara.
    """

    issue_bruta: Dict[str, Any]


class EstadoDevFlow(TypedDict, total=False):
    """Estado que atravessa o grafo inteiro."""

    # Entrada bruta (JSON como veio do arquivo) e a versão validada/saneada.
    issue_bruta: Dict[str, Any]
    issue: Dict[str, Any]

    # Guardrails
    guardrail_entrada: Optional[Dict[str, Any]]
    guardrail_saida: Optional[Dict[str, Any]]

    # RAG local
    contexto: List[TrechoRAG]

    # Produtos do agente
    triagem: Optional[Dict[str, Any]]
    plano: Optional[Dict[str, Any]]
    revisao: Optional[Dict[str, Any]]

    # Controle do laço de replanejamento
    ciclos: int
    feedback: Optional[str]

    # Decisão humana (preenchida só depois do interrupt)
    decisao_humana: Optional[Dict[str, Any]]

    # Situação final e trilha de auditoria (acumulativa)
    status: str
    log: Annotated[List[str], operator.add]
