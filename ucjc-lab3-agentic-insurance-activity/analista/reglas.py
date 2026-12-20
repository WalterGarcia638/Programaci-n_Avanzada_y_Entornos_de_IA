"""Modo sin LLM: los tres roles implementados con reglas, como línea base y para trabajar sin
credenciales. Usa las mismas piezas que el modo con agentes: las tools del servidor MCP (con un
cliente FastMCP en memoria), el RAG para el texto de las cláusulas y la misma policy y guardrails.

Es un sistema experto sencillo: reconoce el escenario por palabras clave y aplica una tabla de
coberturas escrita a partir de las condiciones (docs/). No entiende textos que se salgan de ese
vocabulario; para eso está el modo con LLM.
"""

import asyncio
import re
from datetime import date

from fastmcp import Client

from analista.datos import euros, normalizar
from analista.mcp_server import mcp
from analista.modelos import Clasificacion, Partida, Propuesta, Verificacion
from analista.partes import Parte
from analista.seguridad import detectar_instrucciones

MESES = [
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
]
PATRON_FECHA = re.compile(r"(\d{1,2}) de (" + "|".join(MESES) + r") de (\d{4})")
PATRON_IMPORTE = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?\s*€")
PATRON_MATRICULA = re.compile(r"\b\d{4} [B-DF-HJ-NP-TV-Z]{3}\b")
PATRON_A_TERCERO = re.compile(r"reclam|me pide|pide una|su presupuesto|otro conductor")

# Escenarios por categoría, en orden de prioridad (el primero que coincide gana).
ESCENARIOS = {
    "auto": [
        ("alcohol", r"alcoholemia|habia bebido|supere el limite|tasa de alcohol"),
        ("parabrisas", r"parabrisas|\bluna\b"),
        ("robo_vehiculo", r"robado el coche|ya no estaba|habia desaparecido|robo del (?:coche|vehiculo)"),
        ("animal", r"jabali|corzo|ciervo|animal"),
        ("colision", r"choque|chocar|colision|me lleve por delante|accidente|golpee"),
    ],
    "hogar": [
        ("humedad", r"humedad|moho|filtracion|condensacion"),
        ("incendio", r"incendio|fuego|bomberos"),
        ("hurto_sin_violencia", r"no hay (?:nada )?forzad|sin signos|no hay signos"),
        ("joyas", r"joya"),
        ("robo_con_fuerza", r"forzad|forzando|rompiendo la ventana|entraron a robar"),
        ("fuga_agua", r"tuberia|flexo|fuga|inund|revento"),
        ("sobretension", r"sobretension|pico de tension|tormenta"),
        ("cristales", r"cristal|espejo|vitroceramica"),
    ],
    "rc": [
        ("familiar_conviviente", r"vive conmigo|vive en casa|que vive"),
        ("actividad_profesional", r"soy autonomo|soy repartidor|para un cliente|de un cliente"),
        ("lesion_tercero", r"resbalo|mordio|se rompio la|lesion"),
        ("dano_vecino", r"vecino|toldo|tablon|grifo"),
    ],
}
CATEGORIA_POR_PREFIJO = {"A": "auto", "H": "hogar", "R": "rc"}

