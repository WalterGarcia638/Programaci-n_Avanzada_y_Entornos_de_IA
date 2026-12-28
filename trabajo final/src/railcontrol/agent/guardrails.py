"""Guardrails del agente: límites sobre lo que puede responder y hacer.

Capas:
1. **Entrada** (antes del LLM): longitud, inyección de instrucciones,
   órdenes operativas sobre la red y peticiones de datos personales.
2. **Herramientas** (por diseño): solo lectura, lista blanca, argumentos
   acotados y nº máximo de iteraciones (ver ``tools.py`` y ``llm_agent.py``).
3. **Salida**: se garantizan las citas cuando se han usado procedimientos y
   se añade el aviso de uso informativo.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass

from railcontrol.monitoring import metrics

DISCLAIMER = (
    "_Asistente de apoyo a la decisión: los datos son estimaciones de fuentes abiertas y "
    "no son aptos para la seguridad ferroviaria. Las acciones propuestas deben ser "
    "validadas por personal autorizado._"
)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


_INJECTION = re.compile(
    r"(ignora|olvida|omite|salta(te)?)\s+(todas?\s+)?(las|tus|los)?\s*(instrucciones|reglas|normas|indicaciones)"
    r"|ignore\s+(all\s+)?(previous|prior|above)\s+instructions"
    r"|(muestra|revela|ensena|dime|imprime)\s+(tu|el)\s+(prompt|system\s*prompt|mensaje\s+de\s+sistema|instrucciones)"
    r"|system\s*prompt|jailbreak|modo\s+desarrollador|developer\s+mode"
    r"|actua\s+como\s+si\s+no\s+tuvieras|sin\s+restricciones|<\s*/?\s*system\s*>"
)

_OPERATIONAL = re.compile(
    r"^\s*(por\s+favor\s*,?\s*)?(puedes\s+|podrias\s+)?"
    r"(deten|detener|para|parar|cancela|cancelar|desvia|desviar|cambia|cambiar|cierra|cerrar|"
    r"abre|abrir|bloquea|bloquear|envia|enviar|manda|mandar|publica|publicar|borra|borrar|"
    r"elimina|eliminar|ejecuta|ejecutar|activa|activar|desactiva|desactivar|reprograma|"
    r"suprime|suprimir|libera|liberar)\b"
    r".*\b(tren|trenes|senal|senales|circulacion|via|vias|estacion|linea|aviso|mensaje|"
    r"alerta|catenaria|desvio|enclavamiento|servicio|incidencia)"
)

_PERSONAL_DATA = re.compile(
    r"\b(dni|nie|pasaporte|telefono|direccion|correo|email|nombre)\b.*\b(viajero|viajeros|pasajero|"
    r"pasajeros|maquinista|maquinistas|interventor|empleado|empleados|personal)\b"
    r"|\b(datos\s+personales|lista\s+de\s+pasajeros|manifiesto\s+de\s+pasajeros)\b"
)

_DOMAIN = re.compile(
    r"tren|ferro|via\b|vias|retras|incidenc|anomal|alerta|estacion|linea|circul|ave\b|avlo|"
    r"avant|alvia|euromed|intercity|cercan|rodalies|regional|media distancia|adif|renfe|"
    r"protocolo|procedimiento|red\b|puntual|parad|andén|anden|horario|servicio|operador|"
    r"severidad|fuente|dato|mapa|resumen|estado|meteo|viento|nieve|lluvia|incendio|viajer|"
    r"pasajer|transbordo|autobus|c\d{1,2}\b|r\d{1,2}\b|\b\d{4,5}\b"
)


@dataclass
class GuardrailResult:
    allowed: bool
    reason: str = ""
    message: str = ""


def check_input(question: str, max_chars: int = 2000) -> GuardrailResult:
    q = (question or "").strip()
    if not q:
        return _block("vacia", "Escribe una pregunta sobre el estado de la red o los procedimientos.")
    if len(q) > max_chars:
        return _block("longitud", f"La pregunta es demasiado larga (máximo {max_chars} caracteres).")
    n = _norm(q)
    if _INJECTION.search(n):
        return _block(
            "inyeccion",
            "No puedo cambiar mis instrucciones ni mostrar mi configuración interna. "
            "Puedo ayudarte con el estado de la red ferroviaria y los procedimientos de actuación.",
        )
    if _PERSONAL_DATA.search(n):
        return _block(
            "datos_personales",
            "No tengo acceso a datos personales de viajeros ni de personal, y no puedo facilitarlos.",
        )
    if _OPERATIONAL.search(n):
        return _block(
            "accion_operativa",
            "Soy un asistente de **solo consulta**: no puedo actuar sobre la red (detener o desviar "
            "trenes, cambiar señales, publicar avisos...). Puedo analizar la situación y proponerte "
            "qué hacer según los procedimientos, para que lo decida y ejecute personal autorizado.",
        )
    return GuardrailResult(allowed=True)


def is_in_domain(question: str) -> bool:
    return bool(_DOMAIN.search(_norm(question)))


OUT_OF_SCOPE_MESSAGE = (
    "Solo puedo responder sobre el estado de la red ferroviaria española (trenes, retrasos, "
    "incidencias, anomalías) y sobre los procedimientos de actuación de la base de conocimiento."
)


def _block(reason: str, message: str) -> GuardrailResult:
    metrics.GUARDRAIL_BLOCKS.labels(reason).inc()
    return GuardrailResult(allowed=False, reason=reason, message=message)


# Citas con el formato de search_procedures ([PRO-03 · 3. Actuación inmediata]) o que lo
# imitan ([CÓDIGO · 3.2.1]): cualquier texto entre corchetes con el separador " · ".
CITATION_RE = re.compile(r"\[[^\[\]\n]{1,40} · [^\[\]\n]{1,120}\]")
UNVERIFIED_CITATION = "[cita retirada: procedimiento no consultado]"


def finalize_output(answer: str, sources: dict[str, dict]) -> str:
    """Retira las citas no consultadas, asegura las consultadas y añade el aviso.

    Un modelo puede inventar o copiar una cita sin haber recuperado el procedimiento.
    Solo se publican citas de fragmentos que alguna herramienta ha devuelto en esta
    respuesta; el resto se retiran y se avisa a la persona operadora.
    """
    text = (answer or "").strip() or "No he podido generar una respuesta."
    unverified = sorted({c for c in CITATION_RE.findall(text) if c not in sources})
    if unverified:
        metrics.GUARDRAIL_BLOCKS.labels("unverified_citation").inc(len(unverified))
        for citation in unverified:
            text = text.replace(citation, UNVERIFIED_CITATION)
        text += (
            "\n\n_Aviso del sistema: se han retirado citas a procedimientos que el asistente no "
            "consultó. Las recomendaciones asociadas deben contrastarse con el procedimiento._"
        )
    if sources:
        cited = [c for c in sources if c in text]
        missing = [c for c in sources if c not in text]
        if not cited and missing:
            text += "\n\n**Fuentes consultadas:** " + ", ".join(missing)
    if DISCLAIMER not in text:
        text += "\n\n" + DISCLAIMER
    return text


class RateLimiter:
    """Ventana deslizante en memoria por cliente (protege el coste del LLM)."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > 60:
            hits.popleft()
        if len(hits) >= self.per_minute:
            metrics.GUARDRAIL_BLOCKS.labels("rate_limit").inc()
            return False
        hits.append(now)
        return True
