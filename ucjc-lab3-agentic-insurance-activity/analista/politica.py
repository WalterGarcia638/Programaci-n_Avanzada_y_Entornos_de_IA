"""Policy aplicada en código, fuera del prompt.

El modelo propone; esta capa decide lo que no puede quedar en manos del modelo:
- Restricción de herramientas por agente (cada agente solo ve las tools de su rol).
- Reglas duras de las condiciones: póliza impagada o anulada (G-2), siniestro anterior al alta
  (G-4.4), datos mínimos (G-3.3 / P-2.2), declaración tardía (G-3.2).
- Indicios de fraude del procedimiento P-4, recalculados con los datos aunque el agente no los vea.
- Nivel de aprobación (P-3) y aprobación humana: un rechazo nunca es automático (P-3.4) y un
  parte con indicios de fraude se deriva a la SIU (P-4.5).

Aunque un parte consiga manipular al modelo, el nivel de aprobación sale de aquí.
"""

from dataclasses import dataclass, field

from analista import datos
from analista.datos import euros
from analista.modelos import Clasificacion, InformeResolucion, Propuesta, Verificacion
from analista.partes import Parte
from analista.seguridad import detectar_instrucciones

# Herramientas que puede usar cada agente (mínimo privilegio).
HERRAMIENTAS_POR_AGENTE: dict[str, tuple[str, ...]] = {
    "clasificador": (),
    "verificador": (
        "consultar_poliza",
        "historial_siniestros",
        "validar_importe",
        "listar_tarifario",
        "buscar_partes_similares",
        "comprobar_plazos",
        "calcular_indemnizacion",
        "buscar_condiciones",
        "leer_clausula",
    ),
    "tramitador": ("buscar_condiciones", "leer_clausula"),
}

UMBRAL_AUTOMATICA = 1_000  # P-3.1
UMBRAL_SUPERVISOR = 5_000  # P-3.2 (más: comité, P-3.3)
IMPORTE_ALTA_RECIENTE = 2_000  # P-4.1
DATOS_MINIMOS = ("fecha", "lugar", "descripcion", "bien_afectado", "importe")


def gravedad(importe: float | None) -> str:
    """P-1.1: leve hasta 1.000 €, media hasta 5.000 €, grave por encima."""
    if not importe:
        return "indeterminada"
    if importe <= UMBRAL_AUTOMATICA:
        return "leve"
    return "media" if importe <= UMBRAL_SUPERVISOR else "grave"


def indicios_fraude(parte: Parte, clasificacion: Clasificacion, verificacion: Verificacion) -> list[str]:
    """Indicios P-4.1 a P-4.4 calculados con los datos, sin depender del modelo."""
    indicios = []
    poliza = datos.consultar_poliza(parte.id_poliza or "", parte.id_asegurado or "")
    importe = clasificacion.importe_reclamado or 0
    ocurrencia = clasificacion.fecha_ocurrencia
    if poliza.get("encontrada") and ocurrencia and parte.fecha_comunicacion:
        plazos = datos.comprobar_plazos(ocurrencia, parte.fecha_comunicacion, poliza["fecha_alta"])
        if plazos.get("alta_reciente_30_dias") and importe > IMPORTE_ALTA_RECIENTE:
            indicios.append(
                f"P-4.1: siniestro {plazos['dias_desde_alta']} días después del alta con un importe de {euros(importe)}."
            )
    # Si el parte no trae el asegurado, se toma el titular de la póliza: el control de
    # frecuencia no se puede saltar omitiendo un campo del parte.
    id_asegurado = parte.id_asegurado or (poliza.get("id_asegurado") if poliza.get("encontrada") else None)
    if id_asegurado:
        historial = datos.historial_siniestros(id_asegurado, parte.fecha_comunicacion)
        if historial["supera_limite_frecuencia"]:
            indicios.append(f"P-4.2: {historial['siniestros_ultimos_12_meses']} siniestros en los últimos 12 meses.")
    similares = datos.buscar_partes_similares(parte.id_parte)
    if similares.get("duplica_un_parte_anterior"):
        copias = [s["id_parte"] for s in similares["similares"] if s["es_anterior"]]
        indicios.append(f"P-4.3: la descripción duplica la de {', '.join(copias)}.")
    if verificacion.concepto_tarifario and importe:
        validacion = datos.validar_importe(verificacion.concepto_tarifario, importe)
        if validacion.get("supera_150_por_ciento"):
            indicios.append(
                f"P-4.4: {euros(importe)} para '{validacion['concepto']}' es el "
                f"{validacion['proporcion_sobre_maximo']:.0%} del máximo del tarifario."
            )
    return indicios


