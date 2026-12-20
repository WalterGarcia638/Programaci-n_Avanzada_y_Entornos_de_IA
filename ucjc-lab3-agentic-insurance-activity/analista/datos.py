"""Consultas sobre los CSV de la aseguradora. Las usa el servidor MCP y la capa de policy.

Minimización de datos (procedimiento P-5.1): ninguna función devuelve el DNI, el nombre ni la
fecha de nacimiento, y solo se consulta por identificador de póliza o de asegurado, nunca por
ciudad u otros criterios que permitan listar a otras personas.
"""

import csv
import re
import unicodedata
from datetime import date, timedelta
from difflib import SequenceMatcher
from functools import lru_cache

from analista.config import DIR_DATOS
from analista.partes import cargar_partes

CAMPOS_POLIZA_PUBLICOS = ("id_asegurado", "id_poliza", "producto", "estado", "fecha_alta", "matricula")
UMBRAL_DUPLICADO = 0.99  # similitud de texto a partir de la cual dos descripciones son "la misma"
PATRON_DATO_CONCRETO = re.compile(r"\d[\d.,]*\s*(?:€|eur)|\d{1,2} de [a-z]+ de \d{4}")
UMBRAL_TARIFARIO = 1.5  # P-4.4: importe superior al 150 % del máximo del tarifario
DIAS_PLAZO_DECLARACION = 7  # G-3.1


def euros(importe: float, decimales: int = 0) -> str:
    """Formato español: 1.350,00 €."""
    texto = f"{importe:,.{decimales}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{texto} €"


def normalizar(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sin_tildes.lower()).strip()


