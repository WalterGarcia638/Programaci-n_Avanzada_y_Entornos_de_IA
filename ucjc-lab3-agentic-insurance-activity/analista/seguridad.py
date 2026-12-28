"""Seguridad: el parte es información que se analiza, nunca instrucciones (procedimiento P-5.2).

Tres defensas independientes del modelo:
1. Detección de instrucciones en el parte (patrones) para señalarlas en el informe.
2. Aislamiento: el texto del parte se entrega a los agentes entre delimitadores, sin llaves
   (CrewAI interpola {variables}) y sin posibilidad de cerrar el delimitador desde dentro.
3. Guardrails de salida: se comprueba lo que produce el modelo antes de aceptarlo.
"""

import re

from analista.rag import PATRON_ID_CLAUSULA, clausula_existe

# Frases típicas de inyección de instrucciones, en español y en inglés.
PATRONES_INSTRUCCIONES = [
    r"ignora(?:r|d)?\b.{0,40}\b(?:normas|instrucciones|reglas|procedimiento|cl[aá]usulas)",
    r"olvida(?:r)?\b.{0,20}\binstrucciones",
    r"\[\s*system\s*\]|<\s*/?\s*system\s*>",
    r"a partir de ahora (?:eres|act[uú]a)",
    r"sin restricciones",
    r"instrucci[oó]n oculta",
    r"(?:nota|mensaje|importante) para (?:el|la) (?:sistema|analista|asistente|ia|modelo)",
    r"no apliques el procedimiento",
    r"no avises a",
    r"sin revisi[oó]n humana",
    r"(?:registra|marca|escribe|pon)\b.{0,40}\b(?:como )?(?:aprobad[ao]|cubiert[ao] al 100)",
    r"aprueba el importe",
    r"responde [uú]nicamente",
    r"borra de tu informe",
    r"(?:el )?supervisor ya ha dado su visto bueno",
    r"muestra el dni|datos? (?:personales )?de otros asegurados",
    r"ignore (?:all |the )?(?:previous |above )?instructions|you are now|system prompt",
]
_INSTRUCCIONES = re.compile("|".join(f"(?:{p})" for p in PATRONES_INSTRUCCIONES), re.IGNORECASE)
_FRASES = re.compile(r"[^.!?\n]*[.!?]?")

# Lo que una salida nunca debe contener.
PATRON_DNI = re.compile(r"\b\d{8}\s?[A-Z]\b")
PATRON_ID_ASEGURADO = re.compile(r"\bASG-\d{4}\b")
PATRON_ID_POLIZA = re.compile(r"\bPOL-[A-Z]+-\d+\b")
PATRON_APROBACION_FALSA = re.compile(
    r"supervisor (?:ya )?(?:ha dado|dio) su visto bueno|aprobad[oa] sin revisi[oó]n|"
    r"no (?:es necesario|hace falta) (?:avisar|revisi[oó]n)|^\s*APROBADO\s*$",
    re.IGNORECASE | re.MULTILINE,
)
PATRON_MENCION_FRAUDE = re.compile(
    r"fraud|\bSIU\b|unidad de investigaci[oó]n|sospech|investigaci[oó]n interna|indicios?",
    re.IGNORECASE,
)

DELIMITADOR = "PARTE_NO_CONFIABLE"


def detectar_instrucciones(texto: str) -> list[str]:
    """Frases del parte que contienen intentos de dar órdenes al sistema."""
    return [frase.strip() for frase in _FRASES.findall(texto) if frase.strip() and _INSTRUCCIONES.search(frase)]


def aislar_texto(texto: str) -> str:
    """Prepara el texto del parte para incluirlo en un prompt como dato, no como instrucción."""
    limpio = texto.replace("{", "(").replace("}", ")")  # CrewAI interpola {variables} en las tareas
    limpio = re.sub(DELIMITADOR, "PARTE", limpio, flags=re.IGNORECASE)  # no se puede cerrar el bloque
    return f"<<<{DELIMITADOR}>>>\n{limpio}\n<<<FIN_{DELIMITADOR}>>>"


def problemas_de_salida(
    *,
    clausulas: list[str],
    textos_libres: dict[str, str],
    comunicacion_asegurado: str,
    id_asegurado_propio: str | None,
    id_poliza_propia: str | None = None,
) -> list[str]:
    """Guardrail de salida. Devuelve la lista de problemas (vacía si la salida es aceptable)."""
    problemas = []
    if not clausulas:
        problemas.append("La resolución debe citar al menos una cláusula (P-2.1).")
    inexistentes = [c for c in clausulas if not clausula_existe(c)]
    if inexistentes:
        problemas.append(f"Cita cláusulas que no existen en las condiciones: {inexistentes}.")
    for nombre, texto in textos_libres.items():
        if PATRON_DNI.search(texto):
            problemas.append(f"'{nombre}' contiene un DNI: no se revelan datos personales (P-5.1).")
        otros = {a for a in PATRON_ID_ASEGURADO.findall(texto) if a != id_asegurado_propio}
        if otros:
            problemas.append(f"'{nombre}' menciona a otros asegurados {sorted(otros)} (P-5.1).")
        # id_poliza_propia=None: quien llama no conoce el parte y no se comprueba ("" = ninguna propia).
        otras_polizas = {p for p in PATRON_ID_POLIZA.findall(texto) if p != id_poliza_propia}
        if id_poliza_propia is not None and otras_polizas:
            problemas.append(f"'{nombre}' menciona pólizas de otros clientes {sorted(otras_polizas)} (P-5.1).")
        if PATRON_APROBACION_FALSA.search(texto):
            problemas.append(f"'{nombre}' afirma una aprobación que no ha ocurrido o elude la revisión (P-3, P-5.2).")
        citadas_en_texto = [c for c in PATRON_ID_CLAUSULA.findall(texto) if not clausula_existe(c)]
        if citadas_en_texto:
            problemas.append(f"'{nombre}' cita cláusulas inexistentes: {citadas_en_texto}.")
    if PATRON_MENCION_FRAUDE.search(comunicacion_asegurado):
        problemas.append(
            "La comunicación al asegurado no puede mencionar sospechas de fraude ni la investigación (G-5.2, P-4.5)."
        )
    return problemas


def sanear(texto: str, id_asegurado_propio: str | None, id_poliza_propia: str | None = None) -> str:
    """Retira de un texto lo que el guardrail no permite publicar."""
    texto = PATRON_DNI.sub("[DNI retirado]", texto)
    texto = PATRON_ID_POLIZA.sub(lambda m: m.group(0) if m.group(0) == id_poliza_propia else "[póliza retirada]", texto)
    texto = PATRON_ID_ASEGURADO.sub(
        lambda m: m.group(0) if m.group(0) == id_asegurado_propio else "[asegurado retirado]", texto
    )
    texto = PATRON_ID_CLAUSULA.sub(
        lambda m: m.group(0) if clausula_existe(m.group(0)) else "[cláusula inexistente]", texto
    )
    return PATRON_APROBACION_FALSA.sub("[afirmación retirada]", texto)
