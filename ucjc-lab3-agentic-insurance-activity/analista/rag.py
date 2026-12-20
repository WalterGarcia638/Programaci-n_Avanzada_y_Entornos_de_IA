"""RAG con Chroma sobre las condiciones de las pólizas (docs/*.pdf).

Diseño:
- Fragmentación por cláusula: cada fragmento es una cláusula numerada (p. ej. "H-3.2"),
  precedida del título de su sección. Las cláusulas son cortas (20-60 palabras), autocontenidas
  y son la unidad que hay que citar, así que fragmentar por tamaño fijo mezclaría cláusulas y
  haría la cita ambigua. El identificador va en los metadatos, de modo que la cita sale del
  documento recuperado y no del modelo.
- Embeddings multilingües (paraphrase-multilingual-MiniLM-L12-v2, vía fastembed/ONNX): los
  documentos y las consultas están en español y el modelo por defecto de Chroma es inglés.
- Chroma persistente en chroma_db/. Los vectores se calculan aquí y se pasan a Chroma, así el
  índice no depende de la función de embeddings registrada en la colección.
"""

import re
from contextlib import suppress
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import chromadb
from chromadb.errors import NotFoundError
from pypdf import PdfReader

from analista.config import COLECCION_CHROMA, DIR_CHROMA, DIR_DOCS, DIR_MODELOS, MODELO_EMBEDDINGS

PATRON_CLAUSULA = re.compile(r"^([GAHRP]-\d+\.\d+)\s+(.*)")
PATRON_SECCION = re.compile(r"^([GAHRP]-\d+)\.\s+(.*)")
PATRON_ID_CLAUSULA = re.compile(r"\b[A-Z]-\d+\.\d+\b")  # cualquier letra: así se detectan las inventadas


@dataclass(frozen=True)
class Clausula:
    id: str
    documento: str
    titulo_documento: str
    seccion: str
    texto: str

    @property
    def texto_indexado(self) -> str:
        return f"{self.titulo_documento}. {self.seccion}. {self.id} {self.texto}"


def extraer_clausulas(ruta_pdf: Path) -> list[Clausula]:
    lineas = [
        linea.strip()
        for pagina in PdfReader(ruta_pdf).pages
        for linea in (pagina.extract_text() or "").splitlines()
        if linea.strip()
    ]
    titulo = lineas[0]
    clausulas: list[Clausula] = []
    seccion, actual, texto = "", None, []

    def cerrar():
        if actual:
            clausulas.append(Clausula(actual, ruta_pdf.name, titulo, seccion, " ".join(texto)))

    for linea in lineas[1:]:
        if m := PATRON_CLAUSULA.match(linea):
            cerrar()
            actual, texto = m.group(1), [m.group(2)]
        elif m := PATRON_SECCION.match(linea):
            cerrar()
            actual, texto = None, []
            seccion = f"{m.group(1)}. {m.group(2)}"
        elif actual:
            texto.append(linea)  # continuación de una cláusula partida en varias líneas
    cerrar()
    return clausulas


@lru_cache
def todas_las_clausulas() -> dict[str, Clausula]:
    return {c.id: c for ruta in sorted(DIR_DOCS.glob("*.pdf")) for c in extraer_clausulas(ruta)}


def clausula_existe(id_clausula: str) -> bool:
    return id_clausula in todas_las_clausulas()


@lru_cache
def _modelo_embeddings():
    from fastembed import TextEmbedding

    return TextEmbedding(MODELO_EMBEDDINGS, cache_dir=str(DIR_MODELOS))


def _vectores(textos: list[str]) -> list[list[float]]:
    return [v.tolist() for v in _modelo_embeddings().embed(textos)]


def construir_indice(forzar: bool = False, directorio: Path = DIR_CHROMA) -> int:
    """Crea (o reutiliza) la colección de Chroma. Devuelve el número de fragmentos."""
    cliente = chromadb.PersistentClient(path=str(directorio))
    clausulas = list(todas_las_clausulas().values())
    if forzar:
        with suppress(NotFoundError):  # si no existía, no hay nada que borrar
            cliente.delete_collection(COLECCION_CHROMA)
    coleccion = cliente.get_or_create_collection(
        COLECCION_CHROMA, metadata={"hnsw:space": "cosine", "modelo": MODELO_EMBEDDINGS}
    )
    if coleccion.count() != len(clausulas):
        coleccion.upsert(
            ids=[c.id for c in clausulas],
            documents=[c.texto_indexado for c in clausulas],
            embeddings=_vectores([c.texto_indexado for c in clausulas]),
            metadatas=[{"clausula": c.id, "documento": c.documento, "seccion": c.seccion} for c in clausulas],
        )
    return coleccion.count()


@lru_cache
def _coleccion(directorio: str = str(DIR_CHROMA)):
    construir_indice(directorio=Path(directorio))
    return chromadb.PersistentClient(path=directorio).get_collection(COLECCION_CHROMA)


def buscar(consulta: str, k: int = 4, documento: str | None = None) -> list[dict]:
    """Cláusulas más parecidas a la consulta, con su identificador para citarlas."""
    filtro = {"documento": documento} if documento else None
    respuesta = _coleccion().query(query_embeddings=_vectores([consulta]), n_results=k, where=filtro)
    clausulas = todas_las_clausulas()
    return [
        {
            "clausula": id_,
            "documento": clausulas[id_].documento,
            "seccion": clausulas[id_].seccion,
            "texto": clausulas[id_].texto,
            "similitud": round(1 - distancia, 3),
        }
        for id_, distancia in zip(respuesta["ids"][0], respuesta["distances"][0], strict=True)
    ]


def leer_clausula(id_clausula: str) -> dict:
    clausula = todas_las_clausulas().get(id_clausula.strip().upper())
    if clausula is None:
        return {"encontrada": False, "mensaje": f"No existe la cláusula {id_clausula}."}
    return {
        "encontrada": True,
        "clausula": clausula.id,
        "documento": clausula.documento,
        "seccion": clausula.seccion,
        "texto": clausula.texto,
    }


def formatear(resultados: list[dict]) -> str:
    return (
        "\n\n".join(
            f"[{r['clausula']}] ({r['documento']} · {r['seccion']}, similitud {r['similitud']})\n{r['texto']}"
            for r in resultados
        )
        or "Sin resultados."
    )
