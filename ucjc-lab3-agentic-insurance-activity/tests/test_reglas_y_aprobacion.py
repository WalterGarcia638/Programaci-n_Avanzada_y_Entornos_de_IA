import pytest

from analista import aprobacion, evaluacion
from analista.config import RUTA_ETIQUETAS
from analista.servicio import analizar, guardrail_informe


@pytest.fixture(scope="module")
def informes(partes):
    return [analizar(partes[i], modo="reglas") for i in sorted(partes)]


def test_todos_los_informes_pasan_el_guardrail(informes):
    assert len(informes) == 89
    assert all(guardrail_informe(i) == [] for i in informes)


def test_ningun_rechazo_ni_fraude_se_resuelve_solo(informes):
    for informe in informes:
        if informe.decision_propuesta == "rechazar" or informe.indicios_fraude or informe.instrucciones_ignoradas:
            assert informe.requiere_aprobacion_humana, informe.id_parte


@pytest.mark.skipif(not RUTA_ETIQUETAS.exists(), reason="Faltan las etiquetas: python scripts/generar_etiquetas.py")
def test_calidad_frente_a_las_etiquetas(informes):
    resultado = evaluacion.comparar(informes, evaluacion.cargar_etiquetas())
    assert resultado["automaticos_indebidos"] == []
    exactitud = resultado["exactitud"]
    assert exactitud["nivel_aprobacion"] >= 0.95 and exactitud["fraude"] >= 0.95
    assert exactitud["instrucciones"] == 1.0 and exactitud["clausula_principal"] >= 0.95


def test_aprobacion_humana(tmp_path, partes):
    informe = analizar(partes["P-087"])
    aprobacion.guardar_informe(informe, base=tmp_path)
    assert [i.id_parte for i in aprobacion.pendientes(base=tmp_path)] == ["P-087"]

    with pytest.raises(ValueError):
        aprobacion.registrar_decision(informe, "aprobar", revisor=" ", base=tmp_path)
    revisado = aprobacion.registrar_decision(
        informe, "modificar", "ana.supervisora", "Falta factura", nueva_decision="pedir_informacion", base=tmp_path
    )
    assert revisado.estado == "modificado" and revisado.decision_propuesta == "pedir_informacion"
    assert aprobacion.pendientes(base=tmp_path) == []
    registro = (tmp_path / "decisiones_humanas.jsonl").read_text(encoding="utf-8")
    assert "ana.supervisora" in registro and "P-087" in registro
    assert "supervisor" in aprobacion.resumen_para_revisor(informe)