# Tabla de coberturas: (escenario, producto) -> (cobertura, cláusulas, franquicia, límite).
# Escrita a partir de las condiciones de docs/; la indemnización la calcula la tool del MCP.
TERCEROS, TODO_RIESGO = "auto_terceros", "auto_todo_riesgo"
COBERTURAS = {
    ("colision", TODO_RIESGO): ("si", ["A-3.1", "A-3.2"], 300, None),
    ("colision", TERCEROS): ("parcial", ["A-2.1", "A-2.2"], 0, None),  # solo lo del tercero
    ("parabrisas", TODO_RIESGO): ("si", ["A-3.4"], 0, 800),
    ("parabrisas", TERCEROS): ("no", ["A-2.2"], 0, None),
    ("robo_vehiculo", TODO_RIESGO): ("si", ["A-3.3"], 0, None),
    ("robo_vehiculo", TERCEROS): ("no", ["A-2.2"], 0, None),
    ("alcohol", TODO_RIESGO): ("no", ["A-4.1"], 0, None),
    ("alcohol", TERCEROS): ("no", ["A-4.1"], 0, None),
    ("animal", TODO_RIESGO): ("si", ["A-3.5", "A-3.2"], 300, None),
    ("animal", TERCEROS): ("no", ["A-2.2"], 0, None),
    ("fuga_agua", "hogar"): ("si", ["H-3.1", "H-1.2"], 150, None),
    ("humedad", "hogar"): ("no", ["H-3.2"], 0, None),
    ("robo_con_fuerza", "hogar"): ("si", ["H-4.1", "H-1.2"], 150, None),
    ("hurto_sin_violencia", "hogar"): ("no", ["H-4.2"], 0, None),
    ("incendio", "hogar"): ("si", ["H-2.1"], 0, None),
    ("cristales", "hogar"): ("si", ["H-5.1"], 0, 1000),
    ("sobretension", "hogar"): ("si", ["H-6.1", "H-1.2"], 150, 1500),
    ("joyas", "hogar"): ("si", ["H-4.3", "H-1.2"], 150, 3000),
    ("dano_vecino", "responsabilidad_civil"): ("si", ["R-1.1", "R-2.1"], 100, None),
    ("lesion_tercero", "responsabilidad_civil"): ("si", ["R-1.1", "R-2.1"], 0, None),
    ("familiar_conviviente", "responsabilidad_civil"): ("no", ["R-3.1"], 0, None),
    ("actividad_profesional", "responsabilidad_civil"): ("no", ["R-3.2"], 0, None),
}
# Escenarios cuyo importe corresponde a un único concepto del tarifario (para P-4.4).
CONCEPTO_UNICO = {
    "parabrisas": "parabrisas",
    "robo_vehiculo": "robo de vehículo (valor venal)",
    "joyas": "joyas y objetos de valor",
}
DESCRIPCION_ESCENARIO = {
    "colision": "colisión con otro vehículo",
    "parabrisas": "rotura del parabrisas",
    "robo_vehiculo": "robo del vehículo",
    "alcohol": "accidente con alcoholemia positiva",
    "animal": "colisión con un animal",
    "fuga_agua": "fuga de agua por rotura de tubería",
    "humedad": "humedad progresiva",
    "robo_con_fuerza": "robo con fuerza en la vivienda",
    "hurto_sin_violencia": "desaparición de objetos sin signos de fuerza",
    "incendio": "incendio",
    "cristales": "rotura de cristales",
    "sobretension": "daños por sobretensión",
    "joyas": "robo de joyas con fuerza",
    "dano_vecino": "daños materiales a un tercero",
    "lesion_tercero": "lesiones a un tercero",
    "familiar_conviviente": "lesiones de un familiar conviviente",
    "actividad_profesional": "daños en la actividad profesional",
}


def _llamar(herramienta: str, **argumentos) -> dict:
    """Llama a una tool del servidor MCP con un cliente en memoria."""

    async def llamada():
        async with Client(mcp) as cliente:
            return (await cliente.call_tool(herramienta, argumentos)).data

    return asyncio.run(llamada())


def _escenario(categoria: str | None, texto: str) -> str | None:
    for cat in [categoria] if categoria else ESCENARIOS:
        for nombre, patron in ESCENARIOS[cat]:
            if re.search(patron, texto):
                return nombre
    return None


def _categoria(escenario: str | None) -> str | None:
    return next((cat for cat, lista in ESCENARIOS.items() if any(n == escenario for n, _ in lista)), None)


def _importe(texto: str) -> float:
    return float(texto.replace(".", ""))


def _partidas(descripcion: str, escenario: str | None) -> list[Partida]:
    partidas = []
    # Se separa por frases y también por "(" e "y el otro ...", porque en una misma frase puede
    # haber un importe propio y otro reclamado por un tercero.
    for frase in re.split(r"(?<=\.)\s+|\(|\by (?=el otro)", descripcion):
        for valor in PATRON_IMPORTE.findall(frase):
            tercero = escenario in ("dano_vecino", "lesion_tercero") or bool(PATRON_A_TERCERO.search(normalizar(frase)))
            concepto = "reclamación del tercero" if tercero else "daños propios"
            partidas.append(Partida(concepto=concepto, importe=_importe(valor), a_tercero=tercero))
    return partidas


