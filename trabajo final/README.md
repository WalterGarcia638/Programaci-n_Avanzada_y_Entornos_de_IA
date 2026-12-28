# 🚆 RailControl · Centro de control ferroviario asistido por IA agéntica

Aplicación que monitoriza en tiempo real el estado de la red ferroviaria española,
**detecta anomalías** en retrasos e incidencias, las **explica**, consulta los
**procedimientos aplicables** (RAG con citas) y **propone acciones** a la persona
operadora. Incluye consulta en lenguaje natural y un panel de monitorización del
propio sistema.

> ⚠️ Herramienta académica. Los datos son estimaciones de fuentes abiertas y **no son
> aptos para la seguridad ferroviaria**. Los procedimientos de `knowledge_base/` son
> **ficticios** y no son normativa oficial de Adif ni de Renfe.

---

## Arquitectura

```
                ┌──────────────────────────── API FastAPI (src/railcontrol) ────────────────────────────┐
 Trenalia ──┐   │                                                                                       │
            ├──►│ data/clients ─► data/normalize ─► NetworkSnapshot ─► analysis/anomalies ─► data/store  │
 Radar   ───┘   │   (HTTP, reintentos)  (limpieza)        │                 (reglas + z-score)  (SQLite) │
 Muestra local ►│                                       ▼                                               │
                │                         agent/tools (solo lectura) ◄── rag/index (BM25 + citas)        │
                │                                 ▲                                                     │
                │   agent/guardrails ─► agent/ollama_agent (modelo local) · agent/llm_agent (Claude)    │
                │                      └► agent/offline_agent (reglas, sin LLM)                         │
                │   monitoring/metrics ─► /metrics (Prometheus)  ·  /api/monitoring (JSON)              │
                └───────────────▲───────────────────────────────────────────────▲───────────────────────┘
                                │ REST                                          │ scrape
                     UI Streamlit (ui/app.py)                      Prometheus ─► Grafana
```

| Componente | Dónde | Qué hace |
|---|---|---|
| **Datos** | `src/railcontrol/data/` | Ingesta periódica (60 s) de Trenalia y RadarDeTrenes, normalización a modelos Pydantic, limpieza (coordenadas, retrasos imposibles, duplicados, incidencias caducadas), histórico en SQLite y respaldo con muestra local. |
| **Anomalías** | `src/railcontrol/analysis/` | Retraso elevado, retraso atípico (z-score robusto), retraso creciente entre snapshots, focos de retraso (agrupación espacial), incidencias multiservicio (agrupando avisos repetidos por línea), retraso junto a incidencia, tren detenido y calidad del dato. Cada anomalía guarda su evidencia. |
| **Agente** | `src/railcontrol/agent/` | Modelo de lenguaje con 6 herramientas de solo lectura y bucle propio (métricas, límites, citas). Por defecto, un modelo local con **Ollama** (`qwen3:8b`); opcionalmente, **Claude** por API. Si el modelo no está disponible, un agente de reglas responde con las mismas herramientas. |
| **Guardrails** | `agent/guardrails.py` | Inyección de instrucciones, órdenes operativas ("detén el tren…"), datos personales, longitud, límite de peticiones, máx. de iteraciones, herramientas en lista blanca y argumentos acotados, citas obligatorias y aviso legal en la salida. |
| **RAG** | `src/railcontrol/rag/` + `knowledge_base/` | Troceado por secciones Markdown y recuperación BM25 con normalización para español. Cada fragmento se cita como `[PRO-03 · 3. Actuación inmediata]`. |
| **UI** | `ui/app.py` | Mapa (trenes por retraso, anomalías, incidencias), KPIs, alertas, tablas, chat, informe de turno, monitorización y buscador de procedimientos. |
| **Monitorización** | `monitoring/` | Métricas Prometheus del sistema (peticiones, latencias, errores, llamadas/tokens/latencia del modelo, herramientas, guardrails) y del dato (trenes, retrasos, incidencias, anomalías, fuentes, antigüedad). Dashboard de Grafana listo. |

## Puesta en marcha

Este proyecto vive en la carpeta `trabajo final/` del repositorio. Todos los
comandos se ejecutan desde ahí:

```bash
cd "trabajo final"
```

### Opción A · Docker (un solo comando)

```bash
cp .env.example .env          # define GRAFANA_ADMIN_PASSWORD (obligatoria)
docker compose up --build     # usa el Ollama instalado en el ordenador (ver «Modelo del agente»)
```

