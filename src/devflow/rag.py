"""RAG local: indexação e busca sobre arquivos Markdown, sem rede e sem banco vetorial.

A base fica em `data/kb/*.md`. Cada arquivo é quebrado em trechos pelos títulos
de nível 2 (`## `), e a busca usa BM25 — o mesmo ranqueamento léxico que o
Elasticsearch usa por padrão. Escolhemos BM25 em vez de embeddings de propósito:

  * roda 100% offline, sem chamada de API e sem baixar modelo;
  * é determinístico, então o resultado da aula é sempre o mesmo;
  * para uma base pequena de documentos internos com vocabulário técnico
    (nomes de serviço, códigos de incidente), casamento léxico funciona bem.

Trocar por embeddings depois é uma troca de implementação da classe
`BaseConhecimento`, sem tocar nos nós do grafo.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List

# Palavras muito frequentes em português que não ajudam a discriminar trechos.
STOPWORDS = {
    "a", "ao", "aos", "as", "com", "como", "da", "das", "de", "do", "dos", "e",
    "em", "essa", "esse", "esta", "este", "eu", "foi", "for", "isso", "ja",
    "mais", "mas", "me", "mesmo", "na", "nao", "nas", "no", "nos", "ou", "para",
    "pela", "pelo", "por", "que", "quando", "se", "sem", "ser", "seu", "sua",
    "sao", "tem", "um", "uma", "uns", "umas", "vai", "ate", "the", "of", "to",
}

_TOKEN = re.compile(r"[a-z0-9_\-\.]+")


def _radical(termo: str) -> str:
    """Stemmer mínimo de português: aproxima singular e plural.

    Sem isso, "cupom" (na issue) e "cupons" (na base) seriam termos diferentes e
    o trecho certo não seria recuperado. É um recorte deliberado — resolve o
    caso do plural, que domina em texto técnico, sem trazer um Snowball inteiro.
    """
    if len(termo) <= 4:
        return termo
    if termo.endswith("ns"):        # cupons -> cupom
        return termo[:-2] + "m"
    if termo.endswith("oes"):       # transacoes -> transacao
        return termo[:-3] + "ao"
    if termo.endswith("s"):         # testes -> teste
        return termo[:-1]
    return termo


def tokenizar(texto: str) -> List[str]:
    """Normaliza acentos, quebra em tokens, remove stopwords e reduz ao radical."""
    texto = texto.lower()
    for origem, destino in (
        ("áàâã", "a"), ("éê", "e"), ("í", "i"), ("óôõ", "o"), ("ú", "u"), ("ç", "c")
    ):
        for c in origem:
            texto = texto.replace(c, destino)
    return [
        _radical(t)
        for t in _TOKEN.findall(texto)
        if len(t) > 2 and t not in STOPWORDS
    ]


@dataclass
class Trecho:
    """Unidade indexável: uma seção `##` de um documento."""

    id: str            # ex.: "arquitetura-checkout#3"
    documento: str     # nome do arquivo sem extensão
    titulo: str        # texto do cabeçalho da seção
    texto: str
    tokens: List[str]


class BaseConhecimento:
    """Índice BM25 em memória sobre os Markdowns da pasta informada."""

    # Constantes clássicas do BM25.
    K1 = 1.5
    B = 0.75

    def __init__(self, trechos: List[Trecho]) -> None:
        self.trechos = trechos
        self._frequencias: List[Counter] = [Counter(t.tokens) for t in trechos]
        self._tamanhos = [len(t.tokens) for t in trechos]
        self._tamanho_medio = (sum(self._tamanhos) / len(trechos)) if trechos else 0.0
        self._df: Dict[str, int] = Counter()
        for freq in self._frequencias:
            for termo in freq:
                self._df[termo] += 1

    # -- construção ------------------------------------------------------- #

    @classmethod
    def a_partir_do_diretorio(cls, diretorio: Path) -> "BaseConhecimento":
        trechos: List[Trecho] = []
        for arquivo in sorted(Path(diretorio).glob("*.md")):
            trechos.extend(cls._quebrar(arquivo))
        if not trechos:
            raise FileNotFoundError(f"nenhum documento .md encontrado em {diretorio}")
        return cls(trechos)

    @staticmethod
    def _quebrar(arquivo: Path) -> Iterable[Trecho]:
        """Quebra o arquivo em seções de nível 2 (`## `)."""
        conteudo = arquivo.read_text(encoding="utf-8")
        documento = arquivo.stem
        partes = re.split(r"^##\s+", conteudo, flags=re.MULTILINE)
        # partes[0] é o cabeçalho `#` do arquivo; ignoramos como trecho próprio.
        for indice, parte in enumerate(partes[1:], start=1):
            linhas = parte.strip().splitlines()
            if not linhas:
                continue
            titulo = linhas[0].strip()
            corpo = "\n".join(linhas[1:]).strip()
            texto = f"{titulo}\n{corpo}".strip()
            yield Trecho(
                id=f"{documento}#{indice}",
                documento=documento,
                titulo=titulo,
                texto=texto,
                tokens=tokenizar(texto),
            )

    # -- busca ------------------------------------------------------------- #

    def _idf(self, termo: str) -> float:
        n = len(self.trechos)
        df = self._df.get(termo, 0)
        return math.log(1 + (n - df + 0.5) / (df + 0.5))

    def buscar(self, consulta: str, k: int = 4) -> List[dict]:
        """Devolve os `k` trechos mais relevantes, já em formato de dicionário."""
        termos = tokenizar(consulta)
        pontuacoes: List[tuple[float, Trecho]] = []

        for indice, trecho in enumerate(self.trechos):
            freq = self._frequencias[indice]
            tamanho = self._tamanhos[indice] or 1
            score = 0.0
            for termo in termos:
                f = freq.get(termo, 0)
                if not f:
                    continue
                numerador = f * (self.K1 + 1)
                denominador = f + self.K1 * (
                    1 - self.B + self.B * tamanho / (self._tamanho_medio or 1)
                )
                score += self._idf(termo) * numerador / denominador
            if score > 0:
                pontuacoes.append((score, trecho))

        pontuacoes.sort(key=lambda par: par[0], reverse=True)
        return [
            {
                "id": trecho.id,
                "documento": trecho.documento,
                "titulo": trecho.titulo,
                "texto": trecho.texto,
                "score": round(score, 3),
            }
            for score, trecho in pontuacoes[:k]
        ]

    @property
    def ids(self) -> List[str]:
        return [t.id for t in self.trechos]
