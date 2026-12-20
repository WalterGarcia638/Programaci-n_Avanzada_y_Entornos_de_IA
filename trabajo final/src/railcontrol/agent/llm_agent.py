"""Agente basado en Claude con bucle de herramientas propio.

Se usa un bucle manual (en lugar del *tool runner* del SDK) porque necesitamos
control total sobre cada paso: métricas por llamada y por herramienta, límite
de iteraciones, validación de cada herramienta contra la lista blanca y
registro de las fuentes consultadas para las citas.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import anthropic

from railcontrol.agent.prompts import SYSTEM_PROMPT
from railcontrol.agent.tools import TOOL_DEFINITIONS, RailTools, ToolContext
from railcontrol.config import Settings
from railcontrol.monitoring import metrics

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMUnavailableError(RuntimeError):
    """No se puede usar el LLM (sin credenciales, red caída, etc.)."""


@dataclass
class LLMResult:
    text: str
    ctx: ToolContext
    usage: dict = field(default_factory=dict)
    iterations: int = 0
    stop_reason: str | None = None
    model: str = ""


class ClaudeAgent:
    def __init__(self, settings: Settings, tools: RailTools, client: anthropic.Anthropic | None = None):
        self.s = settings
        self.tools = tools
        self._client = client

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            try:
                self._client = anthropic.Anthropic()
            except Exception as exc:  # credenciales ausentes o mal configuradas
                raise LLMUnavailableError(str(exc)) from exc
        return self._client

    def _create(self, messages: list[dict]):
        kwargs: dict = {
            "model": self.s.llm_model,
            "max_tokens": self.s.llm_max_tokens,
            "system": [
                # El prompt de sistema y las herramientas no cambian: se cachean.
                {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
            ],
            "tools": TOOL_DEFINITIONS,
            "messages": messages,
            "output_config": {"effort": self.s.llm_effort},
        }
        if self.s.llm_fallbacks:
            # Si el modelo rechaza la petición por sus filtros de seguridad, el servidor
            # la repite en un modelo de respaldo dentro de la misma llamada.
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        start = time.perf_counter()
        try:
            response = self.client.beta.messages.create(**kwargs)
        except anthropic.AuthenticationError as exc:
            metrics.LLM_CALLS.labels(self.s.llm_model, "auth_error").inc()
            raise LLMUnavailableError("Credenciales de Anthropic no válidas") from exc
        except anthropic.RateLimitError as exc:
            metrics.LLM_CALLS.labels(self.s.llm_model, "rate_limited").inc()
            raise LLMUnavailableError("Límite de uso del LLM alcanzado") from exc
        except anthropic.APIStatusError as exc:
            metrics.LLM_CALLS.labels(self.s.llm_model, f"http_{exc.status_code}").inc()
            raise LLMUnavailableError(f"Error del LLM (HTTP {exc.status_code})") from exc
        except anthropic.APIConnectionError as exc:
            metrics.LLM_CALLS.labels(self.s.llm_model, "connection_error").inc()
            raise LLMUnavailableError("Sin conexión con el LLM") from exc
        except TypeError as exc:  # p. ej. "Could not resolve authentication method"
            metrics.LLM_CALLS.labels(self.s.llm_model, "auth_error").inc()
            raise LLMUnavailableError(str(exc)) from exc
        finally:
            metrics.LLM_LATENCY.observe(time.perf_counter() - start)
        metrics.LLM_CALLS.labels(self.s.llm_model, response.stop_reason or "unknown").inc()
        usage = response.usage
        for kind in (
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        ):
            value = getattr(usage, kind, None) or 0
            if value:
                metrics.LLM_TOKENS.labels(self.s.llm_model, kind).inc(value)
        return response

    def run(self, question: str, history: list[dict] | None = None) -> LLMResult:
        messages: list[dict] = []
        for turn in (history or [])[-6:]:  # memoria corta: últimas 3 preguntas/respuestas
            if turn.get("role") in ("user", "assistant") and turn.get("content"):
                messages.append({"role": turn["role"], "content": str(turn["content"])[:4000]})
        # La conversación debe empezar por el usuario y alternar roles.
        while messages and messages[0]["role"] != "user":
            messages.pop(0)
        if messages and messages[-1]["role"] == "user":
            messages.pop()
        messages.append({"role": "user", "content": question})

        ctx = ToolContext()
        totals = {"input_tokens": 0, "output_tokens": 0}
        response = None
        for iteration in range(1, self.s.agent_max_iterations + 1):
            response = self._create(messages)
            for k in totals:
                totals[k] += getattr(response.usage, k, 0) or 0

            if response.stop_reason == "refusal":
                return LLMResult(
                    "No puedo ayudar con esta petición.",
                    ctx,
                    totals,
                    iteration,
                    "refusal",
                    response.model,
                )
            # Se devuelve el contenido completo (incluidos bloques de razonamiento) sin editar.
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "pause_turn":
                continue
            if response.stop_reason != "tool_use":
                break

            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                output, is_error = self.tools.execute(block.name, block.input, ctx)
                results.append(
                    {"type": "tool_result", "tool_use_id": block.id, "content": output, "is_error": is_error}
                )
            # Todos los resultados en un único mensaje de usuario.
            messages.append({"role": "user", "content": results})
        else:
            log.warning("El agente alcanzó el máximo de %d iteraciones", self.s.agent_max_iterations)
            text = _text_of(response) if response else ""
            return LLMResult(
                (text + "\n\n" if text else "")
                + "_He alcanzado el límite de pasos de análisis; la respuesta puede ser incompleta._",
                ctx,
                totals,
                self.s.agent_max_iterations,
                "max_iterations",
                response.model if response else "",
            )

        assert response is not None
        if response.stop_reason == "max_tokens":
            log.warning("Respuesta truncada por max_tokens")
        return LLMResult(_text_of(response), ctx, totals, iteration, response.stop_reason, response.model)


def _text_of(response) -> str:
    return "\n".join(b.text for b in response.content if b.type == "text").strip()
