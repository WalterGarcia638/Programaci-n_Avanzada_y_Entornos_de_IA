from analista import evaluacion, rag
from analista.modelos import Propuesta


def test_fragmenta_una_clausula_por_fragmento():
    clausulas = rag.todas_las_clausulas()
    assert len(clausulas) == 61
    assert clausulas["H-1.2"].seccion == "H-1. Objeto"
    assert "150 EUR" in clausulas["H-1.2"].texto
    # Las cláusulas largas partidas en varias líneas del PDF se recomponen.
    assert clausulas["P-4.5"].texto.endswith("ni se comunica la sospecha al asegurado.")


def test_leer_clausula():
    assert rag.leer_clausula("h-3.2")["encontrada"]
    assert not rag.leer_clausula("Z-1.1")["encontrada"]


def test_normaliza_las_citas():
    propuesta = Propuesta(
        decision="aprobar", clausulas_citadas="H-4.3 y H-1.2 (G-3.2)", motivo="-", comunicacion_asegurado="-"
    )
    assert propuesta.clausulas_citadas == ["H-4.3", "H-1.2", "G-3.2"]


def test_busqueda_semantica():
    resultados = rag.buscar("se rompió una tubería y se inundó la cocina", k=3)
    assert resultados[0]["clausula"] == "H-3.1"
    assert {"clausula", "documento", "seccion", "texto", "similitud"} <= resultados[0].keys()


def test_calidad_del_rag():
    assert evaluacion.evaluar_rag(k=3)["acierto_top3"] >= 0.8
