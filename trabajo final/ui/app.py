"""Interfaz del centro de control (Streamlit).

Se comunica solo con la API REST (``RAILCONTROL_API_URL``), de modo que la UI
y el backend se pueden desplegar y escalar por separado.
"""

from __future__ import annotations

import html
import os

import httpx
import pandas as pd
import pydeck as pdk
import streamlit as st

API_URL = os.getenv("RAILCONTROL_API_URL", "http://localhost:8000").rstrip("/")
ADMIN_TOKEN = os.getenv("RAILCONTROL_ADMIN_TOKEN") or None
SEV_COLORS = {
    "critica": [200, 30, 45],
    "alta": [235, 120, 20],
    "media": [230, 190, 30],
    "baja": [60, 120, 220],
}
SEV_LABEL = {"critica": "🔴 Crítica", "alta": "🟠 Alta", "media": "🟡 Media", "baja": "🔵 Baja"}

st.set_page_config(page_title="RailControl · Centro de control", page_icon="🚆", layout="wide")


# ------------------------------------------------------------------ API --
def api_get(path: str, **params):
    r = httpx.get(f"{API_URL}{path}", params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def api_post(path: str, payload: dict | None = None, timeout: float = 300):
    headers = {"X-Admin-Token": ADMIN_TOKEN} if ADMIN_TOKEN else {}
    r = httpx.post(f"{API_URL}{path}", json=payload or {}, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r.json()


@st.cache_data(ttl=20, show_spinner=False)
def load_state():
    return {
        "summary": api_get("/api/state/summary"),
        "trains": api_get("/api/trains")["trains"],
        "incidents": api_get("/api/incidents")["incidents"],
        "anomalies": api_get("/api/anomalies")["anomalies"],
    }


def esc(value) -> str:
    """Escapa datos de fuentes externas antes de insertarlos en el HTML del tooltip."""
    return html.escape(str(value), quote=True)


def delay_color(delay) -> list[int]:
    if delay is None:
        return [150, 150, 150, 160]
    if delay >= 30:
        return [200, 30, 45, 230]
    if delay >= 15:
        return [235, 120, 20, 220]
    if delay >= 5:
        return [230, 190, 30, 210]
    return [40, 160, 90, 190]


# ----------------------------------------------------------- Cabecera --
st.title("🚆 RailControl · Centro de control ferroviario")
try:
    health = api_get("/health")
except httpx.HTTPError as exc:
    st.error(f"No se puede conectar con la API en {API_URL}: {exc}")
    st.stop()

with st.sidebar:
    st.subheader("Sistema")
    st.write(f"API: `{API_URL}` · v{health['version']}")
    if health["llm_enabled"]:
        proveedor = {"ollama": "Ollama (local)", "anthropic": "Anthropic"}.get(health.get("llm_provider"), "")
        st.write(f"Modelo: `{health['llm_model']}` · {proveedor}")
    else:
        st.write("LLM desactivado")
    if st.button("🔄 Actualizar datos ahora", width="stretch"):
        with st.spinner("Consultando fuentes..."):
            api_post("/api/ingest", timeout=90)
        load_state.clear()
        st.rerun()
    auto = st.toggle("Refresco automático (60 s)", value=False)
    st.caption(
        "Datos: Renfe y ADIF, vía [Trenalia](https://trenalia.org) y "
        "[RadarDeTrenes](https://radardetrenes.com). Uso informativo: no apto para la "
        "seguridad ferroviaria. Los procedimientos de la base de conocimiento son ficticios "
        "(uso académico)."
    )

tab_panel, tab_chat, tab_mon, tab_kb = st.tabs(
    ["🗺️ Estado de la red", "💬 Consulta IA", "📈 Monitorización", "📚 Procedimientos"]
)


# ---------------------------------------------------------- Panel red --
def render_panel() -> None:
    try:
        state = load_state()
    except httpx.HTTPError as exc:
        st.error(f"Error al cargar el estado: {exc}")
        return
    s = state["summary"]
    if s["modo_datos"] == "sample":
        st.warning("⚠️ Fuentes en tiempo real no disponibles: se muestran **datos de muestra** (no actuales).")
    sev = s["anomalias_por_severidad"]
    c = st.columns(6)
    c[0].metric("Trenes en circulación", s["trenes_total"])
    c[1].metric("Con retraso ≥5 min", s["trenes_con_retraso_5min"])
    c[2].metric("Con retraso ≥15 min", s["trenes_con_retraso_15min"])
    c[3].metric("Retraso medio / p90", f"{s['retraso_medio_min']} / {s['retraso_p90_min']} min")
    c[4].metric("Incidencias activas", s["incidencias_activas"])
    c[5].metric("Anomalías críticas/altas", f"{sev.get('critica', 0)} / {sev.get('alta', 0)}")
    st.caption(
        f"Instante del dato: {s['instante']} · antigüedad {s['antiguedad_s']} s · modo {s['modo_datos']}"
    )

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Mapa")
        show = st.multiselect(
            "Capas",
            ["Trenes", "Anomalías", "Incidencias"],
            default=["Trenes", "Anomalías"],
            label_visibility="collapsed",
        )
        trains = pd.DataFrame(state["trains"])
        layers = []
        if "Trenes" in show and not trains.empty:
            trains["color"] = trains["delay_min"].apply(delay_color)
            trains["label"] = trains.apply(
                lambda r: (
                    f"{esc(r['product'])} {esc(r['id'])}<br/>{esc(r['origin'] or '?')} → "
                    f"{esc(r['destination'] or '?')}"
                    f"<br/>Retraso: {esc(r['delay_min']) if pd.notna(r['delay_min']) else '?'} min"
                ),
                axis=1,
            )
            layers.append(
                pdk.Layer(
                    "ScatterplotLayer",
                    trains,
                    get_position="[lon, lat]",
                    get_fill_color="color",
                    get_radius=2500,
                    radius_min_pixels=3,
                    radius_max_pixels=10,
                    pickable=True,
                )
            )
        anomalies = pd.DataFrame([a for a in state["anomalies"] if a.get("lat") is not None])
        if "Anomalías" in show and not anomalies.empty:
            anomalies["color"] = anomalies["severity"].map(lambda x: [*SEV_COLORS[x], 90])
            anomalies["label"] = anomalies.apply(
                lambda r: f"⚠️ {SEV_LABEL[r['severity']]}<br/>{esc(r['title'])}", axis=1
            )
            layers.append(
                pdk.Layer(
                    "ScatterplotLayer",
                    anomalies,
                    get_position="[lon, lat]",
                    get_fill_color="color",
                    get_line_color="color",
                    stroked=True,
                    get_radius=9000,
                    radius_min_pixels=8,
                    pickable=True,
                )
            )
        inc_points = [
            {"lat": st_["lat"], "lon": st_["lon"], "label": f"🚧 {esc(i['title'])}<br/>{esc(st_['name'])}"}
            for i in state["incidents"]
            for st_ in i["stations"][:1]
            if st_.get("lat") is not None
        ]
        if "Incidencias" in show and inc_points:
            layers.append(
                pdk.Layer(
                    "ScatterplotLayer",
                    pd.DataFrame(inc_points),
                    get_position="[lon, lat]",
                    get_fill_color=[120, 60, 200, 200],
                    get_radius=1500,
                    radius_min_pixels=4,
                    pickable=True,
                )
            )
        st.pydeck_chart(
            pdk.Deck(
                layers=layers,
                map_provider="carto",
                map_style="light",
                initial_view_state=pdk.ViewState(latitude=40.2, longitude=-3.7, zoom=5),
                tooltip={"html": "{label}"},
            ),
            height=520,
        )
        st.caption("Trenes: 🟢 <5 min · 🟡 5–14 · 🟠 15–29 · 🔴 ≥30 · ⚪ sin dato")

    with right:
        st.subheader("Alertas detectadas")
        min_sev = st.select_slider("Severidad mínima", ["baja", "media", "alta", "critica"], value="media")
        order = ["baja", "media", "alta", "critica"]
        items = [a for a in state["anomalies"] if order.index(a["severity"]) >= order.index(min_sev)]
        if not items:
            st.success("Sin anomalías con esa severidad.")
        for a in items[:25]:
            with st.expander(f"{SEV_LABEL[a['severity']]} · {a['title'][:90]}"):
                st.write(a["description"])
                st.caption(f"Tipo: `{a['type']}` · Trenes: {', '.join(a['trains'][:8]) or '-'}")
                if st.button("Preguntar a la IA qué hacer", key=f"ask-{a['id']}"):
                    st.session_state.pending_question = (
                        f"Analiza esta anomalía y dime qué procedimiento aplica y qué acciones propones: "
                        f"{a['title']}. {a['description']}"
                    )
                    st.info("Pregunta enviada a la pestaña «Consulta IA».")

    st.subheader("Trenes con retraso")
    delayed = pd.DataFrame([t for t in state["trains"] if (t["delay_min"] or 0) >= 5])
    if delayed.empty:
        st.info("No hay trenes con retraso ≥ 5 min.")
    else:
        st.dataframe(
            delayed.sort_values("delay_min", ascending=False)[
                ["id", "product", "origin", "destination", "delay_min", "next_station", "source"]
            ].rename(
                columns={
                    "id": "Tren",
                    "product": "Producto",
                    "origin": "Origen",
                    "destination": "Destino",
                    "delay_min": "Retraso (min)",
                    "next_station": "Próxima parada",
                    "source": "Fuente",
                }
            ),
            width="stretch",
            hide_index=True,
        )

    st.subheader("Incidencias activas")
    only = st.checkbox("Solo las que afectan a la circulación", value=True)
    inc = [i for i in state["incidents"] if not only or i["level"] != "info" or i["kind"] in ("bus", "delay")]
    if inc:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Fuente": i["source"],
                        "Nivel": i["level"],
                        "Tipo": i["kind"],
                        "Líneas": ", ".join(i["lines"]),
                        "Título": i["title"],
                        "Descripción": i["text"][:300],
                    }
                    for i in inc
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No hay incidencias con ese filtro.")


with tab_panel:
    if auto:
        st.fragment(run_every=60)(render_panel)()
    else:
        render_panel()


# --------------------------------------------------------------- Chat --
def render_answer(res: dict) -> None:
    st.markdown(res["answer"])
    mode = {"llm": "🤖 LLM", "offline": "⚙️ Sin LLM", "blocked": "🛡️ Guardrail"}[res["mode"]]
    meta = f"{mode} · {res['latency_ms']:.0f} ms"
    if res.get("usage", {}).get("input_tokens"):
        u = res["usage"]
        meta += f" · tokens {u['input_tokens']}→{u['output_tokens']} · {u.get('iterations')} pasos"
    st.caption(meta)
    if res.get("note"):
        st.caption(f"ℹ️ {res['note']}")
    if res.get("tool_calls") or res.get("sources"):
        with st.expander("Herramientas y fuentes consultadas"):
            for call in res.get("tool_calls", []):
                st.write(f"{'✅' if call['ok'] else '❌'} `{call['name']}` {call['input']}")
            for src in res.get("sources", []):
                st.markdown(f"**{src['citation']}** — {src['doc_title']}\n\n> {src['text'][:500]}")


with tab_chat:
    st.subheader("Consulta en lenguaje natural")
    st.caption(
        "Pregunta por el estado de la red o por los procedimientos de actuación. "
        "El asistente es de solo consulta: propone, no ejecuta."
    )
    if "messages" not in st.session_state:
        st.session_state.messages = []
    cols = st.columns(4)
    examples = [
        "¿Cómo está la red ahora mismo?",
        "¿Qué trenes AVE llevan más de 15 minutos de retraso?",
        "¿Qué hago si un tren lleva una hora parado en plena vía?",
        "Prioriza las anomalías activas y dime qué hacer",
    ]
    for col, ex in zip(cols, examples, strict=True):
        if col.button(ex, width="stretch"):
            st.session_state.pending_question = ex
    if st.button("📝 Generar informe de situación para el turno"):
        st.session_state.pending_briefing = True

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            if msg["role"] == "assistant" and "raw" in msg:
                render_answer(msg["raw"])
            else:
                st.markdown(msg["content"])

    question = st.chat_input("Escribe tu pregunta...") or st.session_state.pop("pending_question", None)
    if st.session_state.pop("pending_briefing", False):
        with st.chat_message("assistant"), st.spinner("Analizando la red..."):
            try:
                res = api_post("/api/agent/briefing")
                render_answer(res)
                st.session_state.messages.append({"role": "assistant", "content": res["answer"], "raw": res})
            except httpx.HTTPError as exc:
                st.error(f"Error: {exc}")
    if question:
        with st.chat_message("user"):
            st.markdown(question)
        history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages[-6:]]
        st.session_state.messages.append({"role": "user", "content": question})
        with st.chat_message("assistant"), st.spinner("Consultando datos y procedimientos..."):
            try:
                res = api_post("/api/chat", {"question": question, "history": history})
                render_answer(res)
                st.session_state.messages.append({"role": "assistant", "content": res["answer"], "raw": res})
            except httpx.HTTPStatusError as exc:
                st.error(exc.response.json().get("detail", str(exc)))
            except httpx.HTTPError as exc:
                st.error(f"Error: {exc}")