Los puertos se publican solo en `127.0.0.1`. Para forzar ingestas desde fuera de
la UI, define `RAILCONTROL_ADMIN_TOKEN` y envíalo en la cabecera `X-Admin-Token`.

- UI: http://localhost:8501
- API y documentación OpenAPI: http://localhost:8000/docs
- Prometheus: http://localhost:9090
- Grafana: http://localhost:3000 (usuario `admin`, contraseña `GRAFANA_ADMIN_PASSWORD`)

### Opción B · Local

Requisitos: Python 3.12 o superior.

```bash
make install                  # crea .venv e instala dependencias
make ollama                   # comprueba Ollama y descarga el modelo del agente (una vez)
make api                      # terminal 1: API en http://localhost:8000
make ui                       # terminal 2: UI en http://localhost:8501
```

`make ollama` necesita tener [Ollama](https://ollama.com/download) instalado; si no
lo está, indica cómo instalarlo. Sin ese paso la aplicación funciona igual, pero el
chat responde en modo sin LLM (ver «Modelo del agente»).

### Opción C · Infraestructura como código (Terraform / OpenTofu)

La carpeta [`infra/terraform/`](infra/terraform/) declara la misma pila (red, volúmenes,
imágenes y los cuatro contenedores) con el proveedor de Docker. Funciona con
[OpenTofu](https://opentofu.org) (`brew install opentofu`) o con Terraform.

```bash
export TF_VAR_grafana_admin_password='una-contraseña-larga'   # obligatoria (12+ caracteres)
make infra-up                 # init + apply: construye las imágenes y arranca los servicios
make infra-down               # destroy: elimina todo lo creado
```

Las opciones (puertos, origen de datos, proveedor y modelo del agente) están en
[`variables.tf`](infra/terraform/variables.tf); hay un ejemplo en
`terraform.tfvars.example`. Los secretos se pasan como variables de entorno
(`TF_VAR_...`) y el estado (`*.tfstate`) no se sube al repositorio. Cambiando
`docker_host` (p. ej. `ssh://usuario@servidor`) se despliega en otra máquina. La CI
comprueba el formato y valida la configuración en cada cambio.

### Modelo del agente

Por defecto el agente usa un **modelo local con [Ollama](https://ollama.com)**: es
gratuito, no necesita claves y los datos no salen del ordenador.

```bash
brew install ollama           # o el instalador de https://ollama.com/download
make ollama                   # arranca Ollama si hace falta y descarga qwen3:8b (unos 5 GB)
```

Con poca memoria o disco, usa un modelo más pequeño: `RAILCONTROL_OLLAMA_MODEL=qwen3:4b`
en `.env` y vuelve a ejecutar `make ollama`.

Para usar **Claude** en su lugar, define en `.env` `RAILCONTROL_LLM_PROVIDER=anthropic`
y las credenciales (`ant auth login` o `ANTHROPIC_API_KEY`).

Si el modelo no está disponible (Ollama parado, modelo sin descargar o sin
credenciales), la aplicación funciona entera y el chat usa el **modo sin LLM**
(respuestas con reglas y plantillas). El motivo se indica en la respuesta.

En Docker, la API usa por defecto el Ollama del ordenador (`host.docker.internal`),
que en Mac aprovecha la GPU. Para llevarlo también en un contenedor:
`DOCKER_OLLAMA_BASE_URL=http://ollama:11434 docker compose --profile ollama up --build`.

El modelo, el proveedor y los límites se configuran en `.env` (ver `.env.example`).
Ningún secreto está en el código.

## Configuración principal

| Variable | Por defecto | Descripción |
|---|---|---|
| `RAILCONTROL_DATA_MODE` | `auto` | `live` (solo APIs), `sample` (solo muestra local), `auto` (APIs con respaldo) |
| `RAILCONTROL_INGEST_INTERVAL_S` | `60` | Intervalo de ingesta (mínimo 20 s por los límites de las APIs) |
| `RAILCONTROL_LLM_PROVIDER` | `ollama` | `ollama` (modelo local) o `anthropic` (Claude) |
| `RAILCONTROL_OLLAMA_MODEL` | `qwen3:8b` | Modelo de Ollama |
| `RAILCONTROL_OLLAMA_BASE_URL` | `http://localhost:11434` | Dirección del servidor de Ollama |
| `RAILCONTROL_OLLAMA_THINK` | `false` | Razonamiento del modelo (más calidad, más lento) |
| `RAILCONTROL_LLM_MODEL` | `claude-opus-5-5` | Modelo de Claude (con `anthropic`) |
| `RAILCONTROL_LLM_EFFORT` | `medium` | Esfuerzo de razonamiento de Claude (`low` … `max`) |
| `RAILCONTROL_AGENT_MAX_ITERATIONS` | `6` | Máximo de pasos herramienta→modelo por respuesta |
| `RAILCONTROL_DELAY_*_MIN` | `15/30/60` | Umbrales de retraso (media/alta/crítica) |

Todas las opciones están en [`src/railcontrol/config.py`](src/railcontrol/config.py).

## API

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/health` | Estado del servicio y del dato |
| GET | `/api/state/summary` | Resumen de la red |
| GET | `/api/trains?min_delay=&group=` | Trenes en circulación |
| GET | `/api/trains/{id}` | Detalle de un tren y sus anomalías |
| GET | `/api/incidents?only_affecting=` | Incidencias activas |
| GET | `/api/anomalies?min_severity=` | Anomalías detectadas |
| GET | `/api/sources` | Estado de las fuentes y atribución |
| POST | `/api/ingest` | Fuerza una ingesta (token opcional `X-Admin-Token`; como mucho una cada 20 s) |
| POST | `/api/chat` | Pregunta al agente `{question, history}` |
| POST | `/api/agent/briefing` | Informe de situación priorizado |
| GET | `/api/kb/documents`, `/api/kb/search?q=` | Base de conocimiento |
| GET | `/api/monitoring` | Métricas resumidas + series temporales |
| GET | `/metrics` | Métricas en formato Prometheus |

## Estructura del repositorio

```
src/railcontrol/
  config.py            Configuración (variables de entorno / .env)
  data/                Clientes HTTP, normalización, modelos, SQLite, ingesta
  analysis/            Detección de anomalías
  rag/                 Índice y búsqueda en la base de conocimiento
  agent/               Herramientas, guardrails, prompts, agente LLM, agente sin LLM, servicio
  monitoring/          Métricas Prometheus
  api/                 API FastAPI
ui/app.py              Interfaz Streamlit
knowledge_base/        Procedimientos (ficticios) en Markdown
data/sample/           Muestra real de las fuentes (modo sin conexión y tests)
monitoring/            Prometheus y Grafana (datasource + dashboard)
docker/                Dockerfiles de API y UI
infra/terraform/       Infraestructura como código (Terraform / OpenTofu)
tests/                 Pruebas unitarias y de integración (pytest)
../.github/workflows/  CI (en la raíz del repo): lint, tests, validación de IaC, build y prueba de humo
```

## Pruebas y calidad

```bash
make test                     # 63 tests: datos, anomalías, RAG, guardrails, agentes y API
make lint                     # ruff
```

Los tests no necesitan red, ni Ollama, ni clave de API: usan `data/sample` y
clientes simulados de Ollama y de Claude para probar el bucle del agente.

La CI (`.github/workflows/ci.yml`) ejecuta lint y tests, valida la infraestructura
como código, construye las imágenes y lanza una prueba de humo de la API con Docker
en cada *push* y *pull request*.

## Fuentes de datos y atribución

- **Trenalia** (https://trenalia.org): trenes, incidencias de Adif/Renfe/Rodalies y
  alertas inferidas. Sin clave, 120 req/min. Código AGPL-3.0; datos según su fuente.
- **RadarDeTrenes** (https://radardetrenes.com): flota completa incluida Cercanías.
  Sin clave, 10 req/min en `/fleet`. Proyecto independiente, no oficial.
- Datos originales de **Renfe** y **ADIF**.

La atribución se muestra en la UI y se devuelve en la API. Para actualizar la
muestra local: `make sample`.

## Limitaciones conocidas

- Con el modelo local (`qwen3:8b` en un Apple M3 Pro), una pregunta tarda entre 15 y
  90 s y el informe de turno entre 1,5 y 2 min. Un modelo pequeño usa peor las
  herramientas que uno grande: por eso el código recupera los procedimientos antes de
  preguntar al modelo, tolera argumentos mal formados y retira las citas que el
  modelo no ha consultado.

- Las posiciones y los retrasos son estimaciones; las alertas de "tren parado" son
  inferencias de la fuente, no avisos oficiales.
- La recuperación BM25 es léxica: con un corpus grande o vocabulario variado
  convendría usar embeddings (la interfaz `KnowledgeBase.search` lo permite).
- El histórico se guarda en SQLite local: para varias réplicas habría que usar
  una base de datos compartida.