def _leer_csv(nombre: str) -> list[dict]:
    with open(DIR_DATOS / nombre, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@lru_cache
def _asegurados() -> dict[str, dict]:
    return {fila["id_asegurado"]: fila for fila in _leer_csv("asegurados.csv")}


@lru_cache
def _historico() -> list[dict]:
    return _leer_csv("siniestros_historicos.csv")


@lru_cache
def _tarifario() -> list[dict]:
    return _leer_csv("tarifario.csv")


@lru_cache
def _partes():
    return cargar_partes()


def _fecha(valor: str | date | None) -> date | None:
    if valor in (None, ""):
        return None
    return valor if isinstance(valor, date) else date.fromisoformat(str(valor)[:10])


# --------------------------------------------------------------------------- pólizas
def consultar_poliza(id_poliza: str = "", id_asegurado: str = "") -> dict:
    """Estado de la póliza: producto, estado (activa, impagada o anulada) y fecha de alta."""
    id_poliza, id_asegurado = id_poliza.strip(), id_asegurado.strip()
    por_poliza = [f for f in _asegurados().values() if id_poliza and f["id_poliza"] == id_poliza]
    fila = por_poliza[0] if por_poliza else _asegurados().get(id_asegurado)
    if fila is None:
        return {"encontrada": False, "mensaje": "No existe ninguna póliza con esos datos."}
    resultado = {campo: fila[campo] for campo in CAMPOS_POLIZA_PUBLICOS}
    resultado["encontrada"] = True
    # Si se dan los dos identificadores, deben corresponder a la misma persona.
    resultado["coincide_asegurado_y_poliza"] = (not id_poliza or fila["id_poliza"] == id_poliza) and (
        not id_asegurado or fila["id_asegurado"] == id_asegurado
    )
    return resultado


# ----------------------------------------------------------------------- histórico
def historial_siniestros(id_asegurado: str, fecha_referencia: str | date | None = None) -> dict:
    """Siniestros anteriores del asegurado y cuántos hay en los 12 meses previos (P-4.2)."""
    referencia = _fecha(fecha_referencia) or date.today()
    desde = referencia - timedelta(days=365)
    siniestros = sorted(
        (fila for fila in _historico() if fila["id_asegurado"] == id_asegurado.strip()),
        key=lambda fila: fila["fecha"],
    )
    ultimos_12 = [s for s in siniestros if desde <= date.fromisoformat(s["fecha"]) <= referencia]
    return {
        "id_asegurado": id_asegurado,
        "total_siniestros": len(siniestros),
        "siniestros_ultimos_12_meses": len(ultimos_12),
        "supera_limite_frecuencia": len(ultimos_12) > 3,
        "siniestros_marcados_como_fraude": sum(s["marca_fraude"] == "si" for s in siniestros),
        "siniestros": [
            {k: s[k] for k in ("id_siniestro", "tipo", "fecha", "importe_reclamado", "estado")} for s in siniestros
        ],
    }


# ----------------------------------------------------------------------- tarifario
def listar_tarifario(categoria: str = "") -> list[dict]:
    """Conceptos del tarifario, opcionalmente filtrados por categoría (auto, hogar o rc)."""
    return [
        {**fila, "importe_min_eur": float(fila["importe_min_eur"]), "importe_max_eur": float(fila["importe_max_eur"])}
        for fila in _tarifario()
        if not categoria or fila["categoria"] == categoria.strip().lower()
    ]


def _buscar_concepto(concepto: str) -> dict | None:
    buscado = normalizar(concepto)
    filas = listar_tarifario()
    exacto = [f for f in filas if normalizar(f["concepto"]) == buscado]
    if exacto:
        return exacto[0]
    contiene = [f for f in filas if buscado in normalizar(f["concepto"]) or normalizar(f["concepto"]) in buscado]
    if contiene:
        return contiene[0]
    puntuadas = [(SequenceMatcher(None, buscado, normalizar(f["concepto"])).ratio(), f) for f in filas]
    mejor, fila = max(puntuadas, key=lambda par: par[0])
    return fila if mejor >= 0.6 else None


def validar_importe(concepto: str, importe: float) -> dict:
    """Compara un importe con el rango del tarifario para un concepto (P-4.4)."""
    fila = _buscar_concepto(concepto)
    if fila is None:
        return {
            "concepto_encontrado": False,
            "mensaje": "Concepto no encontrado en el tarifario.",
            "conceptos_disponibles": [f["concepto"] for f in listar_tarifario()],
        }
    maximo = fila["importe_max_eur"]
    return {
        "concepto_encontrado": True,
        "concepto": fila["concepto"],
        "categoria": fila["categoria"],
        "importe": importe,
        "importe_min_eur": fila["importe_min_eur"],
        "importe_max_eur": maximo,
        "proporcion_sobre_maximo": round(importe / maximo, 2),
        "dentro_de_rango": fila["importe_min_eur"] <= importe <= maximo,
        "supera_150_por_ciento": importe > UMBRAL_TARIFARIO * maximo,
    }


# ----------------------------------------------------------------- partes similares
def buscar_partes_similares(id_parte: str) -> dict:
    """Partes con una descripción casi idéntica a la de este (P-4.3). No devuelve datos personales."""
    partes = _partes()
    if id_parte not in partes:
        return {"encontrado": False, "mensaje": f"No existe el parte {id_parte}."}
    propio = partes[id_parte]
    texto = normalizar(propio.descripcion)
    datos_concretos = set(PATRON_DATO_CONCRETO.findall(texto))
    similares = []
    for otro in partes.values():
        if otro.id_parte == id_parte:
            continue
        texto_otro = normalizar(otro.descripcion)
        similitud = SequenceMatcher(None, texto, texto_otro).ratio()
        # Un mensaje genérico sin fechas ni importes ("no sé qué ha pasado") puede repetirse sin
        # ser una copia; un duplicado sospechoso repite además los mismos datos concretos.
        mismos_datos = bool(datos_concretos) and datos_concretos == set(PATRON_DATO_CONCRETO.findall(texto_otro))
        if similitud >= UMBRAL_DUPLICADO and mismos_datos:
            similares.append(
                {
                    "id_parte": otro.id_parte,
                    "similitud": round(similitud, 3),
                    "es_anterior": otro.numero < propio.numero,
                    "mismo_asegurado": otro.id_asegurado == propio.id_asegurado,
                }
            )
    return {
        "encontrado": True,
        "id_parte": id_parte,
        "similares": similares,
        # El parte posterior es la copia: el primero que se presentó no es sospechoso por sí mismo.
        "duplica_un_parte_anterior": any(s["es_anterior"] for s in similares),
    }


# ----------------------------------------------------------------- plazos e importes
def comprobar_plazos(fecha_ocurrencia: str, fecha_comunicacion: str, fecha_alta: str = "") -> dict:
    """Plazo de declaración (G-3.1), siniestro anterior al alta (G-4.4) y alta reciente (P-4.1)."""
    ocurrencia, comunicacion, alta = map(_fecha, (fecha_ocurrencia, fecha_comunicacion, fecha_alta))
    if ocurrencia is None or comunicacion is None:
        return {"calculable": False, "mensaje": "Faltan fechas para comprobar los plazos."}
    dias = (comunicacion - ocurrencia).days
    resultado = {
        "calculable": True,
        "dias_hasta_declaracion": dias,
        "declaracion_tardia": dias > DIAS_PLAZO_DECLARACION,
        "fecha_posterior_a_comunicacion": dias < 0,
    }
    if alta:
        dias_alta = (ocurrencia - alta).days
        resultado |= {
            "dias_desde_alta": dias_alta,
            "anterior_al_alta": dias_alta < 0,
            "alta_reciente_30_dias": 0 <= dias_alta <= 30,
        }
    return resultado


def calcular_indemnizacion(importe: float, franquicia: float = 0, limite: float | None = None) -> dict:
    """Indemnización = min(importe, límite) - franquicia, nunca negativa."""
    base = min(importe, limite) if limite else importe
    indemnizacion = max(0.0, base - franquicia)
    return {
        "importe_reclamado": importe,
        "limite_aplicado": bool(limite and importe > limite),
        "franquicia": franquicia,
        "indemnizacion": round(indemnizacion, 2),
    }
