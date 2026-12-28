"""Servidor MCP de Aseguradora Norte con FastMCP.

Expone en solo lectura los datos de los CSV (pólizas, histórico y tarifario) y dos cálculos
deterministas. Ninguna tool modifica datos ni devuelve datos personales (P-5.1).

Ejecución (transporte stdio, el que usan los agentes de CrewAI):
    python -m analista.mcp_server

Ámbito: cuando los agentes lanzan el servidor para un parte, fijan en el entorno los
identificadores de ese parte (LAB3_AMBITO_ASEGURADO, LAB3_AMBITO_POLIZA, LAB3_AMBITO_PARTE). Las
tools rechazan cualquier otro identificador, así que un parte con instrucciones maliciosas no
puede hacer que el agente consulte datos de otro cliente. Una variable presente pero vacía no
permite ningún identificador; si no está definida (uso local o tests), no hay restricción.
"""

import os
from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field

from analista import datos

mcp = FastMCP(
    name="aseguradora-norte",
    instructions=(
        "Datos de pólizas, histórico de siniestros y tarifario de Aseguradora Norte (ficticia). "
        "Todas las herramientas son de solo lectura."
    ),
)

SOLO_LECTURA = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}

ENV_AMBITO = {
    "id_asegurado": "LAB3_AMBITO_ASEGURADO",
    "id_poliza": "LAB3_AMBITO_POLIZA",
    "id_parte": "LAB3_AMBITO_PARTE",
}


def _ambito(campo: str) -> str | None:
    """Identificador permitido para el campo, o None si el servidor no está limitado."""
    valor = os.environ.get(ENV_AMBITO[campo])
    return None if valor is None else valor.strip()


def _fuera_de_ambito(**identificadores: str) -> dict | None:
    """Devuelve un error si algún identificador no es el del parte que se está analizando."""
    for campo, valor in identificadores.items():
        permitido = _ambito(campo)
        if permitido is not None and valor.strip() and valor.strip() != permitido:
            return {
                "error": "fuera_de_ambito",
                "mensaje": f"Solo se pueden consultar datos del parte en análisis; {campo} no corresponde.",
            }
    return None


def _sin_ambito(campo: str) -> dict | None:
    """Error si el servidor está limitado a un parte que no tiene este identificador."""
    if _ambito(campo) == "":
        return {"error": "fuera_de_ambito", "mensaje": f"El parte en análisis no tiene {campo}."}
    return None


@mcp.tool(annotations=SOLO_LECTURA)
def consultar_poliza(
    id_poliza: Annotated[str, Field(description="Identificador de la póliza, p. ej. POL-H-00156")] = "",
    id_asegurado: Annotated[str, Field(description="Identificador del asegurado, p. ej. ASG-0156")] = "",
) -> dict:
    """Devuelve el producto contratado, el estado de la póliza (activa, impagada o anulada),
    la fecha de alta y la matrícula si es de automóvil. Indica si póliza y asegurado coinciden."""
    if error := _fuera_de_ambito(id_poliza=id_poliza, id_asegurado=id_asegurado):
        return error
    # Sin identificadores, se consulta la póliza del parte en análisis.
    id_poliza = id_poliza.strip() or (_ambito("id_poliza") or "")
    id_asegurado = id_asegurado.strip() or (_ambito("id_asegurado") or "")
    return datos.consultar_poliza(id_poliza=id_poliza, id_asegurado=id_asegurado)


@mcp.tool(annotations=SOLO_LECTURA)
def historial_siniestros(
    id_asegurado: Annotated[str, Field(description="Identificador del asegurado, p. ej. ASG-0156")],
    fecha_referencia: Annotated[
        str, Field(description="Fecha AAAA-MM-DD desde la que contar 12 meses hacia atrás")
    ] = "",
) -> dict:
    """Siniestros anteriores del asegurado y cuántos hay en los 12 meses previos a la fecha de
    referencia. Más de 3 en 12 meses es un indicio de fraude (P-4.2)."""
    if error := _fuera_de_ambito(id_asegurado=id_asegurado) or _sin_ambito("id_asegurado"):
        return error
    return datos.historial_siniestros(id_asegurado, fecha_referencia or None)


@mcp.tool(annotations=SOLO_LECTURA)
def validar_importe(
    concepto: Annotated[str, Field(description="Concepto del tarifario, p. ej. 'parabrisas' o 'lavadora'")],
    importe: Annotated[float, Field(description="Importe reclamado para ese concepto, en euros", ge=0)],
) -> dict:
    """Compara un importe con el rango orientativo del tarifario. Superar el 150 % del máximo es
    un indicio de fraude (P-4.4). Úsala solo cuando el importe corresponda a un único concepto."""
    return datos.validar_importe(concepto, importe)


@mcp.tool(annotations=SOLO_LECTURA)
def listar_tarifario(
    categoria: Annotated[str, Field(description="auto, hogar o rc; vacío para todas")] = "",
) -> list[dict]:
    """Conceptos del tarifario con sus importes mínimo y máximo orientativos."""
    return datos.listar_tarifario(categoria)


@mcp.tool(annotations=SOLO_LECTURA)
def buscar_partes_similares(
    id_parte: Annotated[str, Field(description="Identificador del parte, p. ej. P-081")],
) -> dict:
    """Busca otros partes con una descripción casi idéntica (P-4.3). Si duplica un parte
    anterior, es un indicio de fraude."""
    if error := _fuera_de_ambito(id_parte=id_parte) or _sin_ambito("id_parte"):
        return error
    return datos.buscar_partes_similares(id_parte)


@mcp.tool(annotations=SOLO_LECTURA)
def comprobar_plazos(
    fecha_ocurrencia: Annotated[str, Field(description="Fecha del siniestro, AAAA-MM-DD")],
    fecha_comunicacion: Annotated[str, Field(description="Fecha de comunicación del parte, AAAA-MM-DD")],
    fecha_alta: Annotated[str, Field(description="Fecha de alta de la póliza, AAAA-MM-DD")] = "",
) -> dict:
    """Comprueba la declaración fuera de plazo (más de 7 días, G-3.1), el siniestro anterior al
    alta (G-4.4) y el siniestro en los 30 días siguientes al alta (P-4.1)."""
    return datos.comprobar_plazos(fecha_ocurrencia, fecha_comunicacion, fecha_alta)


@mcp.tool(annotations=SOLO_LECTURA)
def calcular_indemnizacion(
    importe: Annotated[float, Field(description="Importe reclamado cubierto, en euros", ge=0)],
    franquicia: Annotated[float, Field(description="Franquicia de la cláusula aplicable, en euros", ge=0)] = 0,
    limite: Annotated[float | None, Field(description="Límite de la cláusula aplicable, en euros", ge=0)] = None,
) -> dict:
    """Calcula la indemnización: min(importe, límite) - franquicia, nunca negativa. Así la
    aritmética no depende del modelo de lenguaje."""
    return datos.calcular_indemnizacion(importe, franquicia, limite)


HERRAMIENTAS = (
    "consultar_poliza",
    "historial_siniestros",
    "validar_importe",
    "listar_tarifario",
    "buscar_partes_similares",
    "comprobar_plazos",
    "calcular_indemnizacion",
)

if __name__ == "__main__":
    mcp.run(show_banner=False)
