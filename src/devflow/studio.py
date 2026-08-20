"""Ponto de entrada para o LangGraph Studio (`langgraph dev`).

O Studio abre o grafo no navegador: você vê os nós acendendo um a um, inspeciona
o estado depois de cada passo, edita o estado e reexecuta a partir de qualquer
checkpoint — e, quando o fluxo para no `interrupt()`, responde a decisão humana
pela própria interface.

Duas diferenças em relação ao CLI:

* nada de checkpointer aqui — o Studio injeta o dele;
* o motor sai de `DEVFLOW_SIMULADO`, porque o Studio não passa argumentos de
  linha de comando. Exporte `DEVFLOW_SIMULADO=1` (ou coloque no `.env`) para
  rodar sem gastar tokens.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

# Importes absolutos de propósito: o LangGraph Studio carrega este arquivo pelo
# caminho declarado em langgraph.json, fora do pacote — import relativo quebra
# com "attempted relative import with no known parent package".
from devflow.graph import construir_grafo
from devflow.llm import criar_motor

load_dotenv()

_SIMULADO = os.getenv("DEVFLOW_SIMULADO", "").lower() in {"1", "true", "sim", "yes"}

# O Studio procura este objeto pelo caminho declarado em langgraph.json.
grafo = construir_grafo(criar_motor(simulado=_SIMULADO))
