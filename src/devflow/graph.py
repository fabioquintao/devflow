"""Montagem do grafo LangGraph.

Topologia:

    START
      │
      ▼
  guardrail_entrada ──(reprovado)──────────────────────────┐
      │ (aprovado)                                         │
      ▼                                                    │
  recuperar_contexto  (RAG local)                          │
      │                                                    │
      ▼                                                    │
    triar                                                  │
      │                                                    │
      ▼                                                    │
   planejar ◄────────────┬───────────────┬─────────────┐   │
      │                  │               │             │   │
      ▼                  │               │             │   │
   revisar ──(reprovado, ciclos<max)─────┘             │   │
      │ (aprovado ou teto de ciclos)                   │   │
      ▼                                                │   │
  guardrail_saida ──(reprovado, ciclos<max)────────────┘   │
      │ (aprovado ou teto de ciclos)                       │
      ▼                                                    │
  revisao_humana  ⏸ interrupt() — o grafo para aqui        │
      │                                                    │
      ├──(revisar)──► volta para planejar                  │
      ├──(rejeitar)─► encerrar ◄────────────────────────────┘
      └──(aprovar)──► finalizar
                          │
                         END

Dois pontos merecem destaque:

* Não existe caminho de `planejar` até `END` que não passe por `revisao_humana`.
  O requisito "só termina depois de decisão humana explícita" é estrutural, não
  uma checagem no meio do código.
* Os laços de correção têm teto (`MAX_CICLOS_REVISAO`), então o grafo sempre
  termina — ou no humano, ou em `encerrar`.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

from langgraph.graph import END, START, StateGraph

from .config import DIR_KB
from .llm import Motor
from .nodes import (
    no_encerrar,
    no_finalizar,
    no_guardrail_entrada,
    no_guardrail_saida,
    no_planejar,
    no_recuperar_contexto,
    no_revisao_humana,
    no_revisar,
    no_triar,
    rota_apos_decisao_humana,
    rota_apos_guardrail_entrada,
    rota_apos_guardrail_saida,
    rota_apos_revisao,
)
from .rag import BaseConhecimento
from .state import EntradaDevFlow, EstadoDevFlow


def construir_grafo(motor: Motor, checkpointer=None, dir_kb: Path | None = None):
    """Monta e compila o grafo do DevFlow.

    O `checkpointer` é o que torna a pausa possível: sem ele, `interrupt()` não
    teria onde gravar o estado e a retomada seria impossível. Só use `None`
    quando outra camada já cuida da persistência — é o caso do LangGraph Studio,
    que injeta o próprio checkpointer — ou quando você só quer desenhar o grafo.
    """
    base = BaseConhecimento.a_partir_do_diretorio(dir_kb or DIR_KB)

    # `input_schema` restringe o que se informa ao disparar o grafo; o estado
    # interno continua sendo o `EstadoDevFlow` completo.
    grafo = StateGraph(EstadoDevFlow, input_schema=EntradaDevFlow)

    # --- nós ---------------------------------------------------------------
    grafo.add_node("guardrail_entrada", no_guardrail_entrada)
    grafo.add_node("recuperar_contexto", partial(no_recuperar_contexto, base=base))
    grafo.add_node("triar", partial(no_triar, motor=motor))
    grafo.add_node("planejar", partial(no_planejar, motor=motor))
    grafo.add_node("revisar", partial(no_revisar, motor=motor))
    grafo.add_node("guardrail_saida", no_guardrail_saida)
    grafo.add_node("revisao_humana", no_revisao_humana)
    grafo.add_node("finalizar", no_finalizar)
    grafo.add_node("encerrar", no_encerrar)

    # --- arestas -----------------------------------------------------------
    grafo.add_edge(START, "guardrail_entrada")

    grafo.add_conditional_edges(
        "guardrail_entrada",
        rota_apos_guardrail_entrada,
        {"recuperar_contexto": "recuperar_contexto", "encerrar": "encerrar"},
    )

    grafo.add_edge("recuperar_contexto", "triar")
    grafo.add_edge("triar", "planejar")
    grafo.add_edge("planejar", "revisar")

    grafo.add_conditional_edges(
        "revisar",
        rota_apos_revisao,
        {"planejar": "planejar", "guardrail_saida": "guardrail_saida"},
    )

    grafo.add_conditional_edges(
        "guardrail_saida",
        rota_apos_guardrail_saida,
        {"planejar": "planejar", "revisao_humana": "revisao_humana"},
    )

    grafo.add_conditional_edges(
        "revisao_humana",
        rota_apos_decisao_humana,
        {"finalizar": "finalizar", "planejar": "planejar", "encerrar": "encerrar"},
    )

    grafo.add_edge("finalizar", END)
    grafo.add_edge("encerrar", END)

    return grafo.compile(checkpointer=checkpointer)


def estado_inicial(issue_bruta: dict) -> EntradaDevFlow:
    """A entrada do grafo: só a issue crua.

    Os demais campos do estado não precisam ser semeados — os nós leem tudo com
    `estado.get(chave, padrao)` e o `log` acumula a partir de lista vazia.
    """
    return {"issue_bruta": issue_bruta}
