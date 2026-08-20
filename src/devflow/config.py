"""Configuração central do DevFlow.

Tudo que é "botão de ajuste" mora aqui para não ficar espalhado pelos nós do grafo.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

def _caminho(variavel: str, padrao: Path) -> Path:
    """Lê um diretório do ambiente, caindo no padrão do repositório.

    Existe por causa do container: instalado como pacote, `__file__` aponta para
    dentro do site-packages, e `data/` não está lá. Em vez de adivinhar, cada
    diretório vira um botão de configuração.
    """
    valor = os.getenv(variavel)
    return Path(valor).expanduser().resolve() if valor else padrao


# Raiz do repositório: .../devflow/src/devflow/config.py -> sobe 3 níveis.
# Só vale quando o código roda a partir do fonte; no container, DEVFLOW_RAIZ manda.
RAIZ = _caminho("DEVFLOW_RAIZ", Path(__file__).resolve().parents[2])

# --- Somente leitura: entram na imagem, não mudam em tempo de execução ---
DIR_DADOS = _caminho("DEVFLOW_DIR_DADOS", RAIZ / "data")
DIR_KB = _caminho("DEVFLOW_DIR_KB", DIR_DADOS / "kb")
DIR_ISSUES = _caminho("DEVFLOW_DIR_ISSUES", DIR_DADOS / "issues")

# --- Escrita: precisam de volume no container, senão o estado morre com ele ---
DIR_SAIDAS = _caminho("DEVFLOW_DIR_SAIDAS", RAIZ / "saidas")
DIR_ESTADO = _caminho("DEVFLOW_DIR_ESTADO", RAIZ / ".devflow")
BANCO_CHECKPOINTS = DIR_ESTADO / "checkpoints.sqlite"

# Quantos ciclos automáticos de replanejamento são permitidos antes de o grafo
# obrigatoriamente ir para o humano. Sem esse teto, revisor e planejador podem
# ficar em loop infinito.
MAX_CICLOS_REVISAO = 2

# Quantos trechos da base de conhecimento vão para o contexto do modelo.
TOP_K_RAG = 4

# Recuperação por intenção: além do que a issue pede, a triagem SEMPRE precisa
# das regras de classificação. Se dependêssemos só da similaridade com o texto
# da issue, a política de severidade quase nunca seria recuperada — o vocabulário
# dela ("severidade", "prioridade", "esforço") não aparece no relato do usuário.
CONSULTA_POLITICA = (
    "classificação de severidade prioridade estimativa de esforço "
    "definição de pronto revisão obrigatória"
)
TOP_K_POLITICA = 2


@dataclass(frozen=True)
class ConfiguracaoModelo:
    """Parâmetros do modelo de linguagem."""

    nome: str = os.getenv("DEVFLOW_MODELO", "claude-opus-5")
    max_tokens: int = int(os.getenv("DEVFLOW_MAX_TOKENS", "8000"))


CONFIG_MODELO = ConfiguracaoModelo()
