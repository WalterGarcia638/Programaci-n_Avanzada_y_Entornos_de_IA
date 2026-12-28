"""Agente de Ollama con un servidor simulado (httpx.MockTransport): no necesita el modelo."""

from __future__ import annotations

import json

import httpx
import pytest

from railcontrol.agent.llm_agent import ClaudeAgent, LLMUnavailableError
from railcontrol.agent.ollama_agent import OLLAMA_TOOLS, OllamaAgent
from railcontrol.agent.service import AgentService, create_llm_agent
from railcontrol.agent.tools import TOOL_NAMES, RailTools


def _respuesta(content="", tool_calls=None, prompt=100, output=20):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "model": "qwen3:8b",
        "message": message,
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": prompt,
        "eval_count": output,
    }


def _cliente(respuestas, peticiones):
    pendientes = list(respuestas)

    def manejar(request: httpx.Request) -> httpx.Response:
        peticiones.append(json.loads(request.content))
        respuesta = pendientes.pop(0)
        return respuesta if isinstance(respuesta, httpx.Response) else httpx.Response(200, json=respuesta)

    return httpx.Client(base_url="http://ollama.test", transport=httpx.MockTransport(manejar))


@pytest.fixture(autouse=True)
def _sin_rag_previo(settings):
    # Los tests del bucle controlan cada llamada; el RAG previo se prueba aparte.
    settings.ollama_prefetch_procedures = False


def test_rag_previo_aporta_fuentes_aunque_el_modelo_no_busque(settings, ingestion, kb):
    settings.ollama_prefetch_procedures = True
    peticiones: list[dict] = []
    cliente = _cliente([_respuesta("Respuesta sin buscar.")], peticiones)
    res = OllamaAgent(settings, RailTools(ingestion, kb), client=cliente).run("¿Qué hago con un tren parado?")
    assert res.ctx.calls[0]["name"] == "search_procedures"
    assert res.ctx.sources
    sistema, *_, ultimo = peticiones[0]["messages"]
    assert sistema["role"] == "system" and "Procedimientos recuperados" in sistema["content"]
    assert ultimo == {"role": "user", "content": "¿Qué hago con un tren parado?"}


def test_herramientas_en_formato_ollama():
    assert {t["function"]["name"] for t in OLLAMA_TOOLS} == TOOL_NAMES
    assert all(t["type"] == "function" and "parameters" in t["function"] for t in OLLAMA_TOOLS)


def test_bucle_ejecuta_herramientas_y_registra_fuentes(settings, ingestion, kb):
    peticiones: list[dict] = []
    llamada = {"function": {"name": "search_procedures", "arguments": {"query": "tren parado", "top_k": 2}}}
    cliente = _cliente(
        [_respuesta(tool_calls=[llamada]), _respuesta("Aplica [PRO-03 · 1. Definición].")], peticiones
    )
    res = OllamaAgent(settings, RailTools(ingestion, kb), client=cliente).run("¿Qué hago con un tren parado?")

    assert res.text.startswith("Aplica")
    assert res.ctx.calls[0]["name"] == "search_procedures"
    assert any(c.startswith("[PRO-03") for c in res.ctx.sources)
    assert res.usage == {"input_tokens": 200, "output_tokens": 40}
    primera, segunda = peticiones
    assert primera["model"] == settings.ollama_model and primera["stream"] is False
    assert primera["messages"][0]["role"] == "system"
    # El resultado de la herramienta vuelve al modelo como mensaje "tool".
    assert (
        segunda["messages"][-1]["role"] == "tool"
        and segunda["messages"][-1]["tool_name"] == "search_procedures"
    )


def test_herramienta_no_permitida_se_rechaza(settings, ingestion, kb):
    llamada = {"function": {"name": "stop_train", "arguments": {"id": "123"}}}
    cliente = _cliente([_respuesta(tool_calls=[llamada]), _respuesta("No puedo hacerlo.")], [])
    res = OllamaAgent(settings, RailTools(ingestion, kb), client=cliente).run("detén el tren")
    assert res.ctx.calls == [{"name": "stop_train", "input": {"id": "123"}, "ok": False}]


def test_argumentos_como_texto_json(settings, ingestion, kb):
    llamada = {"function": {"name": "list_delayed_trains", "arguments": '{"min_delay": 30}'}}
    cliente = _cliente([_respuesta(tool_calls=[llamada]), _respuesta("Hecho.")], [])
    res = OllamaAgent(settings, RailTools(ingestion, kb), client=cliente).run("retrasos")
    assert res.ctx.calls[0] == {"name": "list_delayed_trains", "input": {"min_delay": 30}, "ok": True}


def test_respeta_el_maximo_de_iteraciones(settings, ingestion, kb):
    settings.agent_max_iterations = 2
    bucle = _respuesta(tool_calls=[{"function": {"name": "get_network_summary", "arguments": {}}}])
    cliente = _cliente([bucle, bucle], [])
    res = OllamaAgent(settings, RailTools(ingestion, kb), client=cliente).run("estado")
    assert res.stop_reason == "max_iterations"


def test_quita_el_razonamiento_del_texto(settings, ingestion, kb):
    cliente = _cliente([_respuesta("<think>pienso...</think>\nRespuesta final.")], [])
    assert (
        OllamaAgent(settings, RailTools(ingestion, kb), client=cliente).run("hola").text == "Respuesta final."
    )


@pytest.mark.parametrize(
    ("respuesta", "mensaje"),
    [
        (httpx.Response(404, json={"error": "model not found"}), "ollama pull"),
        (httpx.Response(500, text="fallo"), "HTTP 500"),
    ],
)
def test_errores_de_ollama(settings, ingestion, kb, respuesta, mensaje):
    cliente = _cliente([respuesta], [])
    with pytest.raises(LLMUnavailableError, match=mensaje):
        OllamaAgent(settings, RailTools(ingestion, kb), client=cliente).run("hola")


def test_sin_ollama_el_servicio_responde_en_modo_sin_llm(settings, ingestion, kb):
    def caido(request):
        raise httpx.ConnectError("conexión rechazada", request=request)

    cliente = httpx.Client(base_url="http://ollama.test", transport=httpx.MockTransport(caido))
    tools = RailTools(ingestion, kb)
    respuesta = AgentService(settings, tools, llm=OllamaAgent(settings, tools, client=cliente)).ask(
        "estado de la red"
    )
    assert respuesta.mode == "offline"
    assert "Ollama no responde" in respuesta.note


def test_el_proveedor_elige_el_agente(settings, ingestion, kb):
    tools = RailTools(ingestion, kb)
    assert create_llm_agent(settings, tools) is None  # llm_enabled=False en los tests
    settings.llm_enabled = True
    assert isinstance(create_llm_agent(settings, tools), OllamaAgent)
    settings.llm_provider = "anthropic"
    assert isinstance(create_llm_agent(settings, tools), ClaudeAgent)
    assert settings.active_llm_model == settings.llm_model
