"""Métricas Prometheus del sistema y del dato de la red.

Se exponen en ``GET /metrics`` (formato Prometheus, para Grafana) y se
resumen en ``GET /api/monitoring`` (JSON, para el panel de la UI).
"""

from __future__ import annotations

from prometheus_client import REGISTRY, Counter, Gauge, Histogram

# --- Sistema: API --------------------------------------------------------
HTTP_REQUESTS = Counter("railcontrol_http_requests_total", "Peticiones HTTP", ["method", "route", "status"])
HTTP_LATENCY = Histogram(
    "railcontrol_http_request_seconds",
    "Latencia de las peticiones HTTP",
    ["route"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
HTTP_ERRORS = Counter("railcontrol_http_errors_total", "Respuestas 5xx", ["route"])

# --- Sistema: modelo de lenguaje -----------------------------------------
LLM_CALLS = Counter("railcontrol_llm_calls_total", "Llamadas al LLM", ["model", "outcome"])
LLM_LATENCY = Histogram(
    "railcontrol_llm_call_seconds",
    "Latencia de cada llamada al LLM",
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 80, 160),
)
LLM_TOKENS = Counter("railcontrol_llm_tokens_total", "Tokens consumidos", ["model", "kind"])
AGENT_TOOL_CALLS = Counter(
    "railcontrol_agent_tool_calls_total", "Herramientas invocadas", ["tool", "outcome"]
)
AGENT_QUESTIONS = Counter("railcontrol_agent_questions_total", "Preguntas al agente", ["mode"])
GUARDRAIL_BLOCKS = Counter(
    "railcontrol_guardrail_blocks_total", "Peticiones bloqueadas por guardrails", ["reason"]
)
RAG_QUERIES = Counter("railcontrol_rag_queries_total", "Consultas a la base de conocimiento")

# --- Ingesta -------------------------------------------------------------
INGEST_RUNS = Counter("railcontrol_ingest_runs_total", "Ciclos de ingesta", ["outcome"])
INGEST_SECONDS = Histogram("railcontrol_ingest_seconds", "Duración de la ingesta")
SOURCE_LATENCY = Histogram("railcontrol_source_seconds", "Latencia de las fuentes externas", ["source"])
SOURCE_ERRORS = Counter("railcontrol_source_errors_total", "Errores por fuente", ["source"])
SOURCE_UP = Gauge("railcontrol_source_up", "Fuente disponible (1/0)", ["source"])

# --- Dato de la red ------------------------------------------------------
TRAINS_ACTIVE = Gauge("railcontrol_trains_active", "Trenes en circulación", ["group"])
TRAINS_DELAYED = Gauge("railcontrol_trains_delayed", "Trenes con retraso >= 5 min")
DELAY_MEAN = Gauge("railcontrol_delay_mean_minutes", "Retraso medio (min)")
DELAY_P90 = Gauge("railcontrol_delay_p90_minutes", "Percentil 90 del retraso (min)")
INCIDENTS_ACTIVE = Gauge("railcontrol_incidents_active", "Incidencias activas", ["level"])
ANOMALIES_ACTIVE = Gauge("railcontrol_anomalies_active", "Anomalías detectadas", ["severity"])
DATA_AGE = Gauge("railcontrol_data_age_seconds", "Antigüedad del último snapshot")


def _sum_samples(metric_name: str, sample_suffix: str = "", **label_filter: str) -> float:
    total = 0.0
    for metric in REGISTRY.collect():
        if metric.name != metric_name:
            continue
        for sample in metric.samples:
            if not sample.name.endswith(sample_suffix):
                continue
            if all(sample.labels.get(k) == v for k, v in label_filter.items()):
                total += sample.value
    return total


def _by_label(metric_name: str, label: str, sample_suffix: str = "") -> dict[str, float]:
    out: dict[str, float] = {}
    for metric in REGISTRY.collect():
        if metric.name != metric_name:
            continue
        for sample in metric.samples:
            if sample.name.endswith(sample_suffix) and label in sample.labels:
                key = sample.labels[label]
                out[key] = out.get(key, 0.0) + sample.value
    return out


def _avg(metric_name: str) -> float | None:
    count = _sum_samples(metric_name, "_count")
    return (_sum_samples(metric_name, "_sum") / count) if count else None


def summary() -> dict:
    """Resumen legible de las métricas para el panel de la UI."""
    llm_latency = _avg("railcontrol_llm_call_seconds")
    http_latency = _avg("railcontrol_http_request_seconds")
    return {
        "http": {
            "requests": _sum_samples("railcontrol_http_requests", "_total"),
            "errors_5xx": _sum_samples("railcontrol_http_errors", "_total"),
            "avg_latency_ms": round(http_latency * 1000, 1) if http_latency else None,
            "by_route": _by_label("railcontrol_http_requests", "route", "_total"),
        },
        "llm": {
            "calls": _by_label("railcontrol_llm_calls", "outcome", "_total"),
            "avg_latency_s": round(llm_latency, 2) if llm_latency else None,
            "tokens": _by_label("railcontrol_llm_tokens", "kind", "_total"),
            "questions_by_mode": _by_label("railcontrol_agent_questions", "mode", "_total"),
            "tool_calls": _by_label("railcontrol_agent_tool_calls", "tool", "_total"),
            "guardrail_blocks": _by_label("railcontrol_guardrail_blocks", "reason", "_total"),
            "rag_queries": _sum_samples("railcontrol_rag_queries", "_total"),
        },
        "ingest": {
            "runs": _by_label("railcontrol_ingest_runs", "outcome", "_total"),
            "avg_seconds": _avg("railcontrol_ingest_seconds"),
            "source_errors": _by_label("railcontrol_source_errors", "source", "_total"),
            "source_up": _by_label("railcontrol_source_up", "source"),
        },
        "network": {
            "trains_by_group": _by_label("railcontrol_trains_active", "group"),
            "trains_delayed": _sum_samples("railcontrol_trains_delayed"),
            "delay_mean": _sum_samples("railcontrol_delay_mean_minutes"),
            "delay_p90": _sum_samples("railcontrol_delay_p90_minutes"),
            "incidents_by_level": _by_label("railcontrol_incidents_active", "level"),
            "anomalies_by_severity": _by_label("railcontrol_anomalies_active", "severity"),
            "data_age_s": _sum_samples("railcontrol_data_age_seconds"),
        },
    }
