"""Agente con un modelo local servido por Ollama, con el mismo bucle de herramientas.

Usa la API nativa de Ollama (``POST /api/chat``) con *tool calling*. El bucle es el
mismo que el del agente de Claude: las mismas herramientas de solo lectura, la misma
lista blanca, el mismo límite de iteraciones y las mismas métricas de uso del modelo.
Así el resto de la aplicación (guardrails, citas, monitorización) no depende del
proveedor del modelo.
"""

from __future__ import annotations

import json
import logging
import re
import time

import httpx

from railcontrol.agent.llm_agent import LLMResult, LLMUnavailableError
from railcontrol.agent.prompts import SYSTEM_PROMPT
from railcontrol.agent.tools import TOOL_DEFINITIONS, RailTools, ToolContext
from railcontrol.config import Settings
from railcontrol.monitoring import metrics

log = logging.getLogger(__name__)

# Algunos modelos (p. ej. Qwen3) pueden dejar su razonamiento entre etiquetas <think>.
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)

PREFETCH_TEMPLATE = """

Procedimientos recuperados automáticamente para la pregunta (resultado de search_procedures; \
puedes citarlos copiando su campo "citation"). No contienen el estado actual de la red: \
para eso, llama a las herramientas de datos.
{resultado}
"""

# Herramientas en el formato de Ollama (el mismo esquema JSON que usa el agente de Claude).
OLLAMA_TOOLS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": t["name"],
            "description": t["description"],
            "parameters": t["input_schema"],
        },
    }
    for t in TOOL_DEFINITIONS
]


class OllamaAgent:
    def __init__(self, settings: Settings, tools: RailTools, client: httpx.Client | None = None):
        self.s = settings
        self.tools = tools
        self.model = settings.ollama_model
        self._client = client or httpx.Client(
            base_url=settings.ollama_base_url, timeout=settings.ollama_timeout_s
        )

    def _chat(self, messages: list[dict]) -> dict:
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": OLLAMA_TOOLS,
            "stream": False,
            "think": self.s.ollama_think,
            "keep_alive": self.s.ollama_keep_alive,
            # Contexto amplio: prompt de sistema + herramientas + resultados de las herramientas.
            "options": {"num_ctx": self.s.ollama_num_ctx, "temperature": self.s.ollama_temperature},
        }
        start = time.perf_counter()
        try:
            response = self._client.post("/api/chat", json=payload)
        except httpx.ConnectError as exc:
            metrics.LLM_CALLS.labels(self.model, "connection_error").inc()
            raise LLMUnavailableError(
                f"Ollama no responde en {self.s.ollama_base_url} (¿está arrancado? `ollama serve`)"
            ) from exc
        except httpx.TimeoutException as exc:
            metrics.LLM_CALLS.labels(self.model, "timeout").inc()
            raise LLMUnavailableError(f"Ollama no respondió en {self.s.ollama_timeout_s:.0f} s") from exc
        except httpx.HTTPError as exc:
            metrics.LLM_CALLS.labels(self.model, "connection_error").inc()
            raise LLMUnavailableError(f"Error de conexión con Ollama: {exc}") from exc
        finally:
            metrics.LLM_LATENCY.observe(time.perf_counter() - start)

        if response.status_code == 404:
            metrics.LLM_CALLS.labels(self.model, "http_404").inc()
            raise LLMUnavailableError(
                f"El modelo {self.model} no está descargado: `ollama pull {self.model}`"
            )
        if response.status_code >= 400:
            metrics.LLM_CALLS.labels(self.model, f"http_{response.status_code}").inc()
            raise LLMUnavailableError(f"Error de Ollama (HTTP {response.status_code}): {response.text[:200]}")

        data = response.json()
        tool_calls = (data.get("message") or {}).get("tool_calls") or []
        metrics.LLM_CALLS.labels(
            self.model, "tool_use" if tool_calls else (data.get("done_reason") or "stop")
        ).inc()
        for kind, key in (("input_tokens", "prompt_eval_count"), ("output_tokens", "eval_count")):
            if value := data.get(key):
                metrics.LLM_TOKENS.labels(self.model, kind).inc(value)
        return data

    def run(self, question: str, history: list[dict] | None = None) -> LLMResult:
        ctx = ToolContext()
        system = SYSTEM_PROMPT
        if self.s.ollama_prefetch_procedures:
            # RAG previo: los procedimientos relacionados con la pregunta van como contexto en
            # el mensaje de sistema. La búsqueda queda registrada (herramienta, métricas y
            # fuentes) como cualquier otra, y el modelo decide qué datos consultar.
            output, is_error = self.tools.execute("search_procedures", {"query": question[:500]}, ctx)
            if not is_error:
                system += PREFETCH_TEMPLATE.format(resultado=output)
        messages: list[dict] = [{"role": "system", "content": system}]
        for turn in (history or [])[-6:]:  # memoria corta: últimas 3 preguntas/respuestas
            if turn.get("role") in ("user", "assistant") and turn.get("content"):
                messages.append({"role": turn["role"], "content": str(turn["content"])[:4000]})
        messages.append({"role": "user", "content": question})

        totals = {"input_tokens": 0, "output_tokens": 0}
        data: dict = {}
        for iteration in range(1, self.s.agent_max_iterations + 1):
            data = self._chat(messages)
            totals["input_tokens"] += data.get("prompt_eval_count") or 0
            totals["output_tokens"] += data.get("eval_count") or 0
            message = data.get("message") or {}
            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                return LLMResult(
                    _clean(message.get("content", "")),
                    ctx,
                    totals,
                    iteration,
                    data.get("done_reason") or "stop",
                    data.get("model") or self.model,
                )
            messages.append(
                {"role": "assistant", "content": message.get("content", ""), "tool_calls": tool_calls}
            )
            for call in tool_calls:
                function = call.get("function") or {}
                name = function.get("name", "")
                output, _ = self.tools.execute(name, _arguments(function.get("arguments")), ctx)
                messages.append({"role": "tool", "content": output, "tool_name": name})

        log.warning("El agente alcanzó el máximo de %d iteraciones", self.s.agent_max_iterations)
        text = _clean((data.get("message") or {}).get("content", ""))
        return LLMResult(
            (text + "\n\n" if text else "")
            + "_He alcanzado el límite de pasos de análisis; la respuesta puede ser incompleta._",
            ctx,
            totals,
            self.s.agent_max_iterations,
            "max_iterations",
            data.get("model") or self.model,
        )


def _arguments(raw) -> dict:
    """Ollama devuelve los argumentos como objeto; algunos modelos los dan como texto JSON."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {"__argumentos_no_validos__": raw[:200]}  # la herramienta lo rechazará
        return value if isinstance(value, dict) else {}
    return {}


def _clean(text: str) -> str:
    return _THINK.sub("", text or "").strip()
