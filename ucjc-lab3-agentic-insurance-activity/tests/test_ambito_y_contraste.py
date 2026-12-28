"""Ámbito del servidor MCP, control de frecuencia sin asegurado y contraste del modo LLM."""

import asyncio
import dataclasses

import pytest
from fastmcp import Client

from analista import mcp_server, reglas, servicio
from analista.agentes import ambito_mcp
from analista.mcp_server import ENV_AMBITO
from analista.partes import leer_parte, ruta_parte
from analista.politica import componer_informe, indicios_fraude


def _llamar(herramienta, **argumentos):
    async def _ejecutar():
        async with Client(mcp_server.mcp) as cliente:
            return (await cliente.call_tool(herramienta, argumentos)).data

    return asyncio.run(_ejecutar())


@pytest.fixture
def ambito_p087(monkeypatch):
    parte = leer_parte(ruta_parte("P-087"))
    for variable, valor in ambito_mcp(parte).items():
        monkeypatch.setenv(variable, valor)
    return parte


def test_mcp_rechaza_datos_de_otro_cliente(ambito_p087):
    otro = "ASG-0001" if ambito_p087.id_asegurado != "ASG-0001" else "ASG-0002"
    assert _llamar("consultar_poliza", id_asegurado=otro)["error"] == "fuera_de_ambito"
    assert _llamar("historial_siniestros", id_asegurado=otro)["error"] == "fuera_de_ambito"
    assert _llamar("buscar_partes_similares", id_parte="P-001")["error"] == "fuera_de_ambito"


def test_mcp_permite_el_parte_en_analisis(ambito_p087):
    poliza = _llamar("consultar_poliza")  # sin argumentos: la del parte
    assert poliza["encontrada"] and poliza["id_asegurado"] == ambito_p087.id_asegurado
    assert "error" not in _llamar("historial_siniestros", id_asegurado=ambito_p087.id_asegurado)


def test_mcp_ambito_vacio_rechaza_todo(monkeypatch):
    monkeypatch.setenv(ENV_AMBITO["id_asegurado"], "")
    assert _llamar("historial_siniestros", id_asegurado="ASG-0001")["error"] == "fuera_de_ambito"


def test_frecuencia_se_comprueba_aunque_el_parte_no_traiga_asegurado():
    # Se busca un parte que dispare P-4.2 y se le quita el asegurado.
    for numero in range(1, 90):
        parte = leer_parte(ruta_parte(f"P-{numero:03d}"))
        clasificacion = reglas.clasificar(parte)
        verificacion = reglas.verificar(parte, clasificacion)
        if any(i.startswith("P-4.2") for i in indicios_fraude(parte, clasificacion, verificacion)):
            break
    else:
        pytest.skip("ningún parte dispara P-4.2")
    sin_asegurado = dataclasses.replace(parte, id_asegurado=None)
    assert any(i.startswith("P-4.2") for i in indicios_fraude(sin_asegurado, clasificacion, verificacion))


def _parte_automatico():
    for numero in range(1, 90):
        parte = leer_parte(ruta_parte(f"P-{numero:03d}"))
        if servicio.analizar(parte).nivel_aprobacion == "automatica":
            return parte
    pytest.skip("ningún parte es automático")


def test_contraste_frena_una_indemnizacion_rebajada_por_el_modelo():
    parte = _parte_automatico()
    clasificacion = reglas.clasificar(parte)
    verificacion = reglas.verificar(parte, clasificacion)
    propuesta = reglas.proponer(parte, clasificacion, verificacion)
    # El modelo, manipulado, cambia la cobertura y la indemnización.
    manipulada = verificacion.model_copy(
        update={"indemnizacion_estimada": max(verificacion.indemnizacion_estimada - 200, 0), "cobertura": "si"}
    )
    informe = componer_informe(parte, clasificacion, manipulada, propuesta, modo="llm")
    contrastado = servicio.contrastar_con_reglas(parte, informe)
    assert contrastado.nivel_aprobacion != "automatica"
    assert contrastado.requiere_aprobacion_humana


def test_contraste_mantiene_lo_que_coincide():
    parte = _parte_automatico()
    informe = servicio.analizar(parte)
    assert servicio.contrastar_con_reglas(parte, informe).nivel_aprobacion == "automatica"
