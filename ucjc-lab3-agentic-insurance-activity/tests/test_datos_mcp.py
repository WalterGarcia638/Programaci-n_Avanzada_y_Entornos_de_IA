import asyncio
import sys

from fastmcp import Client

from analista import datos
from analista.mcp_server import HERRAMIENTAS, mcp


def test_lee_los_89_partes_txt_y_pdf(partes):
    assert len(partes) == 89
    assert sum(p.origen.startswith("pdf") for p in partes.values()) == 8
    pdf = partes["P-087"]
    assert pdf.id_asegurado == "ASG-0156" and pdf.id_poliza == "POL-H-00156"
    assert pdf.descripcion.startswith("el 27 de octubre de 2026")


def test_consultar_poliza_no_devuelve_datos_personales():
    poliza = datos.consultar_poliza("POL-H-00156", "ASG-0156")
    assert poliza["estado"] == "activa" and poliza["coincide_asegurado_y_poliza"]
    assert not {"dni", "nombre", "fecha_nacimiento"} & poliza.keys()


def test_detecta_poliza_de_otro_asegurado():
    assert datos.consultar_poliza("POL-H-00156", "ASG-0001")["coincide_asegurado_y_poliza"] is False
    assert datos.consultar_poliza("POL-X-99999")["encontrada"] is False


def test_historial_cuenta_los_ultimos_12_meses():
    historial = datos.historial_siniestros("ASG-0283", "2026-11-01")
    assert historial["siniestros_ultimos_12_meses"] == 4 and historial["supera_limite_frecuencia"]


def test_validar_importe_detecta_mas_del_150_por_ciento():
    assert datos.validar_importe("parabrisas", 1840)["supera_150_por_ciento"]
    assert not datos.validar_importe("Parabrisas", 500)["supera_150_por_ciento"]
    assert datos.validar_importe("nave espacial", 10)["concepto_encontrado"] is False


def test_duplicados_solo_marca_las_copias_posteriores():
    marcados = [
        i
        for i in ("P-020", "P-027", "P-081", "P-082", "P-061", "P-088", "P-089")
        if datos.buscar_partes_similares(i)["duplica_un_parte_anterior"]
    ]
    assert marcados == ["P-081", "P-082"]  # los mensajes genéricos repetidos (P-061...) no


def test_plazos_e_indemnizacion():
    plazos = datos.comprobar_plazos("2026-10-27", "2026-11-10", "2026-10-20")
    assert plazos["declaracion_tardia"] and plazos["alta_reciente_30_dias"]
    assert datos.calcular_indemnizacion(3210, 150, 3000)["indemnizacion"] == 2850
    assert datos.calcular_indemnizacion(100, 300)["indemnizacion"] == 0


def test_servidor_mcp_expone_las_tools_de_solo_lectura():
    async def listar():
        async with Client(mcp) as cliente:
            return await cliente.list_tools()

    tools = asyncio.run(listar())
    assert {t.name for t in tools} == set(HERRAMIENTAS)
    assert all(t.annotations.readOnlyHint for t in tools)


def test_servidor_mcp_por_stdio():
    configuracion = {"mcpServers": {"aseguradora": {"command": sys.executable, "args": ["-m", "analista.mcp_server"]}}}

    async def llamar():
        async with Client(configuracion) as cliente:
            return (await cliente.call_tool("consultar_poliza", {"id_poliza": "POL-A-00001"})).data

    assert asyncio.run(llamar())["producto"] == "auto_terceros"
