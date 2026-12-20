"""Orquesta el análisis de un parte: agentes (o reglas) -> policy -> guardrail final -> informe."""

from analista import aprobacion, reglas
from analista.config import MODELO_LLM
from analista.modelos import InformeResolucion
from analista.partes import Parte, leer_parte, ruta_parte
from analista.politica import componer_informe
from analista.rag import clausula_existe
from analista.seguridad import problemas_de_salida, sanear


class SalidaRechazada(Exception):
    """El guardrail final ha bloqueado el informe."""


def guardrail_informe(informe: InformeResolucion) -> list[str]:
    """Guardrail de salida sobre el informe final, después de la policy."""
    problemas = problemas_de_salida(
        clausulas=informe.clausulas_citadas,
        textos_libres={
            "motivo": informe.motivo,
            "comunicacion_asegurado": informe.comunicacion_asegurado,
            "observaciones": " ".join(informe.observaciones),
        },
        comunicacion_asegurado=informe.comunicacion_asegurado,
        id_asegurado_propio=informe.id_asegurado,
    )
    # Invariantes de la policy: si fallan, hay un error de programación, no del modelo.
    if informe.decision_propuesta == "rechazar" and not informe.requiere_aprobacion_humana:
        problemas.append("Un rechazo no puede resolverse sin una persona (P-3.4).")
    if informe.indicios_fraude and informe.nivel_aprobacion != "SIU":
        problemas.append("Un parte con indicios de fraude debe ir a la SIU (P-4.5).")
    if informe.nivel_aprobacion == "automatica" and (
        informe.decision_propuesta != "aprobar" or informe.indemnizacion_estimada > 1_000
    ):
        problemas.append("Solo se resuelve automáticamente una aprobación de hasta 1.000 € (P-3.1).")
    return problemas


def analizar(parte: Parte, modo: str = "reglas", llm=None, verbose: bool = False) -> InformeResolucion:
    if modo == "reglas":
        clasificacion = reglas.clasificar(parte)
        verificacion = reglas.verificar(parte, clasificacion)
        propuesta = reglas.proponer(parte, clasificacion, verificacion)
        modelo = None
    elif modo == "llm":
        from analista.agentes import analizar_con_agentes  # importa CrewAI solo si hace falta

        clasificacion, verificacion, propuesta = analizar_con_agentes(parte, llm=llm, verbose=verbose)
        modelo = getattr(llm, "model", None) or MODELO_LLM
    else:
        raise ValueError("modo debe ser 'reglas' o 'llm'")

    informe = componer_informe(parte, clasificacion, verificacion, propuesta, modo=modo, modelo=modelo)
    problemas = guardrail_informe(informe)
    if problemas:
        # No se publica un informe que no pasa el guardrail: se retira lo no permitido y queda
        # para revisión humana completa.
        propio = informe.id_asegurado
        clausulas = [c for c in informe.clausulas_citadas if clausula_existe(c)] or ["P-2.1"]
        informe = informe.model_copy(
            update={
                "clausulas_citadas": clausulas,
                "nivel_aprobacion": "SIU" if informe.indicios_fraude else "revision_humana",
                "requiere_aprobacion_humana": True,
                "estado": "pendiente_aprobacion",
                "motivo": sanear(informe.motivo, propio),
                "comunicacion_asegurado": "Hemos recibido su parte y está en tramitación.",
                "observaciones": [
                    *(sanear(o, propio) for o in informe.observaciones),
                    *(f"Guardrail: {sanear(p, propio)}" for p in problemas),
                ],
            }
        )
        if restantes := guardrail_informe(informe):
            raise SalidaRechazada("; ".join(restantes))
    return informe


def analizar_y_guardar(id_parte: str, modo: str = "reglas", llm=None, verbose: bool = False) -> InformeResolucion:
    informe = analizar(leer_parte(ruta_parte(id_parte)), modo=modo, llm=llm, verbose=verbose)
    aprobacion.guardar_informe(informe)
    return informe
