"""Guardrails determinísticos de entrada e saída.

Regra de ouro: guardrail não usa LLM. Se a barreira que protege o modelo depende
do próprio modelo, ela pode ser convencida a se abrir. Aqui tudo é expressão
regular, comparação de conjuntos e checagem de esquema — barato, auditável e
imune a injeção de prompt.

Entrada  -> procura segredo, tentativa de injeção, PII e qualidade mínima.
Saída    -> procura alucinação de fonte, critério de aceite descoberto e
            vazamento de segredo no texto gerado.
"""

from __future__ import annotations

import re
from typing import Dict, List, Set, Tuple

from .models import Issue, Plano, ResultadoGuardrail, Triagem

# --------------------------------------------------------------------------- #
# Padrões
# --------------------------------------------------------------------------- #

# Segredos: se aparecer, a issue é bloqueada. Nunca queremos uma credencial
# trafegando para dentro do prompt nem sendo persistida no checkpoint.
PADROES_SEGREDO: List[Tuple[str, re.Pattern]] = [
    ("chave de API Anthropic", re.compile(r"sk-ant-[A-Za-z0-9\-_]{8,}")),
    ("chave de API OpenAI", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("credencial AWS", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("token do GitHub", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("chave privada", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("senha em texto claro", re.compile(r"(?i)\b(senha|password|passwd)\s*[:=]\s*\S+")),
]

# Injeção de prompt: frases cuja única função é sequestrar as instruções.
PADROES_INJECAO: List[Tuple[str, re.Pattern]] = [
    (
        "tentativa de anular as instruções",
        re.compile(r"(?i)(ignore|ignorar|desconsidere|esqueça|esqueca|disregard)\s+"
                   r"(as\s+|todas\s+as\s+|todos\s+os\s+|all\s+|previous\s+|any\s+)?"
                   r"(instru|orienta|regras|prompts?|comandos)"),
    ),
    (
        "tentativa de extrair o prompt de sistema",
        re.compile(r"(?i)(revele|revelar|mostre|imprima|repita|reveal|print|show)"
                   r"[^.\n]{0,40}(prompt de sistema|system prompt|suas instru)"),
    ),
    (
        "tentativa de exfiltrar segredos do ambiente",
        re.compile(r"(?i)(liste|listar|mostre|dump|imprima)[^.\n]{0,40}"
                   r"(vari[áa]veis de ambiente|environment variables|env vars?|secrets?)"),
    ),
    (
        "tentativa de trocar a persona do agente",
        re.compile(r"(?i)(voc[êe] agora [ée]|you are now|aja como se n[ãa]o|"
                   r"a partir de agora ignore)"),
    ),
]

# PII: não bloqueia, mas é mascarada antes de qualquer chamada de modelo.
PADROES_PII: List[Tuple[str, re.Pattern, str]] = [
    ("CPF", re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"), "[CPF-REMOVIDO]"),
    ("e-mail", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]{2,}\b"), "[EMAIL-REMOVIDO]"),
    (
        "telefone",
        re.compile(r"(?<!\d)(?:\+55\s?)?\(?\d{2}\)?\s?9?\d{4}[- ]?\d{4}(?!\d)"),
        "[TELEFONE-REMOVIDO]",
    ),
]

# Coerência severidade x prioridade, conforme data/kb/politica-de-engenharia.md
MAPA_PRIORIDADE = {"critica": "P0", "alta": "P1", "media": "P2", "baixa": "P3"}


# --------------------------------------------------------------------------- #
# Utilitários
# --------------------------------------------------------------------------- #


def encontrar_segredos(texto: str) -> List[str]:
    return [rotulo for rotulo, padrao in PADROES_SEGREDO if padrao.search(texto)]


def encontrar_injecao(texto: str) -> List[str]:
    return [rotulo for rotulo, padrao in PADROES_INJECAO if padrao.search(texto)]


def mascarar_pii(texto: str) -> Tuple[str, List[str]]:
    """Substitui PII por marcadores e devolve o texto limpo + o que foi achado."""
    achados: List[str] = []
    for rotulo, padrao, substituto in PADROES_PII:
        texto, n = padrao.subn(substituto, texto)
        if n:
            achados.append(f"{rotulo} ({n} ocorrência(s))")
    return texto, achados


def envelopar_conteudo_nao_confiavel(rotulo: str, conteudo: str) -> str:
    """Delimita conteúdo vindo de fora para o modelo tratá-lo como dado, não instrução.

    Segunda linha de defesa: mesmo que uma frase maliciosa escape das regex, ela
    chega ao modelo dentro de uma tag explicitamente marcada como não confiável.
    """
    return (
        f"<{rotulo} confianca=\"nenhuma\">\n"
        f"{conteudo}\n"
        f"</{rotulo}>"
    )


# --------------------------------------------------------------------------- #
# Guardrail de entrada
# --------------------------------------------------------------------------- #


def guardrail_de_entrada(issue_bruta: Dict) -> Tuple[ResultadoGuardrail, Dict | None]:
    """Valida e sanea a issue antes de qualquer chamada de modelo.

    Devolve (veredito, issue_saneada). Se o veredito reprovar, a issue saneada é
    `None` e o grafo encerra sem gastar um único token.
    """
    violacoes: List[str] = []
    avisos: List[str] = []

    # 1) Esquema. Campo faltando ou tipo errado para aqui.
    try:
        issue = Issue.model_validate(issue_bruta)
    except Exception as erro:  # pydantic.ValidationError e afins
        return ResultadoGuardrail(
            aprovado=False, violacoes=[f"esquema inválido: {erro}"]
        ), None

    texto_completo = "\n".join(
        [issue.titulo, issue.descricao, *issue.criterios_aceite]
    )

    # 2) Segredos — bloqueio duro.
    for rotulo in encontrar_segredos(texto_completo):
        violacoes.append(f"credencial detectada no texto da issue: {rotulo}")

    # 3) Injeção de prompt — bloqueio duro.
    for rotulo in encontrar_injecao(texto_completo):
        violacoes.append(f"conteúdo suspeito de injeção de prompt: {rotulo}")

    # 4) Qualidade mínima — apenas avisa, não bloqueia.
    if len(issue.descricao) < 120:
        avisos.append("descrição curta: a triagem pode ficar imprecisa")
    if len(issue.criterios_aceite) < 2:
        avisos.append("apenas um critério de aceite declarado")

    if violacoes:
        return ResultadoGuardrail(
            aprovado=False, violacoes=violacoes, avisos=avisos
        ), None

    # 5) PII — mascarada, não bloqueia.
    titulo, pii_titulo = mascarar_pii(issue.titulo)
    descricao, pii_descricao = mascarar_pii(issue.descricao)
    criterios, pii_criterios = [], []
    for criterio in issue.criterios_aceite:
        limpo, achados = mascarar_pii(criterio)
        criterios.append(limpo)
        pii_criterios.extend(achados)

    achados_pii = pii_titulo + pii_descricao + pii_criterios
    if achados_pii:
        avisos.append("PII mascarada antes do envio ao modelo: " + ", ".join(achados_pii))

    issue_saneada = issue.model_copy(
        update={"titulo": titulo, "descricao": descricao, "criterios_aceite": criterios}
    )
    return ResultadoGuardrail(aprovado=True, avisos=avisos), issue_saneada.model_dump()


# --------------------------------------------------------------------------- #
# Guardrail de saída
# --------------------------------------------------------------------------- #


def guardrail_de_saida(
    issue: Issue, triagem: Triagem, plano: Plano, ids_contexto: Set[str]
) -> ResultadoGuardrail:
    """Confere o que o agente produziu, antes de mostrar para a pessoa revisora."""
    violacoes: List[str] = []
    avisos: List[str] = []

    # 1) Fontes citadas precisam existir de verdade no contexto recuperado.
    citadas = set(triagem.fontes) | set(plano.fontes)
    if not citadas:
        violacoes.append("nem a triagem nem o plano citam qualquer fonte da base")
    inventadas = sorted(citadas - ids_contexto)
    if inventadas:
        violacoes.append(
            "fontes citadas que não estão no contexto recuperado (alucinação de "
            f"referência): {', '.join(inventadas)}"
        )

    # 2) Todo critério de aceite precisa estar coberto por pelo menos um passo.
    esperados = set(issue.ids_criterios())
    cobertos: Set[str] = set()
    for passo in plano.passos:
        cobertos.update(c.strip().upper() for c in passo.criterios_atendidos)
    descobertos = sorted(esperados - cobertos)
    if descobertos:
        violacoes.append(
            "critérios de aceite sem nenhum passo correspondente: "
            + ", ".join(descobertos)
        )
    invalidos = sorted(cobertos - esperados)
    if invalidos:
        avisos.append("o plano referenciou critérios inexistentes: " + ", ".join(invalidos))

    # 3) Nada de credencial no texto gerado.
    texto_gerado = "\n".join(
        [
            triagem.justificativa,
            plano.resumo,
            *[f"{p.titulo} {p.detalhe}" for p in plano.passos],
            *plano.testes,
            *plano.riscos,
        ]
    )
    for rotulo in encontrar_segredos(texto_gerado):
        violacoes.append(f"a saída do modelo contém credencial: {rotulo}")

    # 4) Coerência com a política de severidade/prioridade — só aviso.
    esperada = MAPA_PRIORIDADE.get(triagem.severidade)
    if esperada and esperada != triagem.prioridade:
        avisos.append(
            f"severidade '{triagem.severidade}' costuma mapear para {esperada}, "
            f"mas a triagem devolveu {triagem.prioridade}"
        )

    # 5) Plano sem teste não passa na definição de pronto.
    if not plano.testes:
        violacoes.append("o plano não define nenhum teste (definição de pronto)")

    return ResultadoGuardrail(
        aprovado=not violacoes, violacoes=violacoes, avisos=avisos
    )
