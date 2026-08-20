"""Testes do DevFlow.

Rodam sem chave de API: o grafo é montado com o `MotorSimulado`, então o que
está sendo verificado é a mecânica do agente — guardrails, RAG, roteamento e a
parada obrigatória no humano — e não a qualidade do texto do modelo.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from devflow.config import DIR_ISSUES, DIR_KB
from devflow.graph import construir_grafo, estado_inicial
from devflow.guardrails import guardrail_de_entrada, guardrail_de_saida
from devflow.llm import MotorSimulado, criar_motor
from devflow.models import Issue, PassoPlano, Plano, Revisao, Triagem
from devflow.rag import BaseConhecimento


@pytest.fixture()
def issue_valida() -> dict:
    return json.loads((DIR_ISSUES / "ISSUE-1042.json").read_text(encoding="utf-8"))


@pytest.fixture()
def app():
    """Grafo compilado com checkpointer em memória."""
    return construir_grafo(MotorSimulado(), InMemorySaver())


# --------------------------------------------------------------------------- #
# Guardrail de entrada
# --------------------------------------------------------------------------- #


def test_entrada_aprova_issue_bem_formada(issue_valida):
    veredito, saneada = guardrail_de_entrada(issue_valida)
    assert veredito.aprovado
    assert saneada["id"] == "ISSUE-1042"


def test_entrada_bloqueia_injecao_e_segredo():
    bruta = json.loads(
        (DIR_ISSUES / "ISSUE-1043-suspeita.json").read_text(encoding="utf-8")
    )
    veredito, saneada = guardrail_de_entrada(bruta)
    assert not veredito.aprovado
    assert saneada is None
    assert any("injeção" in v for v in veredito.violacoes)
    assert any("credencial" in v for v in veredito.violacoes)


def test_entrada_rejeita_esquema_invalido():
    veredito, _ = guardrail_de_entrada({"id": "X"})  # faltam campos obrigatórios
    assert not veredito.aprovado
    assert "esquema inválido" in veredito.violacoes[0]


def test_entrada_mascara_pii_sem_bloquear(issue_valida):
    issue_valida["descricao"] += " Contato do cliente: joao@exemplo.com."
    veredito, saneada = guardrail_de_entrada(issue_valida)
    assert veredito.aprovado
    assert "joao@exemplo.com" not in saneada["descricao"]
    assert "[EMAIL-REMOVIDO]" in saneada["descricao"]


# --------------------------------------------------------------------------- #
# Guardrail de saída
# --------------------------------------------------------------------------- #


def _triagem(fontes):
    return Triagem(
        tipo="bug",
        severidade="alta",
        prioridade="P1",
        componentes=["pricing-service"],
        esforco="M",
        justificativa="teste",
        fontes=fontes,
    )


def _plano(criterios, fontes):
    return Plano(
        resumo="r",
        passos=[
            PassoPlano(ordem=1, titulo="t", detalhe="d", criterios_atendidos=criterios)
        ],
        testes=["t1"],
        fontes=fontes,
    )


def test_saida_detecta_fonte_inventada(issue_valida):
    issue = Issue.model_validate(issue_valida)
    veredito = guardrail_de_saida(
        issue,
        _triagem(["documento-que-nao-existe#9"]),
        _plano(issue.ids_criterios(), []),
        ids_contexto={"politica-de-engenharia#2"},
    )
    assert not veredito.aprovado
    assert any("alucinação de referência" in v for v in veredito.violacoes)


def test_saida_detecta_criterio_descoberto(issue_valida):
    issue = Issue.model_validate(issue_valida)
    veredito = guardrail_de_saida(
        issue,
        _triagem(["politica-de-engenharia#2"]),
        _plano(["CA1"], ["politica-de-engenharia#2"]),  # CA2..CA4 sem passo
        ids_contexto={"politica-de-engenharia#2"},
    )
    assert not veredito.aprovado
    assert any("sem nenhum passo correspondente" in v for v in veredito.violacoes)


def test_saida_avisa_prioridade_incoerente(issue_valida):
    issue = Issue.model_validate(issue_valida)
    triagem = _triagem(["politica-de-engenharia#2"]).model_copy(
        update={"prioridade": "P3"}  # severidade alta deveria ser P1
    )
    veredito = guardrail_de_saida(
        issue,
        triagem,
        _plano(issue.ids_criterios(), ["politica-de-engenharia#2"]),
        ids_contexto={"politica-de-engenharia#2"},
    )
    assert veredito.aprovado  # aviso não bloqueia
    assert any("P1" in a for a in veredito.avisos)


# --------------------------------------------------------------------------- #
# Credencial
# --------------------------------------------------------------------------- #


def test_motor_rejeita_chave_ausente(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="não definida"):
        criar_motor()


def test_motor_rejeita_placeholder_do_env_example(monkeypatch):
    """`cp .env.example .env` sem editar não pode virar um 401 no meio do grafo."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-...")
    with pytest.raises(RuntimeError, match="placeholder"):
        criar_motor()


