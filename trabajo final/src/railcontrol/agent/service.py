"""Orquestación del agente: guardrails -> LLM (o modo sin LLM) -> salida."""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass, field

from railcontrol.agent.guardrails import check_input, finalize_output
from railcontrol.agent.llm_agent import ClaudeAgent, LLMUnavailableError
from railcontrol.agent.offline_agent import OfflineAgent
from railcontrol.agent.ollama_agent import OllamaAgent
from railcontrol.agent.prompts import BRIEFING_PROMPT
from railcontrol.agent.tools import RailTools, ToolContext
from railcontrol.config import Settings
from railcontrol.monitoring import metrics

log = logging.getLogger(__name__)


@dataclass
class AgentAnswer:
    answer: str
    mode: str  # llm | offline | blocked
    tool_calls: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    latency_ms: float = 0.0
    guardrail: str | None = None
    note: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def create_llm_agent(settings: Settings, tools: RailTools) -> ClaudeAgent | OllamaAgent | None:
    """Agente del proveedor configurado (``RAILCONTROL_LLM_PROVIDER``), o None sin LLM."""
    if not settings.llm_enabled:
        return None
    if settings.llm_provider == "anthropic":
        return ClaudeAgent(settings, tools)
    return OllamaAgent(settings, tools)


class AgentService:
    def __init__(self, settings: Settings, tools: RailTools, llm: ClaudeAgent | OllamaAgent | None = None):
        self.s = settings
        self.tools = tools
        self.llm = llm if llm is not None else create_llm_agent(settings, tools)
        self.offline = OfflineAgent(tools)

    def ask(self, question: str, history: list[dict] | None = None) -> AgentAnswer:
        start = time.perf_counter()
        guard = check_input(question, self.s.max_question_chars)
        if not guard.allowed:
            metrics.AGENT_QUESTIONS.labels("blocked").inc()
            return AgentAnswer(guard.message, "blocked", guardrail=guard.reason, latency_ms=_ms(start))
        return self._run(
            lambda: self.llm.run(question, history),  # type: ignore[union-attr]
            lambda: self.offline.run(question),
            start,
        )

    def briefing(self) -> AgentAnswer:
        start = time.perf_counter()
        return self._run(
            lambda: self.llm.run(BRIEFING_PROMPT),  # type: ignore[union-attr]
            self.offline.briefing,
            start,
        )

    def _run(self, llm_call, offline_call, start: float) -> AgentAnswer:
        note = None
        if self.llm is not None:
            try:
                res = llm_call()
                metrics.AGENT_QUESTIONS.labels("llm").inc()
                return self._answer(
                    res.text,
                    "llm",
                    res.ctx,
                    start,
                    usage={
                        **res.usage,
                        "iterations": res.iterations,
                        "stop_reason": res.stop_reason,
                        "model": res.model,
                    },
                )
            except LLMUnavailableError as exc:
                log.warning("LLM no disponible, uso el modo sin LLM: %s", exc)
                note = f"LLM no disponible ({exc}); respuesta en modo sin LLM."
        text, ctx = offline_call()
        metrics.AGENT_QUESTIONS.labels("offline").inc()
        answer = self._answer(text, "offline", ctx, start)
        answer.note = note
        return answer

    @staticmethod
    def _answer(
        text: str, mode: str, ctx: ToolContext, start: float, usage: dict | None = None
    ) -> AgentAnswer:
        return AgentAnswer(
            answer=finalize_output(text, ctx.sources),
            mode=mode,
            tool_calls=ctx.calls,
            sources=list(ctx.sources.values()),
            usage=usage or {},
            latency_ms=_ms(start),
        )


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)
