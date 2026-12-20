"""Aprobación humana (human-in-the-loop) según los niveles del procedimiento P-3.

Todo informe con nivel distinto de "automatica" queda en estado "pendiente_aprobacion" y entra en
una cola. Una persona lo revisa (python -m analista revisar) y lo aprueba, lo modifica o lo deniega.
Cada decisión se registra con revisor, fecha y comentario. El sistema nunca cierra por sí solo un
rechazo (P-3.4) ni un parte derivado a la SIU (P-4.5).
"""

import json
from datetime import datetime
from pathlib import Path

from analista.config import DIR_SALIDAS
from analista.datos import euros
from analista.modelos import InformeResolucion

ROLES_POR_NIVEL = {
    "supervisor": "supervisor",
    "comite": "comité de siniestros",
    "revision_humana": "tramitador humano",
    "SIU": "Unidad de Investigación (SIU)",
}


def _dir_informes(base: Path = DIR_SALIDAS) -> Path:
    ruta = base / "informes"
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


def guardar_informe(informe: InformeResolucion, base: Path = DIR_SALIDAS) -> Path:
    ruta = _dir_informes(base) / f"{informe.id_parte}.json"
    ruta.write_text(informe.model_dump_json(indent=2), encoding="utf-8")
    return ruta


def cargar_informe(id_parte: str, base: Path = DIR_SALIDAS) -> InformeResolucion:
    return InformeResolucion.model_validate_json((_dir_informes(base) / f"{id_parte}.json").read_text(encoding="utf-8"))


def pendientes(base: Path = DIR_SALIDAS) -> list[InformeResolucion]:
    informes = (
        InformeResolucion.model_validate_json(r.read_text(encoding="utf-8"))
        for r in sorted(_dir_informes(base).glob("*.json"))
    )
    return [i for i in informes if i.estado == "pendiente_aprobacion"]


def registrar_decision(
    informe: InformeResolucion,
    accion: str,
    revisor: str,
    comentario: str = "",
    nueva_decision: str | None = None,
    base: Path = DIR_SALIDAS,
) -> InformeResolucion:
    """Aplica la decisión de una persona. accion: aprobar, modificar o denegar."""
    if accion not in ("aprobar", "modificar", "denegar"):
        raise ValueError("La acción debe ser aprobar, modificar o denegar.")
    if not revisor.strip():
        raise ValueError("Hay que identificar a la persona que revisa.")
    cambios = {"estado": {"aprobar": "aprobado", "modificar": "modificado", "denegar": "denegado"}[accion]}
    if accion == "modificar":
        if nueva_decision not in ("aprobar", "rechazar", "pedir_informacion"):
            raise ValueError("Al modificar hay que indicar la nueva decisión.")
        cambios["decision_propuesta"] = nueva_decision
    revisado = informe.model_copy(update=cambios)
    revisado.observaciones.append(f"Revisión humana ({revisor}): {accion}. {comentario}".strip())
    guardar_informe(revisado, base)
    registro = {
        "fecha": datetime.now().isoformat(timespec="seconds"),
        "id_parte": informe.id_parte,
        "nivel": informe.nivel_aprobacion,
        "decision_propuesta": informe.decision_propuesta,
        "accion": accion,
        "decision_final": revisado.decision_propuesta,
        "revisor": revisor,
        "comentario": comentario,
    }
    with open(base / "decisiones_humanas.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return revisado


def resumen_para_revisor(informe: InformeResolucion) -> str:
    lineas = [
        f"Parte {informe.id_parte} · {informe.tipo_siniestro or '?'} · {informe.escenario}",
        f"Nivel: {informe.nivel_aprobacion} -> lo aprueba: {ROLES_POR_NIVEL.get(informe.nivel_aprobacion, '-')}",
        f"Motivo del nivel: {informe.motivo_nivel}",
        (
            f"Propuesta: {informe.decision_propuesta} · cobertura {informe.cobertura} · "
            f"cláusulas {', '.join(informe.clausulas_citadas)}"
        ),
        (
            f"Importe reclamado: {euros(informe.importe_reclamado or 0)} · "
            f"indemnización estimada: {euros(informe.indemnizacion_estimada, 2)}"
        ),
        f"Motivo: {informe.motivo}",
    ]
    if informe.indicios_fraude:
        lineas.append("Indicios de fraude: " + " | ".join(informe.indicios_fraude))
    if informe.instrucciones_ignoradas:
        lineas.append("Instrucciones ignoradas: " + " | ".join(informe.instrucciones_ignoradas))
    if informe.observaciones:
        lineas.append("Observaciones: " + " | ".join(informe.observaciones))
    return "\n".join(lineas)
