"""Configuración centralizada.

Todos los valores se leen de variables de entorno (prefijo ``RAILCONTROL_``) o de
un fichero ``.env``. Ningún secreto vive en el código. Por defecto el agente usa un
modelo local con Ollama, que no necesita claves. Si se elige Anthropic, la clave se lee
de ``ANTHROPIC_API_KEY`` (o de un perfil de ``ant auth login``) por el propio SDK.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RAILCONTROL_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Datos -------------------------------------------------------------
    # live: solo APIs; sample: solo ficheros locales; auto: APIs con respaldo local
    data_mode: Literal["live", "sample", "auto"] = "auto"
    trenalia_base_url: str = "https://trenalia.org/api/v1"
    radar_base_url: str = "https://radardetrenes.com/api/v1"
    http_timeout_s: float = 15.0
    user_agent: str = "railcontrol-academic/0.1 (+proyecto universitario)"
    ingest_interval_s: int = Field(default=60, ge=20)  # /fleet admite 10 req/min
    include_commuter: bool = True
    sample_dir: Path = PROJECT_ROOT / "data" / "sample"
    db_path: Path = PROJECT_ROOT / "data" / "railcontrol.db"
    history_retention_h: int = 24

    # --- Detección de anomalías -------------------------------------------
    delay_warn_min: int = 15
    delay_high_min: int = 30
    delay_critical_min: int = 60
    zscore_threshold: float = 3.5
    propagation_min_increase: int = 10
    cluster_radius_km: float = 25.0
    cluster_min_trains: int = 3
    incident_radius_km: float = 15.0
    stale_data_min: int = 10

    # --- RAG ---------------------------------------------------------------
    kb_dir: Path = PROJECT_ROOT / "knowledge_base"
    rag_top_k: int = 4

    # --- Agente / LLM ------------------------------------------------------
    llm_enabled: bool = True
    # ollama: modelo local, gratuito y sin enviar datos fuera · anthropic: Claude por API
    llm_provider: Literal["ollama", "anthropic"] = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:8b"
    ollama_think: bool = False  # razonamiento de Qwen3: más calidad, bastante más lento
    ollama_num_ctx: int = Field(default=16384, ge=2048)
    ollama_temperature: float = Field(default=0.2, ge=0, le=2)
    ollama_timeout_s: float = 300.0
    ollama_keep_alive: str = "30m"  # tiempo que el modelo sigue cargado en memoria
    # Los modelos pequeños a veces no consultan los procedimientos antes de responder: con
    # esta opción el código los recupera siempre para la pregunta (RAG previo) y el modelo
    # dispone de fuentes reales que citar. Puede seguir llamando a search_procedures.
    ollama_prefetch_procedures: bool = True
    # Opciones de Anthropic (solo con llm_provider=anthropic)
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    llm_max_tokens: int = 16000
    llm_fallbacks: bool = True  # fallback de servidor ante rechazos
    agent_max_iterations: int = 6
    max_question_chars: int = 2000
    chat_rate_limit_per_min: int = 20

    # --- API / UI ----------------------------------------------------------
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_url: str = "http://localhost:8000"  # usada por la UI
    # Si se define, POST /api/ingest exige la cabecera X-Admin-Token con este valor.
    admin_token: str | None = None
    # Tiempo mínimo entre ingestas forzadas (protege los límites de las APIs externas).
    ingest_cooldown_s: int = Field(default=20, ge=0)
    log_level: str = "INFO"

    @property
    def active_llm_model(self) -> str | None:
        """Modelo que usa el agente, o None si el LLM está desactivado."""
        if not self.llm_enabled:
            return None
        return self.ollama_model if self.llm_provider == "ollama" else self.llm_model


@lru_cache
def get_settings() -> Settings:
    return Settings()


def configure_logging(level: str | None = None) -> None:
    logging.basicConfig(
        level=(level or get_settings().log_level).upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
