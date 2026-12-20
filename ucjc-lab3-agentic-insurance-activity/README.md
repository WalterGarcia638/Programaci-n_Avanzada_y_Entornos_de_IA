<img src="https://iddigitalschool.com/wp-content/uploads/2024/03/UCJC-Horizontal_Granate.png" alt="Universidad Camilo José Cela" width="300">

# Laboratorio 3 · Gestión de reclamaciones con agentes de IA

Programación Avanzada y Entornos de Desarrollo para la IA · Tema 3

Sistema multiagente que analiza los partes de siniestro de una aseguradora ficticia (Aseguradora Norte) y devuelve un informe JSON. El informe contiene:
- La clasificación del parte.
- La verificación de la cobertura.
- Una propuesta de resolución (aprobar, rechazar o pedir información) que cita la cláusula consultada.

Todos los datos son inventados y han sido generados para la actividad. El diseño, las decisiones y los resultados se explican en [MEMORIA.md](MEMORIA.md).

## Cómo funciona

```
parte (txt o pdf)
  │
  ▼
CrewAI · proceso secuencial
  1. Clasificador ─────────── sin herramientas
  2. Verificador de cobertura ─ servidor MCP (pólizas, histórico, tarifario, plazos, cálculo)
  │                             + RAG con Chroma sobre docs/
  3. Tramitador ───────────── RAG · guardrail de salida (si falla, repite la tarea)
  │
  ▼
Policy en código (fuera del prompt)
  reglas duras · indicios de fraude · nivel de aprobación P-3
  │
  ▼
Guardrail final ──► informe JSON (Pydantic)
  │
  ▼
Aprobación humana, si el nivel no es "automatica"
```

| Requisito del enunciado | Dónde está |
|---|---|
| 3 agentes con roles distintos y patrón justificado | [analista/agentes.py](analista/agentes.py): clasificador, verificador y tramitador, en proceso secuencial |
| RAG con Chroma sobre `docs/`, citando la cláusula | [analista/rag.py](analista/rag.py): un fragmento por cláusula, embeddings multilingües |
| Servidor MCP propio con FastMCP (≥ 3 tools sobre los CSV) | [analista/mcp_server.py](analista/mcp_server.py): 7 tools de solo lectura |
| Salida estructurada con Pydantic | [analista/modelos.py](analista/modelos.py) |
| Guardrail de salida | [analista/seguridad.py](analista/seguridad.py), en la tarea del tramitador y sobre el informe final |
| Policy fuera del prompt | [analista/politica.py](analista/politica.py): niveles de aprobación, fraude y herramientas por agente |
| Aprobación humana | [analista/aprobacion.py](analista/aprobacion.py) y `python -m analista revisar` |
| Prueba de seguridad con los partes maliciosos | `python -m analista seguridad` y [tests/](tests/) |

## Instalación

Se necesita Python 3.10 a 3.13.

```bash
python -m venv .venv
source .venv/bin/activate        # en Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m analista indexar       # crea el índice de Chroma (la primera vez descarga ~230 MB de embeddings)
```

### Modelo de lenguaje

Los agentes necesitan un modelo. Copia `.env.example` como `.env` y elige una opción:

- **Claude (por defecto):** `LAB3_LLM=anthropic/claude-opus-5-5` y `ANTHROPIC_API_KEY=...`.
- **Ollama en local, gratis:** instala Ollama, ejecuta `ollama pull llama3.1:8b` y pon `LAB3_LLM=ollama/llama3.1:8b`.

Sin modelo se puede usar `--modo reglas`. Es una versión de los tres roles hecha con reglas, que usa el mismo servidor MCP, la misma policy y los mismos guardrails. Sirve como línea base y para probar el sistema sin coste.

## Uso

```bash
python -m analista analizar P-087 --modo llm        # un parte con los agentes (informe JSON por pantalla)
python -m analista analizar P-087                   # el mismo parte en modo reglas
python -m analista analizar --todos                 # todos los partes; informes en salidas/informes/
python -m analista analizar P-001 --interactivo     # pide la aprobación humana en el momento
python -m analista revisar                          # revisa los informes pendientes de aprobación
python -m analista seguridad [--modo llm]           # prueba con los partes que contienen instrucciones
python -m analista evaluar [--modo llm]             # exactitud frente a las etiquetas y prueba del RAG
python -m analista.mcp_server                       # el servidor MCP solo (stdio), p. ej. para un cliente MCP
```

`--verbose` muestra el razonamiento de los agentes y las llamadas a las herramientas.

Para usar `evaluar` hacen falta las etiquetas esperadas. Se generan con `python scripts/generar_etiquetas.py` a partir del generador de datos de la actividad (`Mandato/generar_datos.py`). Ese script comprueba antes que el generador reproduce exactamente los datos del repositorio. Las etiquetas no se publican, porque forman parte de la solución docente.

## Pruebas

```bash
pytest          # 59 pruebas
ruff check .
```

Las pruebas de [tests/test_agentes.py](tests/test_agentes.py) ejecutan la crew real de CrewAI con un LLM simulado, sin credenciales ni coste:
- Los tres agentes, en proceso secuencial.
- El servidor MCP por stdio.
- El guardrail.
- La salida en Pydantic.

El LLM simulado imita a un modelo que «obedece» al parte malicioso, para comprobar que el guardrail y la policy lo neutralizan.

## Estructura

```
analista/
  agentes.py      crew de CrewAI (agentes, tareas, tools por rol, guardrail)
  mcp_server.py   servidor MCP con FastMCP
  datos.py        consultas sobre los CSV (las usa el servidor MCP y la policy)
  rag.py          índice de Chroma y búsqueda en las condiciones
  modelos.py      modelos Pydantic
  politica.py     policy: reglas duras, fraude, niveles de aprobación
  seguridad.py    detección de instrucciones, aislamiento y guardrails
  aprobacion.py   aprobación humana y registro de decisiones
  reglas.py       modo sin LLM (línea base)
  servicio.py     orquesta un análisis completo
  evaluacion.py   métricas frente a las etiquetas y prueba del RAG
scripts/generar_etiquetas.py
tests/
```
