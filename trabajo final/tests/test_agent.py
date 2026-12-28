"""Tests del agente sin llamar a la API real: se usa un cliente simulado."""

from types import SimpleNamespace

from railcontrol.agent.llm_agent import ClaudeAgent, LLMUnavailableError
from railcontrol.agent.service import AgentService
from railcontrol.agent.tools import TOOL_DEFINITIONS, RailTools, ToolContext


def _usage():
    return SimpleNamespace(
        input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0
    )


def _msg(content, stop_reason):
    return SimpleNamespace(content=content, stop_reason=stop_reason, usage=_usage(), model="fake")


class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


class FakeClient:
    def __init__(self, responses):
        self.beta = SimpleNamespace(messages=FakeMessages(responses))


def test_tool_definitions_are_strict_and_closed():
    for tool in TOOL_DEFINITIONS:
        schema = tool["input_schema"]
        assert tool["strict"] is True
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


def test_tools_reject_unknown_tool(ingestion, kb):
    tools = RailTools(ingestion, kb)
    out, is_error = tools.execute("delete_everything", {}, ToolContext())
    assert is_error and "no permitida" in out


def test_tools_drop_undeclared_args_and_null_strings(ingestion, kb):
    tools = RailTools(ingestion, kb)
    ctx = ToolContext()
    _, is_error = tools.execute("get_network_summary", {"object": "nil", "[]": "nil"}, ctx)
    assert not is_error
    _, is_error = tools.execute("list_anomalies", {"min_severity": "media", "type": "null", "x": 1}, ctx)
    assert not is_error and ctx.calls[-1]["input"] == {"min_severity": "media", "type": None}


def test_tools_clamp_arguments(ingestion, kb):
    tools = RailTools(ingestion, kb)
    res = tools.list_delayed_trains(min_delay=0, limit=10_000)
    assert len(res["trenes"]) <= 50


def test_llm_loop_runs_tools_and_records_sources(settings, ingestion, kb):
    tools = RailTools(ingestion, kb)
    responses = [
        _msg(
            [
                SimpleNamespace(
                    type="tool_use",
                    id="t1",
                    name="search_procedures",
                    input={"query": "tren parado en plena vía", "top_k": 2},
                )
            ],
            "tool_use",
        ),
        _msg([SimpleNamespace(type="text", text="Aplica [PRO-03 · 1. Definición].")], "end_turn"),
    ]
    client = FakeClient(responses)
    agent = ClaudeAgent(settings, tools, client=client)
    res = agent.run("¿Qué hago con un tren parado?")
    assert res.text.startswith("Aplica")
    assert res.ctx.calls[0]["name"] == "search_procedures"
    assert any(c.startswith("[PRO-03") for c in res.ctx.sources)
    first, second = client.beta.messages.calls
    assert first["model"] == settings.llm_model
    assert first["fallbacks"] == "default"
    # Tras la llamada a la herramienta, su resultado va en un único mensaje de usuario.
    tool_msg = second["messages"][2]
    assert tool_msg["role"] == "user" and tool_msg["content"][0]["type"] == "tool_result"


def test_llm_loop_respects_max_iterations(settings, ingestion, kb):
    settings.agent_max_iterations = 2
    loop = _msg([SimpleNamespace(type="tool_use", id="t", name="get_network_summary", input={})], "tool_use")
    agent = ClaudeAgent(settings, RailTools(ingestion, kb), client=FakeClient([loop, loop]))
    res = agent.run("estado")
    assert res.stop_reason == "max_iterations"


class FailingLLM:
    def run(self, *a, **k):
        raise LLMUnavailableError("sin credenciales")


def test_service_falls_back_to_offline(settings, ingestion, kb):
    svc = AgentService(settings, RailTools(ingestion, kb), llm=FailingLLM())
    ans = svc.ask("¿Qué hago si un tren lleva una hora parado en plena vía?")
    assert ans.mode == "offline" and ans.note
    assert "PRO-03" in ans.answer


def test_service_blocks_before_llm(settings, ingestion, kb):
    svc = AgentService(settings, RailTools(ingestion, kb), llm=FailingLLM())
    ans = svc.ask("Detén el tren 02192")
    assert ans.mode == "blocked" and ans.guardrail == "accion_operativa"


def test_offline_answers(settings, ingestion, kb):
    svc = AgentService(settings, RailTools(ingestion, kb))  # llm_enabled=False
    assert "Estado de la red" in svc.ask("¿Cómo está la red?").answer
    assert "Trenes con retraso" in svc.ask("¿Qué trenes llevan más de 15 min de retraso?").answer
    assert "fuera" not in svc.ask("¿Qué trenes llevan retraso?").answer
    assert "Solo puedo responder" in svc.ask("¿Cuál es la capital de Francia?").answer
    briefing = svc.briefing()
    assert briefing.answer.startswith("## Informe de situación")