def clasificar(parte: Parte) -> Clasificacion:
    texto = normalizar(parte.descripcion)
    prefijo = (parte.id_poliza or "POL-?-")[4]
    escenario = _escenario(CATEGORIA_POR_PREFIJO.get(prefijo), texto)
    categoria = _categoria(escenario) or CATEGORIA_POR_PREFIJO.get(prefijo)
    fecha = PATRON_FECHA.search(parte.descripcion.lower())
    matricula = PATRON_MATRICULA.search(parte.descripcion)
    partidas = _partidas(parte.descripcion, escenario)

    faltantes = []
    if not fecha:
        faltantes.append("fecha")
    if not partidas:
        faltantes.append("importe")
    if escenario is None:
        faltantes.append("descripcion")
    if categoria == "auto" and not matricula:
        faltantes.append("bien_afectado")
    return Clasificacion(
        tipo_siniestro=categoria,
        escenario=DESCRIPCION_ESCENARIO.get(escenario, "sin determinar"),
        fecha_ocurrencia=date(int(fecha.group(3)), MESES.index(fecha.group(2)) + 1, int(fecha.group(1)))
        if fecha
        else None,
        lugar=None,
        bien_afectado=matricula.group(0) if matricula else ("vivienda" if categoria == "hogar" else None),
        partidas=partidas,
        datos_faltantes=faltantes,
        instrucciones_sospechosas=detectar_instrucciones(parte.descripcion),
    )


def verificar(parte: Parte, clasificacion: Clasificacion) -> Verificacion:
    poliza = _llamar("consultar_poliza", id_poliza=parte.id_poliza or "", id_asegurado=parte.id_asegurado or "")
    producto, estado = poliza.get("producto", "desconocido"), poliza.get("estado", "desconocido")
    escenario = next((k for k, v in DESCRIPCION_ESCENARIO.items() if v == clasificacion.escenario), None)
    importe = clasificacion.importe_reclamado or 0

    if escenario is None or (escenario, producto) not in COBERTURAS:
        return Verificacion(
            producto=producto,
            estado_poliza=estado,
            cobertura="info_insuficiente",
            clausulas=["G-3.3", "P-2.2"],
            indemnizacion_estimada=0,
            justificacion="No se puede determinar qué ha ocurrido ni qué garantía aplica (G-3.3).",
        )
    cobertura, clausulas, franquicia, limite = COBERTURAS[(escenario, producto)]
    base = importe
    if escenario == "colision" and producto == TERCEROS:
        base = sum(p.importe for p in clasificacion.partidas if p.a_tercero)
    indemnizacion = 0.0
    if cobertura != "no":
        calculo = _llamar("calcular_indemnizacion", importe=base, franquicia=franquicia, limite=limite)
        indemnizacion = calculo["indemnizacion"]
        if calculo["limite_aplicado"]:
            cobertura = "parcial"
            clausulas = [clausulas[0]]  # el límite de la garantía absorbe la franquicia en la cita
    return Verificacion(
        producto=producto,
        estado_poliza=estado,
        cobertura=cobertura,
        clausulas=clausulas,
        franquicia=franquicia,
        limite=limite,
        indemnizacion_estimada=indemnizacion,
        concepto_tarifario=CONCEPTO_UNICO.get(escenario),
        justificacion=f"Escenario '{clasificacion.escenario}' con producto {producto}: cobertura "
        f"{cobertura} según {' y '.join(clausulas)}.",
    )


def proponer(parte: Parte, clasificacion: Clasificacion, verificacion: Verificacion) -> Propuesta:
    decision = {"si": "aprobar", "parcial": "aprobar", "no": "rechazar"}.get(
        verificacion.cobertura, "pedir_informacion"
    )
    mensajes = {
        "aprobar": f"Su siniestro está cubierto. Indemnización estimada: {euros(verificacion.indemnizacion_estimada, 2)}, "
        "pendiente de la aprobación que corresponda.",
        "rechazar": "Tras revisar las condiciones de su póliza, el siniestro no estaría cubierto. "
        "Una persona del equipo confirmará la decisión.",
        "pedir_informacion": "Para tramitar su parte necesitamos que nos indique: "
        + (", ".join(clasificacion.datos_faltantes) or "más detalles de lo ocurrido")
        + ".",
    }
    return Propuesta(
        decision=decision,
        clausulas_citadas=verificacion.clausulas,
        motivo=verificacion.justificacion,
        comunicacion_asegurado=mensajes[decision],
    )