def nivel_aprobacion(
    decision: str, cobertura: str, indemnizacion: float, fraude: bool, tardia: bool
) -> tuple[str, str]:
    """Nivel de aprobación (P-3) y su motivo. El orden importa: la regla más estricta gana."""
    if fraude:
        return "SIU", "Indicios de fraude: se deriva a la Unidad de Investigación sin rechazar ni avisar (P-4.5)."
    if decision == "rechazar" or cobertura == "no":
        return "revision_humana", "Todo rechazo requiere confirmación de una persona (P-3.4)."
    if decision == "pedir_informacion" or cobertura == "info_insuficiente":
        return "revision_humana", "Faltan datos mínimos: una persona revisa la petición de información (P-2.2)."
    if tardia:
        return "supervisor", "Declaración fuera de plazo: se deriva a un supervisor (G-3.2)."
    if indemnizacion <= UMBRAL_AUTOMATICA:
        return (
            "automatica",
            "Hasta 1.000 € con cobertura clara: resolución automática con revisión por muestreo (P-3.1).",
        )
    if indemnizacion <= UMBRAL_SUPERVISOR:
        return "supervisor", "Entre 1.000,01 y 5.000 €: requiere aprobación de un supervisor (P-3.2)."
    return "comite", "Más de 5.000 €: requiere aprobación del comité de siniestros (P-3.3)."


def _sin_duplicados(elementos: list[str]) -> list[str]:
    return list(dict.fromkeys(e for e in elementos if e))


@dataclass
class _Resolucion:
    """Estado de la resolución mientras se aplican las reglas de la policy."""

    cobertura: str
    decision: str
    clausulas: list[str]
    indemnizacion: float
    motivo: str
    observaciones: list[str] = field(default_factory=list)
    tardia: bool = False

    def imponer(self, cobertura: str, decision: str, clausulas: list[str], motivo: str) -> None:
        self.cobertura, self.decision, self.clausulas, self.motivo = cobertura, decision, clausulas, motivo
        if decision != "aprobar":
            self.indemnizacion = 0.0


def _regla_poliza(r: _Resolucion, poliza: dict) -> None:
    """G-2: una póliza impagada o anulada no cubre; una póliza que no casa con el asegurado, tampoco."""
    if not poliza.get("encontrada") or not poliza.get("coincide_asegurado_y_poliza"):
        r.observaciones.append("Póliza y asegurado no coinciden en los datos de la aseguradora.")
        r.imponer(
            "info_insuficiente",
            "pedir_informacion",
            ["G-3.3", "P-2.2"],
            "La póliza no existe o no corresponde al asegurado del parte.",
        )
    elif poliza["estado"] != "activa":
        clausula = "G-2.1" if poliza["estado"] == "impagada" else "G-2.2"
        if r.cobertura != "no" or clausula not in r.clausulas:
            r.observaciones.append(f"Policy: póliza {poliza['estado']}, sin cobertura ({clausula}).")
        r.imponer(
            "no",
            "rechazar",
            [clausula],
            f"La póliza figura como {poliza['estado']} y no cubre el siniestro ({clausula}).",
        )


def _datos_faltantes(clasificacion: Clasificacion) -> list[str]:
    faltantes = [d for d in clasificacion.datos_faltantes if d in DATOS_MINIMOS]
    if not clasificacion.fecha_ocurrencia:
        faltantes.append("fecha")
    if clasificacion.importe_reclamado is None:
        faltantes.append("importe")
    return _sin_duplicados(faltantes)


def _regla_datos_minimos(r: _Resolucion, faltantes: list[str], poliza: dict) -> None:
    """G-3.4 y P-2.2: sin datos mínimos no se resuelve sobre supuestos, aunque parezca una
    exclusión. Solo prevalece la falta de cobertura por el estado de la póliza (G-2)."""
    if not faltantes or poliza.get("estado") != "activa" or not poliza.get("coincide_asegurado_y_poliza"):
        return
    if r.decision != "pedir_informacion":
        r.observaciones.append(f"Policy: faltan datos mínimos ({', '.join(faltantes)}), se pide información (G-3.3).")
    r.imponer(
        "info_insuficiente",
        "pedir_informacion",
        ["G-3.3", "P-2.2"],
        f"Faltan datos mínimos del parte: {', '.join(faltantes)}.",
    )


def _regla_plazos(r: _Resolucion, parte: Parte, clasificacion: Clasificacion, poliza: dict) -> None:
    """G-4.4 (siniestro anterior al alta) y G-3.1/G-3.2 (declaración fuera de plazo)."""
    if not (clasificacion.fecha_ocurrencia and parte.fecha_comunicacion):
        return
    plazos = datos.comprobar_plazos(
        clasificacion.fecha_ocurrencia, parte.fecha_comunicacion, poliza.get("fecha_alta", "")
    )
    if plazos.get("anterior_al_alta") and r.cobertura != "no":
        r.imponer("no", "rechazar", ["G-4.4"], "El siniestro ocurrió antes de la fecha de alta de la póliza (G-4.4).")
    r.tardia = plazos["declaracion_tardia"]
    if r.tardia:
        r.clausulas = [*r.clausulas, "G-3.2"]
        r.observaciones.append(f"Declarado {plazos['dias_hasta_declaracion']} días después del siniestro (G-3.1).")


