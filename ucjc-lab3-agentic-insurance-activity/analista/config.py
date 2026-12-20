"""Rutas y configuración. Todo lo configurable se lee de variables de entorno (o de `.env`)."""

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

# CrewAI envía telemetría anónima por defecto: se desactiva para no sacar datos del equipo.
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
# La descarga del modelo de embeddings por el protocolo Xet de Hugging Face puede bloquearse.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

DIR_DATOS = RAIZ / "data"
DIR_DOCS = RAIZ / "docs"
DIR_PARTES = RAIZ / "partes"
DIR_MODELOS = Path(os.getenv("LAB3_DIR_MODELOS", RAIZ / ".cache" / "modelos"))
DIR_CHROMA = Path(os.getenv("LAB3_DIR_CHROMA", RAIZ / "chroma_db"))
DIR_SALIDAS = Path(os.getenv("LAB3_DIR_SALIDAS", RAIZ / "salidas"))
RUTA_ETIQUETAS = RAIZ / "evaluacion" / "etiquetas.csv"

# Modelo de lenguaje de los agentes (formato de CrewAI: "proveedor/modelo").
#   anthropic/claude-opus-5-5   -> necesita ANTHROPIC_API_KEY
#   ollama/llama3.1:8b          -> modelo local con Ollama
MODELO_LLM = os.getenv("LAB3_LLM", "anthropic/claude-opus-5-5")

# Modelo de embeddings multilingüe (los documentos y los partes están en español).
MODELO_EMBEDDINGS = os.getenv("LAB3_EMBEDDINGS", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
COLECCION_CHROMA = "condiciones_polizas"