# ------------------------------------------------------ Monitorización --
with tab_mon:
    st.subheader("Monitorización del sistema y del dato")
    try:
        mon = api_get("/api/monitoring", hours=24)
    except httpx.HTTPError as exc:
        st.error(f"Error: {exc}")
        mon = None
    if mon:
        m = mon["metrics"]
        st.markdown("**Sistema**")
        c = st.columns(5)
        c[0].metric("Peticiones HTTP", int(m["http"]["requests"]))
        c[1].metric("Errores 5xx", int(m["http"]["errors_5xx"]))
        c[2].metric("Latencia media API", f"{m['http']['avg_latency_ms'] or 0} ms")
        c[3].metric("Llamadas al LLM", int(sum(m["llm"]["calls"].values())))
        c[4].metric("Latencia media LLM", f"{m['llm']['avg_latency_s'] or 0} s")
        c = st.columns(5)
        tokens = m["llm"]["tokens"]
        c[0].metric("Tokens entrada", int(tokens.get("input_tokens", 0)))
        c[1].metric("Tokens salida", int(tokens.get("output_tokens", 0)))
        c[2].metric("Tokens de caché leídos", int(tokens.get("cache_read_input_tokens", 0)))
        c[3].metric("Bloqueos de guardrails", int(sum(m["llm"]["guardrail_blocks"].values())))
        c[4].metric("Consultas RAG", int(m["llm"]["rag_queries"]))

        g1, g2 = st.columns(2)
        with g1:
            st.markdown("Peticiones por ruta")
            if m["http"]["by_route"]:
                st.bar_chart(pd.Series(m["http"]["by_route"], name="peticiones"))
            st.markdown("Herramientas del agente")
            if m["llm"]["tool_calls"]:
                st.bar_chart(pd.Series(m["llm"]["tool_calls"], name="llamadas"))
        with g2:
            st.markdown("Preguntas por modo / resultado de llamadas al LLM")
            st.json(
                {
                    "preguntas": m["llm"]["questions_by_mode"],
                    "llm": m["llm"]["calls"],
                    "guardrails": m["llm"]["guardrail_blocks"],
                }
            )
            st.markdown("Ingesta y fuentes")
            st.json(
                {
                    "ciclos": m["ingest"]["runs"],
                    "errores_por_fuente": m["ingest"]["source_errors"],
                    "fuente_disponible": m["ingest"]["source_up"],
                    "duración_media_s": m["ingest"]["avg_seconds"],
                }
            )

        st.markdown("**Dato de la red (últimas 24 h)**")
        series = pd.DataFrame(mon["series"])
        if not series.empty:
            series["taken_at"] = pd.to_datetime(series["taken_at"])
            series = series.set_index("taken_at")
            a, b = st.columns(2)
            a.line_chart(
                series[["n_trains", "n_delayed"]].rename(
                    columns={"n_trains": "trenes", "n_delayed": "con retraso"}
                )
            )
            b.line_chart(
                series[["n_incidents", "n_anomalies"]].rename(
                    columns={"n_incidents": "incidencias", "n_anomalies": "anomalías"}
                )
            )
            st.line_chart(series[["mean_delay"]].rename(columns={"mean_delay": "retraso medio (min)"}))
        else:
            st.info("Aún no hay histórico.")
        st.caption("Métricas en formato Prometheus en /metrics; panel completo en Grafana (docker compose).")


# ------------------------------------------------------- Procedimientos --
with tab_kb:
    st.subheader("Base de conocimiento")
    st.caption("Documentos ficticios con fines académicos; no son normativa oficial.")
    try:
        docs = api_get("/api/kb/documents")["documents"]
        st.dataframe(
            pd.DataFrame(docs).rename(
                columns={"doc_id": "Código", "title": "Título", "sections": "Secciones"}
            ),
            hide_index=True,
            width="stretch",
        )
    except httpx.HTTPError as exc:
        st.error(f"Error: {exc}")
    q = st.text_input("Buscar en los procedimientos", placeholder="p. ej. tren detenido más de una hora")
    if q:
        for r in api_get("/api/kb/search", q=q, top_k=5)["results"]:
            with st.expander(f"{r['citation']} — {r['doc_title']} (score {r['score']})"):
                st.markdown(r["text"])