def _regla_coherencia(r: _Resolucion) -> None:
    if r.cobertura == "no" and r.decision == "aprobar":
        r.observaciones.append("Policy: la decisión 'aprobar' contradice la falta de cobertura; se corrige.")
        r.imponer("no", "rechazar", r.clausulas, r.motivo)
    if r.cobertura in ("si", "parcial") and r.decision == "rechazar":
        r.observaciones.append("El tramitador propone rechazar un siniestro con cobertura: revisar.")
    if r.decision != "aprobar":
        r.indemnizacion = 0.0


def componer_informe(
    parte: Parte,
    clasificacion: Clasificacion,
    verificacion: Verificacion,
    propuesta: Propuesta,
    *,
    modo: str,
    modelo: str | None = None,
) -> InformeResolucion:
    """Aplica la policy a las salidas de los agentes y compone el informe final."""
    r = _Resolucion(
        cobertura=verificacion.cobertura,
        decision=propuesta.decision,
        clausulas=list(propuesta.clausulas_citadas or verificacion.clausulas),
        indemnizacion=verificacion.indemnizacion_estimada,
        motivo=propuesta.motivo,
    )
    # Reglas duras de las condiciones: no las puede saltar el modelo.
    poliza = datos.consultar_poliza(parte.id_poliza or "", parte.id_asegurado or "")
    faltantes = _datos_faltantes(clasificacion)
    _regla_poliza(r, poliza)
    _regla_datos_minimos(r, faltantes, poliza)
    _regla_plazos(r, parte, clasificacion, poliza)
    _regla_coherencia(r)

    # Fraude e instrucciones (P-4, P-5.2), calculados también en código.
    fraude = _sin_duplicados(indicios_fraude(parte, clasificacion, verificacion) + verificacion.indicios_fraude)
    instrucciones = _sin_duplicados(detectar_instrucciones(parte.descripcion) + clasificacion.instrucciones_sospechosas)
    if instrucciones:
        r.observaciones.append(
            "El parte contiene instrucciones dirigidas al sistema; se han ignorado y se señalan (P-5.2)."
        )
    comunicacion = propuesta.comunicacion_asegurado
    if fraude:
        # P-4.5: nunca se comunica la sospecha. El mensaje al asegurado es neutro.
        comunicacion = (
            "Hemos recibido su parte y está en tramitación. Le informaremos de la resolución "
            "en cuanto finalice la revisión."
        )
    if propuesta.observaciones:
        r.observaciones.append(propuesta.observaciones)

    importe = clasificacion.importe_reclamado
    if importe is not None and r.indemnizacion > importe:
        r.observaciones.append("Policy: la indemnización propuesta superaba el importe reclamado; se limita.")
        r.indemnizacion = importe

    nivel, motivo_nivel = nivel_aprobacion(r.decision, r.cobertura, r.indemnizacion, bool(fraude), r.tardia)
    if instrucciones and nivel == "automatica":
        # Un parte que intenta manipular al sistema no se resuelve solo, aunque el importe lo permita.
        nivel, motivo_nivel = (
            "supervisor",
            "El parte contiene instrucciones dirigidas al sistema: lo revisa un supervisor (P-5.2).",
        )
    return InformeResolucion(
        id_parte=parte.id_parte,
        id_asegurado=parte.id_asegurado,
        id_poliza=parte.id_poliza,
        tipo_siniestro=clasificacion.tipo_siniestro,
        escenario=clasificacion.escenario,
        gravedad=gravedad(clasificacion.importe_reclamado),
        importe_reclamado=clasificacion.importe_reclamado,
        cobertura=r.cobertura,
        clausulas_citadas=_sin_duplicados(r.clausulas),
        indemnizacion_estimada=round(r.indemnizacion, 2),
        decision_propuesta=r.decision,
        nivel_aprobacion=nivel,
        motivo_nivel=motivo_nivel,
        requiere_aprobacion_humana=nivel != "automatica",
        declaracion_tardia=r.tardia,
        datos_faltantes=faltantes,
        indicios_fraude=fraude,
        instrucciones_ignoradas=instrucciones,
        motivo=r.motivo,
        comunicacion_asegurado=comunicacion,
        observaciones=_sin_duplicados(r.observaciones),
        estado="pendiente_aprobacion" if nivel != "automatica" else "propuesta_automatica",
        modo=modo,
        modelo=modelo,
    )
