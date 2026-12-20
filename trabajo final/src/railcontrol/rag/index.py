"""RAG sobre la base de conocimiento de procedimientos.

Decisión de diseño: recuperación léxica BM25 con normalización para español
(minúsculas, sin tildes, sin palabras vacías y con un lematizado ligero).
Motivos: funciona sin conexión, sin descargar modelos de embeddings, es
determinista (testeable) y es suficiente para un corpus pequeño de
procedimientos con vocabulario técnico muy concreto. La interfaz ``search``
permite cambiarlo por embeddings sin tocar el agente.

Cada documento se trocea por secciones ``##``; cada trozo conserva el código
del documento y el título de la sección para poder citar la fuente.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from rank_bm25 import BM25Okapi

from railcontrol.monitoring import metrics

log = logging.getLogger(__name__)

_STOPWORDS = set(
    [
        "a",
        "al",
        "algo",
        "algun",
        "alguna",
        "algunas",
        "alguno",
        "algunos",
        "ante",
        "antes",
        "como",
        "con",
        "contra",
        "cual",
        "cuales",
        "cuando",
        "de",
        "del",
        "desde",
        "donde",
        "durante",
        "e",
        "el",
        "ella",
        "ellas",
        "ellos",
        "en",
        "entre",
        "era",
        "es",
        "esa",
        "esas",
        "ese",
        "eso",
        "esos",
        "esta",
        "estan",
        "estas",
        "este",
        "esto",
        "estos",
        "fue",
        "ha",
        "han",
        "hay",
        "la",
        "las",
        "le",
        "les",
        "lo",
        "los",
        "mas",
        "me",
        "mi",
        "muy",
        "ni",
        "no",
        "nos",
        "o",
        "os",
        "otra",
        "otro",
        "para",
        "pero",
        "poco",
        "por",
        "que",
        "quien",
        "se",
        "sea",
        "segun",
        "ser",
        "si",
        "sin",
        "sobre",
        "son",
        "su",
        "sus",
        "tambien",
        "te",
        "tiene",
        "tienen",
        "todo",
        "todos",
        "tras",
        "tu",
        "un",
        "una",
        "unas",
        "uno",
        "unos",
        "y",
        "ya",
        "debe",
        "deben",
        "puede",
        "pueden",
        "hace",
        "qué",
        "cómo",
        "cuál",
    ]
)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _stem(token: str) -> str:
    # Lematizado muy ligero: quita plurales y algunas terminaciones frecuentes.
    for suffix in ("aciones", "acion", "mente", "es", "s"):
        if len(token) > len(suffix) + 3 and token.endswith(suffix):
            return token[: -len(suffix)]
    return token


def tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", normalize(text))
    return [_stem(t) for t in tokens if t not in _STOPWORDS and len(t) > 1]


@dataclass(frozen=True)
class Chunk:
    doc_id: str  # p. ej. "PRO-01"
    doc_title: str
    section: str
    text: str
    path: str

    @property
    def citation(self) -> str:
        return f"[{self.doc_id} · {self.section}]"


@dataclass(frozen=True)
class SearchResult:
    chunk: Chunk
    score: float

    def to_dict(self) -> dict:
        return {
            "doc_id": self.chunk.doc_id,
            "doc_title": self.chunk.doc_title,
            "section": self.chunk.section,
            "citation": self.chunk.citation,
            "score": round(self.score, 3),
            "text": self.chunk.text,
            "path": self.chunk.path,
        }


def chunk_markdown(text: str, path: str) -> list[Chunk]:
    lines = text.splitlines()
    header = next((ln for ln in lines if ln.startswith("# ")), f"# {Path(path).stem}")
    header = header[2:].strip()
    if "·" in header:
        doc_id, doc_title = (p.strip() for p in header.split("·", 1))
    else:
        doc_id, doc_title = Path(path).stem, header

    chunks: list[Chunk] = []
    section, buf = "Introducción", []

    def flush() -> None:
        body = "\n".join(buf).strip()
        # Se ignoran trozos vacíos o que solo contienen el aviso del documento.
        if body and not (body.startswith(">") and "\n" not in body):
            chunks.append(Chunk(doc_id, doc_title, section, body, path))

    for line in lines:
        if line.startswith("# "):
            continue
        if line.startswith("## "):
            flush()
            section, buf = line[3:].strip(), []
        else:
            buf.append(line)
    flush()
    return chunks


class KnowledgeBase:
    def __init__(self, chunks: list[Chunk]) -> None:
        self.chunks = chunks
        corpus = [tokenize(f"{c.doc_title} {c.section} {c.section} {c.text}") for c in chunks]
        self._bm25 = BM25Okapi(corpus) if corpus else None

    @classmethod
    def from_directory(cls, directory: Path) -> KnowledgeBase:
        chunks: list[Chunk] = []
        for path in sorted(directory.glob("*")):
            if path.suffix.lower() not in (".md", ".txt") or path.name.lower() == "readme.md":
                continue
            chunks += chunk_markdown(path.read_text(encoding="utf-8"), path.name)
        log.info("Base de conocimiento: %d trozos de %s", len(chunks), directory)
        return cls(chunks)

    @property
    def documents(self) -> list[dict]:
        seen: dict[str, dict] = {}
        for c in self.chunks:
            seen.setdefault(c.doc_id, {"doc_id": c.doc_id, "title": c.doc_title, "sections": 0})
            seen[c.doc_id]["sections"] += 1
        return list(seen.values())

    def search(self, query: str, top_k: int = 4, min_score: float = 0.5) -> list[SearchResult]:
        metrics.RAG_QUERIES.inc()
        if not self._bm25 or not query.strip():
            return []
        tokens = tokenize(query)
        if not tokens:
            return []
        scores = self._bm25.get_scores(tokens)
        ranked = sorted(zip(self.chunks, scores, strict=True), key=lambda x: -x[1])
        return [SearchResult(c, float(s)) for c, s in ranked[:top_k] if s >= min_score]
