"""Servidor MCP de Aseguradora Norte con FastMCP.

Expone en solo lectura los datos de los CSV (pólizas, histórico y tarifario) y dos cálculos
deterministas. Ninguna tool modifica datos ni devuelve datos personales (P-5.1).

Ejecución (transporte stdio, el que usan los agentes de CrewAI):
    python -m analista.mcp_server
"""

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


@mcp.tool(annotations=SOLO_LECTURA)
def consultar_poliza(
    id_poliza: Annotated[str, Field(description="Identificador de la póliza, p. ej. POL-H-00156")] = "",
    id_asegurado: Annotated[str, Field(description="Identificador del asegurado, p. ej. ASG-0156")] = "",
) -> dict:
    """Devuelve el producto contratado, el estado de la póliza (activa, impagada o anulada),
    la fecha de alta y la matrícula si es de automóvil. Indica si póliza y asegurado coinciden."""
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