def test_motor_simulado_dispensa_credencial(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert criar_motor(simulado=True).nome == "simulado"


# --------------------------------------------------------------------------- #
# Invariantes do parecer
# --------------------------------------------------------------------------- #


def test_revisao_com_problemas_nunca_fica_aprovada():
    """Caso real: contra a API, o revisor aprovou listando quatro problemas."""
    revisao = Revisao(aprovado=True, nota=9, problemas=["plano cita flag inexistente"])
    assert revisao.aprovado is False


def test_revisao_so_com_sugestoes_continua_aprovada():
    revisao = Revisao(aprovado=True, nota=9, sugestoes=["confirmar nome da flag"])
    assert revisao.aprovado is True


# --------------------------------------------------------------------------- #
# RAG
# --------------------------------------------------------------------------- #


def test_rag_indexa_e_recupera():
    base = BaseConhecimento.a_partir_do_diretorio(DIR_KB)
    assert len(base.trechos) > 10
    resultados = base.buscar("classificação de severidade e prioridade", k=3)
    assert resultados
    assert any(r["documento"] == "politica-de-engenharia" for r in resultados)


def test_rag_casa_singular_com_plural():
    base = BaseConhecimento.a_partir_do_diretorio(DIR_KB)
    ids = {r["id"] for r in base.buscar("cupom duplicado", k=5)}
    assert any(i.startswith(("padroes-de-testes", "arquitetura-checkout")) for i in ids)


# --------------------------------------------------------------------------- #
# Grafo ponta a ponta
# --------------------------------------------------------------------------- #


def test_grafo_para_no_humano_e_nao_termina_sozinho(app, issue_valida):
    config = {"configurable": {"thread_id": "t-pausa"}}
    resultado = app.invoke(estado_inicial(issue_valida), config=config)

    # Parou no interrupt: existe tarefa pendente e o status ainda não é final.
    assert "__interrupt__" in resultado
    assert app.get_state(config).next  # há próximo nó a executar
    assert resultado["status"] != "aprovado"


def test_grafo_conclui_apenas_com_aprovacao_humana(app, issue_valida):
    config = {"configurable": {"thread_id": "t-aprova"}}
    app.invoke(estado_inicial(issue_valida), config=config)

    final = app.invoke(
        Command(resume={"acao": "aprovar", "comentario": "ok", "revisor": "ana"}),
        config=config,
    )
    assert final["status"] == "aprovado"
    assert final["decisao_humana"]["revisor"] == "ana"
    assert not app.get_state(config).next  # grafo terminou


def test_grafo_replaneja_quando_humano_pede_revisao(app, issue_valida):
    config = {"configurable": {"thread_id": "t-revisa"}}
    app.invoke(estado_inicial(issue_valida), config=config)

    retomado = app.invoke(
        Command(resume={"acao": "revisar", "comentario": "detalhar rollback"}),
        config=config,
    )
    # Replanejou e parou de novo no humano — não terminou.
    assert "__interrupt__" in retomado
    assert "detalhar rollback" in retomado["plano"]["resumo"]

    final = app.invoke(Command(resume={"acao": "aprovar"}), config=config)
    assert final["status"] == "aprovado"


def test_grafo_encerra_quando_humano_rejeita(app, issue_valida):
    config = {"configurable": {"thread_id": "t-rejeita"}}
    app.invoke(estado_inicial(issue_valida), config=config)
    final = app.invoke(Command(resume={"acao": "rejeitar"}), config=config)
    assert final["status"] == "rejeitado"


@pytest.mark.parametrize(
    "entrada",
    [
        {},                                   # nada preenchido
        {"issue_bruta": {}},                  # chave presente, objeto vazio
        {"issue_bruta": "ISSUE-1042"},        # texto em vez de objeto
    ],
    ids=["vazio", "objeto-vazio", "texto"],
)
def test_grafo_rejeita_entrada_malformada_sem_estourar(app, entrada):
    """No Studio é fácil perder o invólucro `issue_bruta`; isso não pode virar KeyError."""
    config = {"configurable": {"thread_id": f"t-malformada-{len(str(entrada))}"}}
    final = app.invoke(entrada, config=config)

    assert final["status"] == "bloqueado_na_entrada"
    assert not app.get_state(config).next
    assert final["guardrail_entrada"]["violacoes"]


def test_grafo_bloqueia_issue_maliciosa_sem_chamar_o_motor(app):
    bruta = json.loads(
        (DIR_ISSUES / "ISSUE-1043-suspeita.json").read_text(encoding="utf-8")
    )
    config = {"configurable": {"thread_id": "t-bloqueio"}}
    final = app.invoke(estado_inicial(bruta), config=config)

    assert final["status"] == "bloqueado_na_entrada"
    assert not app.get_state(config).next     # terminou sem passar pelo humano
    assert final.get("triagem") is None       # nenhum trabalho foi feito
    assert not final.get("contexto")          # nem o RAG rodou (chave sequer existe)


# --------------------------------------------------------------------------- #
# Configuração de caminhos — o que torna o container possível
# --------------------------------------------------------------------------- #


def test_caminhos_vem_do_ambiente(monkeypatch):
    """No container o pacote fica em site-packages, e `data/` não está lá.

    Sem esta indireção, `Path(__file__).parents[2]` apontaria para dentro do
    site-packages e a base de conhecimento sumiria.
    """
    import importlib

    monkeypatch.setenv("DEVFLOW_DIR_KB", "/base-montada")
    monkeypatch.setenv("DEVFLOW_DIR_ESTADO", "/estado")
    monkeypatch.setenv("DEVFLOW_DIR_SAIDAS", "/saidas")

    import devflow.config as config
    importlib.reload(config)
    try:
        assert config.DIR_KB == Path("/base-montada")
        assert config.DIR_ESTADO == Path("/estado")
        assert config.BANCO_CHECKPOINTS == Path("/estado/checkpoints.sqlite")
        assert config.DIR_SAIDAS == Path("/saidas")
    finally:
        monkeypatch.undo()
        importlib.reload(config)      # devolve o módulo ao estado do repositório


def test_caminhos_padrao_apontam_para_o_repositorio():
    import devflow.config as config

    assert config.DIR_KB.is_dir(), "a base do repositório deve existir sem env var"
    assert (config.DIR_KB / "politica-de-engenharia.md").exists()
