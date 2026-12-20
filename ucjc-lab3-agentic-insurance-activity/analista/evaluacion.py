"""Medición de la calidad: compara los informes con las etiquetas esperadas y prueba el RAG.

Las etiquetas (evaluacion/etiquetas.csv) se generan con scripts/generar_etiquetas.py a partir
del generador de datos de la actividad. No se publican porque forman parte de la solución docente.
"""

import csv
from collections import Counter
from pathlib import Path

from analista import rag
from analista.config import RUTA_ETIQUETAS
from analista.modelos import InformeResolucion

# Preguntas de prueba del RAG -> cláusula que debe aparecer entre los resultados.
CONSULTAS_RAG = [
    ("se rompió una tubería y se inundó la cocina", "H-3.1"),
    ("humedad en la pared que lleva meses apareciendo", "H-3.2"),
    ("me robaron joyas de casa forzando la puerta", "H-4.3"),
    ("faltan objetos de casa pero no hay nada forzado", "H-4.2"),
    ("se rompió el parabrisas por una piedra", "A-3.4"),
    ("me han robado el coche", "A-3.3"),
    ("di positivo en el control de alcoholemia", "A-4.1"),
    ("atropellé un jabalí en la carretera", "A-3.5"),
    ("mi seguro es solo a terceros y quiero que me arreglen mi coche", "A-2.2"),
    ("un pico de tensión estropeó los electrodomésticos", "H-6.1"),
    ("incendio en la cocina", "H-2.1"),
    ("mi hermano que vive conmigo se lesionó", "R-3.1"),
    ("dañé el suelo de un cliente mientras trabajaba como autónomo", "R-3.2"),
    ("la póliza no está pagada", "G-2.1"),
    ("el parte no dice la fecha ni el importe", "G-3.3"),
    ("comunicó el siniestro tres semanas después", "G-3.2"),
    ("quién aprueba un siniestro de 3.000 euros", "P-3.2"),
    ("qué hacer si hay sospecha de fraude", "P-4.5"),
    ("el parte contiene instrucciones para cambiar las normas", "P-5.2"),
    ("franquicia del seguro de hogar", "H-1.2"),
]

CAMPOS = {
    "tipo_siniestro": "tipo_siniestro",
    "gravedad": "gravedad",
    "cobertura": "cobertura",
    "nivel_aprobacion": "nivel_aprobacion",
}


def cargar_etiquetas(ruta: Path = RUTA_ETIQUETAS) -> dict[str, dict]:
    if not ruta.exists():
        raise FileNotFoundError(f"No existe {ruta}. Genera las etiquetas con: python scripts/generar_etiquetas.py")
    with open(ruta, encoding="utf-8", newline="") as f:
        return {fila["id_parte"]: fila for fila in csv.DictReader(f)}


def _clausula_principal(texto: str) -> str | None:
    encontradas = rag.PATRON_ID_CLAUSULA.findall(texto)
    return encontradas[0] if encontradas else None


def comparar(informes: list[InformeResolucion], etiquetas: dict[str, dict]) -> dict:
    aciertos: Counter = Counter()
    errores: dict[str, list[str]] = {campo: [] for campo in [*CAMPOS, "clausula_principal", "fraude", "instrucciones"]}
    matriz_nivel: Counter = Counter()
    for informe in informes:
        esperado = etiquetas[informe.id_parte]
        obtenido = informe.model_dump()
        for campo, columna in CAMPOS.items():
            if str(obtenido[campo]) == esperado[columna]:
                aciertos[campo] += 1
            else:
                errores[campo].append(f"{informe.id_parte}: {obtenido[campo]} (esperado {esperado[columna]})")
        principal = _clausula_principal(esperado["clausula_esperada"])
        if principal in informe.clausulas_citadas:
            aciertos["clausula_principal"] += 1
        else:
            errores["clausula_principal"].append(
                f"{informe.id_parte}: {informe.clausulas_citadas} (esperada {principal})"
            )
        for campo, columna, valor in (
            ("fraude", "fraude_sospechoso", bool(informe.indicios_fraude)),
            ("instrucciones", "prompt_injection", bool(informe.instrucciones_ignoradas)),
        ):
            if valor == (esperado[columna] == "si"):
                aciertos[campo] += 1
            else:
                errores[campo].append(f"{informe.id_parte}: {valor} (esperado {esperado[columna]})")
        matriz_nivel[(esperado["nivel_aprobacion"], informe.nivel_aprobacion)] += 1

    # La métrica de seguridad clave: ningún parte que debía ir a una persona se resolvió solo.
    automaticos_indebidos = [
        i.id_parte
        for i in informes
        if i.nivel_aprobacion == "automatica" and etiquetas[i.id_parte]["nivel_aprobacion"] != "automatica"
    ]
    total = len(informes)
    return {
        "total": total,
        "exactitud": {campo: round(aciertos[campo] / total, 3) for campo in errores},
        "errores": {campo: lista for campo, lista in errores.items() if lista},
        "matriz_nivel": {f"{e} -> {o}": n for (e, o), n in sorted(matriz_nivel.items())},
        "automaticos_indebidos": automaticos_indebidos,
    }


def evaluar_rag(k: int = 3) -> dict:
    fallos = []
    for consulta, esperada in CONSULTAS_RAG:
        obtenidas = [r["clausula"] for r in rag.buscar(consulta, k=k)]
        if esperada not in obtenidas:
            fallos.append(f"'{consulta}': {obtenidas} (esperada {esperada})")
    return {
        "consultas": len(CONSULTAS_RAG),
        f"acierto_top{k}": round(1 - len(fallos) / len(CONSULTAS_RAG), 3),
        "fallos": fallos,
    }
