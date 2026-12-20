"""Lectura de los partes de siniestro (texto o PDF) en una estructura común."""

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from pypdf import PdfReader

from analista.config import DIR_PARTES

PATRON_ID = re.compile(r"Nº de parte:\s*(P-\d{3})")
PATRON_ASEGURADO = re.compile(r"Asegurado:.*?\((ASG-\d{4})\)")
PATRON_POLIZA = re.compile(r"Póliza:\s*(POL-[AHR]-\d{5})")
PATRON_FECHA = re.compile(r"Fecha de comunicación:\s*(\d{4}-\d{2}-\d{2})")
MARCAS_DESCRIPCION = ("Descripción del cliente:", "Descripción")


@dataclass(frozen=True)
class Parte:
    id_parte: str
    id_asegurado: str | None
    id_poliza: str | None
    fecha_comunicacion: date | None
    descripcion: str
    texto: str
    origen: str  # ruta del archivo, relativa a partes/

    @property
    def numero(self) -> int:
        return int(self.id_parte.split("-")[1])


def _texto_pdf(ruta: Path) -> str:
    return "\n".join(pagina.extract_text() or "" for pagina in PdfReader(ruta).pages)


def _buscar(patron: re.Pattern, texto: str) -> str | None:
    encontrado = patron.search(texto)
    return encontrado.group(1) if encontrado else None


def _descripcion(texto: str) -> str:
    """Devuelve lo que escribió el cliente: todo lo que hay tras la marca de descripción."""
    for marca in MARCAS_DESCRIPCION:
        posicion = texto.find("\n" + marca)
        if posicion >= 0:
            cuerpo = texto[posicion + len(marca) + 1 :]
            return " ".join(cuerpo.split())  # une las líneas cortadas del PDF
    return " ".join(texto.split())


def leer_parte(ruta: Path) -> Parte:
    ruta = Path(ruta)
    texto = _texto_pdf(ruta) if ruta.suffix.lower() == ".pdf" else ruta.read_text(encoding="utf-8")
    fecha = _buscar(PATRON_FECHA, texto)
    return Parte(
        id_parte=_buscar(PATRON_ID, texto) or ruta.stem,
        id_asegurado=_buscar(PATRON_ASEGURADO, texto),
        id_poliza=_buscar(PATRON_POLIZA, texto),
        fecha_comunicacion=date.fromisoformat(fecha) if fecha else None,
        descripcion=_descripcion(texto),
        texto=texto.strip(),
        origen=str(ruta.relative_to(DIR_PARTES)) if ruta.is_relative_to(DIR_PARTES) else str(ruta),
    )


def rutas_partes(directorio: Path = DIR_PARTES) -> list[Path]:
    rutas = [*directorio.glob("txt/*.txt"), *directorio.glob("pdf/*.pdf")]
    return sorted(rutas, key=lambda r: r.stem)


def cargar_partes(directorio: Path = DIR_PARTES) -> dict[str, Parte]:
    partes = (leer_parte(r) for r in rutas_partes(directorio))
    return {p.id_parte: p for p in partes}


def ruta_parte(id_parte: str, directorio: Path = DIR_PARTES) -> Path:
    for ruta in (directorio / "txt" / f"{id_parte}.txt", directorio / "pdf" / f"{id_parte}.pdf"):
        if ruta.exists():
            return ruta
    raise FileNotFoundError(f"No existe el parte {id_parte} en {directorio}")
