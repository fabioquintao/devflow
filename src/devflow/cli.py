"""Interface de linha de comando do DevFlow.

Três comandos:

    devflow analisar data/issues/ISSUE-1042.json      # roda até a parada humana
    devflow decidir --thread <id> --acao aprovar      # retoma e conclui
    devflow status  --thread <id>                     # inspeciona um fluxo

O `analisar` interativo já pergunta a decisão no terminal. O par
`analisar --nao-interativo` + `decidir` mostra o caso real: o grafo para, o
processo morre, e horas depois outra pessoa retoma exatamente de onde parou —
porque o estado está no checkpointer SQLite, não na memória.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import load_dotenv
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .config import BANCO_CHECKPOINTS, DIR_ESTADO, DIR_SAIDAS
from .graph import construir_grafo, estado_inicial
from .llm import criar_motor
from .models import DecisaoHumana

# --------------------------------------------------------------------------- #
# Apresentação
# --------------------------------------------------------------------------- #

LINHA = "─" * 72


def _titulo(texto: str) -> None:
    print(f"\n{LINHA}\n{texto}\n{LINHA}")


def _imprimir_log(estado: Dict[str, Any]) -> None:
    for linha in estado.get("log", []):
        print(f"  {linha}")


def _imprimir_dossie(dossie: Dict[str, Any]) -> None:
    _titulo("⏸  DEVFLOW PAUSADO — AGUARDANDO DECISÃO HUMANA")

    issue = dossie["issue"]
    print(f"\nIssue {issue['id']}: {issue['titulo']}")

    triagem = dossie.get("triagem") or {}
    print(
        f"\nTRIAGEM  tipo={triagem.get('tipo')}  severidade={triagem.get('severidade')}  "
        f"prioridade={triagem.get('prioridade')}  esforço={triagem.get('esforco')}"
    )
    print(f"  componentes: {', '.join(triagem.get('componentes', []))}")
    print(f"  justificativa: {triagem.get('justificativa')}")
    print(f"  fontes: {', '.join(triagem.get('fontes', [])) or '—'}")

    plano = dossie.get("plano") or {}
    print(f"\nPLANO  {plano.get('resumo')}")
    for passo in plano.get("passos", []):
        cobre = ", ".join(passo.get("criterios_atendidos", [])) or "—"
        print(f"  {passo['ordem']}. {passo['titulo']}  [{cobre}]")
        print(f"     {passo['detalhe']}")
    print("  testes:")
    for teste in plano.get("testes", []):
        print(f"    - {teste}")
    if plano.get("riscos"):
        print("  riscos:")
        for risco in plano["riscos"]:
            print(f"    - {risco}")
    print(f"  fontes: {', '.join(plano.get('fontes', [])) or '—'}")

    revisao = dossie.get("revisao_automatica") or {}
    print(
        f"\nREVISÃO AUTOMÁTICA  nota {revisao.get('nota')}/10  "
        f"aprovada={revisao.get('aprovado')}"
    )
    for problema in revisao.get("problemas", []):
        print(f"  ! {problema}")
    for sugestao in revisao.get("sugestoes", []):
        print(f"  ~ {sugestao}")

    for rotulo, chave in (("ENTRADA", "guardrail_entrada"), ("SAÍDA", "guardrail_saida")):
        guardrail = dossie.get(chave) or {}
        status = "aprovado" if guardrail.get("aprovado") else "REPROVADO"
        print(f"\nGUARDRAIL DE {rotulo}: {status}")
        for violacao in guardrail.get("violacoes", []):
            print(f"  ✗ {violacao}")
        for aviso in guardrail.get("avisos", []):
            print(f"  ⚠ {aviso}")

    print(f"\nCiclos de replanejamento: {dossie.get('ciclos_de_replanejamento')}")


def _renderizar_dossie_markdown(estado: Dict[str, Any]) -> str:
    issue = estado["issue"]
    triagem = estado.get("triagem") or {}
    plano = estado.get("plano") or {}
    decisao = estado.get("decisao_humana") or {}

    partes = [
        f"# {issue['id']} — {issue['titulo']}",
        "",
        f"- Projeto: {issue['projeto']}  |  Autor: {issue['autor']}  |  Criada em: {issue['criada_em']}",
        f"- Status final: **{estado.get('status')}**",
        f"- Decisão humana: **{decisao.get('acao')}** por `{decisao.get('revisor')}`"
        + (f" — {decisao['comentario']}" if decisao.get("comentario") else ""),
        "",
        "## Triagem",
        f"- Tipo: {triagem.get('tipo')}",
        f"- Severidade: {triagem.get('severidade')}  |  Prioridade: {triagem.get('prioridade')}"
        f"  |  Esforço: {triagem.get('esforco')}",
        f"- Componentes: {', '.join(triagem.get('componentes', []))}",
        "",
        triagem.get("justificativa", ""),
        "",
        "## Plano",
        plano.get("resumo", ""),
        "",
    ]
    for passo in plano.get("passos", []):
        cobre = ", ".join(passo.get("criterios_atendidos", [])) or "—"
        partes += [f"{passo['ordem']}. **{passo['titulo']}** _({cobre})_", f"   {passo['detalhe']}"]
    partes += ["", "### Testes"]
    partes += [f"- {t}" for t in plano.get("testes", [])]
    if plano.get("riscos"):
        partes += ["", "### Riscos"] + [f"- {r}" for r in plano["riscos"]]
    fontes = sorted(set(triagem.get("fontes", [])) | set(plano.get("fontes", [])))
    partes += ["", "### Fontes consultadas na base"] + [f"- `{f}`" for f in fontes]
    partes += ["", "## Trilha de auditoria", "```"] + estado.get("log", []) + ["```", ""]
    return "\n".join(partes)


def _salvar_dossie(estado: Dict[str, Any]) -> Optional[Path]:
    if estado.get("status") != "aprovado":
        return None
    DIR_SAIDAS.mkdir(parents=True, exist_ok=True)
    destino = DIR_SAIDAS / f"{estado['issue']['id']}.md"
    destino.write_text(_renderizar_dossie_markdown(estado), encoding="utf-8")
    return destino


# --------------------------------------------------------------------------- #
# Utilidades do grafo
# --------------------------------------------------------------------------- #


def _extrair_interrupcao(resultado: Dict[str, Any], app, config) -> Optional[Dict[str, Any]]:
    """Descobre se a execução parou em um `interrupt()` e devolve o dossiê."""
    interrupcoes = resultado.get("__interrupt__")
    if interrupcoes:
        return interrupcoes[0].value
    # Caminho alternativo, dependendo da versão do LangGraph.
    snapshot = app.get_state(config)
    for tarefa in snapshot.tasks:
        if getattr(tarefa, "interrupts", None):
            return tarefa.interrupts[0].value
    return None


def _explicar_erro_de_api(erro: BaseException) -> Optional[str]:
    """Traduz falhas conhecidas da API em uma linha acionável.

    Devolve `None` para qualquer coisa que não seja um erro esperado de
    infraestrutura — nesse caso quem chama deixa o traceback subir, porque aí é
    bug de verdade e engolir a pilha só atrapalha o diagnóstico.
    """
    try:
        import anthropic
    except ImportError:
        return None

    if isinstance(erro, anthropic.AuthenticationError):
        return (
            "erro: a API recusou a chave (HTTP 401).\n"
            "  Confira ANTHROPIC_API_KEY no .env — pode ser o placeholder do\n"
            "  .env.example, uma chave revogada, ou espaços sobrando na linha.\n"
            "  Gere uma nova em console.anthropic.com, ou rode com --simulado."
        )
    if isinstance(erro, anthropic.PermissionDeniedError):
        return (
            "erro: a chave é válida mas não tem acesso a este modelo (HTTP 403).\n"
            "  Verifique DEVFLOW_MODELO e as permissões da chave."
        )
    if isinstance(erro, anthropic.NotFoundError):
        return (
            "erro: modelo não encontrado (HTTP 404).\n"
            "  Confira o valor de DEVFLOW_MODELO no .env."
        )
    if isinstance(erro, anthropic.RateLimitError):
        return "erro: limite de requisições atingido (HTTP 429). Tente de novo em instantes."
    if isinstance(erro, anthropic.APIConnectionError):
        return "erro: não consegui falar com a API. Verifique a conexão de rede."
    if isinstance(erro, anthropic.APIStatusError):
        return f"erro: a API respondeu HTTP {erro.status_code}. {erro.message}"
    return None


def _perguntar_decisao() -> DecisaoHumana:
    print("\nAções: [a]provar  [r]evisar  [x] rejeitar")
    escolha = input("Sua decisão: ").strip().lower()
    acao = {"a": "aprovar", "r": "revisar", "x": "rejeitar"}.get(escolha, escolha)
    if acao not in {"aprovar", "revisar", "rejeitar"}:
        print("Decisão não reconhecida; tratando como 'revisar'.")
        acao = "revisar"
    comentario = input("Comentário (opcional): ").strip()
    revisor = input("Seu identificador [humano]: ").strip() or "humano"
    return DecisaoHumana(acao=acao, comentario=comentario, revisor=revisor)


def _concluir(estado: Dict[str, Any]) -> None:
    _titulo(f"RESULTADO: {estado.get('status', 'desconhecido').upper()}")
    _imprimir_log(estado)
    # Quando o fluxo morre no guardrail de entrada não há dossiê; mostramos o
    # motivo aqui para a decisão não virar uma caixa-preta.
    guardrail = estado.get("guardrail_entrada") or {}
    if not guardrail.get("aprovado", True):
        print("\nMotivos do bloqueio:")
        for violacao in guardrail.get("violacoes", []):
            print(f"  ✗ {violacao}")
        for aviso in guardrail.get("avisos", []):
            print(f"  ⚠ {aviso}")
    destino = _salvar_dossie(estado)
    if destino:
        print(f"\nDossiê gravado em {destino}")


# --------------------------------------------------------------------------- #
# Comandos
# --------------------------------------------------------------------------- #


def comando_analisar(args: argparse.Namespace) -> int:
    caminho = Path(args.issue)
    if not caminho.exists():
        print(f"arquivo não encontrado: {caminho}", file=sys.stderr)
        return 2
    issue_bruta = json.loads(caminho.read_text(encoding="utf-8"))

    thread = args.thread or f"{issue_bruta.get('id', 'issue')}-{uuid.uuid4().hex[:6]}"
    config = {"configurable": {"thread_id": thread}}

    motor = criar_motor(simulado=args.simulado)
    DIR_ESTADO.mkdir(parents=True, exist_ok=True)

    with SqliteSaver.from_conn_string(str(BANCO_CHECKPOINTS)) as checkpointer:
        app = construir_grafo(motor, checkpointer)

        _titulo(f"DEVFLOW — thread {thread} — motor {motor.nome}")
        resultado = app.invoke(estado_inicial(issue_bruta), config=config)
        _imprimir_log(resultado)

        dossie = _extrair_interrupcao(resultado, app, config)
        if dossie is None:
            # Só acontece quando o guardrail de entrada bloqueou a issue.
            _concluir(app.get_state(config).values)
            return 0

        _imprimir_dossie(dossie)

        # ! Sem terminal (CI, pipe, nbconvert) nao da para perguntar nada: `input()`
        #   levantaria EOFError. Trata como nao-interativo e explica como retomar.
        if args.nao_interativo or not sys.stdin.isatty():
            print(
                f"\nO fluxo está PAUSADO. Para concluir:\n"
                f"  devflow decidir --thread {thread} --acao aprovar"
                + ("  --simulado" if args.simulado else "")
            )
            return 0

        while dossie is not None:
            decisao = _perguntar_decisao()
            resultado = app.invoke(Command(resume=decisao.model_dump()), config=config)
            _imprimir_log(resultado)
            dossie = _extrair_interrupcao(resultado, app, config)
            if dossie is not None:
                _imprimir_dossie(dossie)

        _concluir(app.get_state(config).values)
    return 0


def comando_decidir(args: argparse.Namespace) -> int:
    config = {"configurable": {"thread_id": args.thread}}
    motor = criar_motor(simulado=args.simulado)

    with SqliteSaver.from_conn_string(str(BANCO_CHECKPOINTS)) as checkpointer:
        app = construir_grafo(motor, checkpointer)
        snapshot = app.get_state(config)
        if not snapshot.created_at:
            print(f"thread desconhecida: {args.thread}", file=sys.stderr)
            return 2
        if not snapshot.next:
            print("esta thread já terminou; nada a decidir.", file=sys.stderr)
            return 1

        decisao = DecisaoHumana(
            acao=args.acao, comentario=args.comentario or "", revisor=args.revisor
        )
        _titulo(f"DEVFLOW — retomando thread {args.thread} com '{decisao.acao}'")
        resultado = app.invoke(Command(resume=decisao.model_dump()), config=config)
        _imprimir_log(resultado)

        dossie = _extrair_interrupcao(resultado, app, config)
        if dossie is not None:
            # Pediu revisão: o grafo replanejou e parou de novo no humano.
            _imprimir_dossie(dossie)
            print(
                f"\nNovo ciclo pronto. Decida outra vez:\n"
                f"  devflow decidir --thread {args.thread} --acao aprovar"
                + ("  --simulado" if args.simulado else "")
            )
            return 0

        _concluir(app.get_state(config).values)
    return 0


def comando_grafo(args: argparse.Namespace) -> int:
    """Desenha a topologia do agente.

    Não precisa de checkpointer nem de chave de API: desenhar o grafo é uma
    operação estática sobre a estrutura, não uma execução.
    """
    from .llm import MotorSimulado

    app = construir_grafo(MotorSimulado())
    grafo = app.get_graph()

    if args.ascii:
        try:
            print(grafo.draw_ascii())
        except ImportError:
            print(
                "desenho ASCII requer o pacote `grandalf`: uv add --dev grandalf",
                file=sys.stderr,
            )
            return 1
        return 0

    mermaid = grafo.draw_mermaid()
    print(mermaid)

    DIR_SAIDAS.mkdir(parents=True, exist_ok=True)
    destino = DIR_SAIDAS / "grafo.mmd"
    destino.write_text(mermaid, encoding="utf-8")
    print(
        f"\n(gravado em {destino} — cole em https://mermaid.live "
        "ou abra num Markdown que renderize mermaid)",
        file=sys.stderr,
    )
    return 0


def comando_status(args: argparse.Namespace) -> int:
    config = {"configurable": {"thread_id": args.thread}}
    with SqliteSaver.from_conn_string(str(BANCO_CHECKPOINTS)) as checkpointer:
        app = construir_grafo(criar_motor(simulado=True), checkpointer)
        snapshot = app.get_state(config)
        if not snapshot.created_at:
            print(f"thread desconhecida: {args.thread}", file=sys.stderr)
            return 2
        estado = snapshot.values
        _titulo(f"THREAD {args.thread}")
        print(f"status: {estado.get('status')}")
        print(f"próximo nó: {snapshot.next or '(fim)'}")
        print(f"ciclos: {estado.get('ciclos')}")
        _imprimir_log(estado)
    return 0


# --------------------------------------------------------------------------- #


def main(argv: Optional[list[str]] = None) -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(prog="devflow", description="Agente DevFlow (LangGraph)")
    sub = parser.add_subparsers(dest="comando", required=True)

    p_analisar = sub.add_parser("analisar", help="processa uma issue até a decisão humana")
    p_analisar.add_argument("issue", help="caminho do JSON da issue")
    p_analisar.add_argument("--thread", help="id da thread (padrão: gerado)")
    p_analisar.add_argument("--simulado", action="store_true", help="roda sem chave de API")
    p_analisar.add_argument(
        "--nao-interativo", action="store_true", help="para no interrupt e sai"
    )
    p_analisar.set_defaults(func=comando_analisar)

    p_decidir = sub.add_parser("decidir", help="retoma uma thread pausada")
    p_decidir.add_argument("--thread", required=True)
    p_decidir.add_argument("--acao", required=True, choices=["aprovar", "revisar", "rejeitar"])
    p_decidir.add_argument("--comentario", default="")
    p_decidir.add_argument("--revisor", default="humano")
    p_decidir.add_argument("--simulado", action="store_true")
    p_decidir.set_defaults(func=comando_decidir)

    p_grafo = sub.add_parser("grafo", help="desenha a topologia do agente")
    p_grafo.add_argument(
        "--ascii", action="store_true", help="desenha no terminal (requer grandalf)"
    )
    p_grafo.set_defaults(func=comando_grafo)

    p_status = sub.add_parser("status", help="mostra o estado de uma thread")
    p_status.add_argument("--thread", required=True)
    p_status.set_defaults(func=comando_status)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except RuntimeError as erro:
        print(f"erro: {erro}", file=sys.stderr)
        return 1
    except Exception as erro:  # noqa: BLE001 — só traduz o que reconhece
        mensagem = _explicar_erro_de_api(erro)
        if mensagem is None:
            raise  # bug de verdade: deixa o traceback aparecer
        print(mensagem, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
