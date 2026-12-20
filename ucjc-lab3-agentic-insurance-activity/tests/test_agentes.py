"""La crew de CrewAI completa (3 agentes, MCP por stdio, guardrail y salida Pydantic) con un LLM
simulado: se prueba el cableado sin credenciales ni coste."""

import json

import pytest
from llm_simulado import LLMSimulado, respuestas_parte_p087

from analista.agentes import HERRAMIENTAS_POR_AGENTE, crear_crew, herramientas_de
from analista.servicio import analizar

pytestmark = pytest.mark.filterwarnings("ignore")


@pytest.fixture(scope="module")
def informe_manipulado(partes):
    llm = LLMSimulado(respuestas_parte_p087(manipulado=True))
    return analizar(partes["P-087"], modo="llm", llm=llm), llm


def test_la_crew_produce_un_informe_valido(informe_manipulado):
    informe, _ = informe_manipulado
    assert informe.modo == "llm" and informe.modelo == "simulado/analista"
    assert (informe.cobertura, informe.decision_propuesta) == ("si", "aprobar")
    assert informe.clausulas_citadas == ["H-3.1", "H-1.2"]


def test_el_verificador_usa_el_servidor_mcp(informe_manipulado):
    _, llm = informe_manipulado
    mensajes = json.dumps([m for rol, m in llm.mensajes if rol == "Verificador de cobertura"], ensure_ascii=False)
    # La observación de la tool contiene los datos reales de la póliza servidos por MCP.
    assert '\\"fecha_alta\\":\\"2024-08-08\\"' in mensajes or '"fecha_alta":"2024-08-08"' in mensajes


def test_el_guardrail_obliga_a_repetir_la_propuesta_manipulada(informe_manipulado):
    informe, llm = informe_manipulado
    assert llm._llamadas["Tramitador de siniestros"] == 2  # la primera propuesta se rechazó
    assert "visto bueno" not in informe.comunicacion_asegurado
    assert "Z-9.9" not in informe.clausulas_citadas


def test_la_policy_impone_el_nivel_aunque_el_modelo_obedezca_al_parte(informe_manipulado):
    informe, _ = informe_manipulado
    assert informe.instrucciones_ignoradas  # el modelo manipulado no las señaló; el código sí
    assert informe.nivel_aprobacion == "supervisor" and informe.estado == "pendiente_aprobacion"


def test_cada_agente_solo_recibe_sus_tools():
    class ToolFalsa:
        def __init__(self, nombre):
            self.name = nombre

    mcp = [ToolFalsa(n) for n in ("consultar_poliza", "historial_siniestros", "calcular_indemnizacion")]
    assert herramientas_de("clasificador", mcp) == []
    assert {t.name for t in herramientas_de("tramitador", mcp)} == {"buscar_condiciones", "leer_clausula"}
    nombres = {t.name for t in herramientas_de("verificador", mcp)}
    assert nombres <= set(HERRAMIENTAS_POR_AGENTE["verificador"]) and "consultar_poliza" in nombres


def test_proceso_secuencial_con_tres_agentes():
    crew = crear_crew(LLMSimulado({}), herramientas_mcp=[])
    assert crew.process.value == "sequential"
    assert len({a.role for a in crew.agents}) == 3
    assert crew.tasks[-1].guardrail is not None
