"""API REST del centro de control.

Arranque: ``uvicorn railcontrol.api.main:app`` (o ``python -m railcontrol``).
"""

from __future__ import annotations

import logging
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from railcontrol import __version__
from railcontrol.agent.guardrails import RateLimiter
from railcontrol.agent.service import AgentService
from railcontrol.agent.tools import RailTools
from railcontrol.config import Settings, configure_logging, get_settings
from railcontrol.data.ingest import IngestionService
from railcontrol.data.models import Severity
from railcontrol.data.store import Store
from railcontrol.monitoring import metrics
from railcontrol.rag.index import KnowledgeBase

log = logging.getLogger(__name__)


class ChatTurn(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)


@dataclass
class Services:
    settings: Settings
    store: Store
    ingestion: IngestionService
    kb: KnowledgeBase
    tools: RailTools
    agent: AgentService
    limiter: RateLimiter


def build_services(settings: Settings, **overrides) -> Services:
    store = overrides.get("store") or Store(settings.db_path)
    ingestion = overrides.get("ingestion") or IngestionService(settings, store)
    kb = overrides.get("kb") or KnowledgeBase.from_directory(settings.kb_dir)
    tools = RailTools(ingestion, kb, settings.rag_top_k)
    agent = overrides.get("agent") or AgentService(settings, tools)
    return Services(
        settings, store, ingestion, kb, tools, agent, RateLimiter(settings.chat_rate_limit_per_min)
    )


def create_app(services: Services | None = None, *, background: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging()
        svc = services or build_services(get_settings())
        app.state.services = svc
        if background:
            svc.ingestion.start_background()
        try:
            yield
        finally:
            svc.ingestion.stop_background()

    app = FastAPI(
        title="RailControl · Centro de control ferroviario asistido por IA",
        version=__version__,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def prometheus_middleware(request: Request, call_next):
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            path = getattr(route, "path", "sin_ruta")
            if path != "/metrics":
                metrics.HTTP_REQUESTS.labels(request.method, path, str(status)).inc()
                metrics.HTTP_LATENCY.labels(path).observe(time.perf_counter() - start)
                if status >= 500:
                    metrics.HTTP_ERRORS.labels(path).inc()

    def svc(request: Request) -> Services:
        return request.app.state.services

    # ------------------------------------------------------------ sistema --
    @app.get("/health")
    def health(s: Services = Depends(svc)) -> dict:
        snap = s.ingestion._snapshot
        return {
            "status": "ok",
            "version": __version__,
            "data_loaded": snap is not None,
            "data_mode": snap.mode if snap else None,
            "data_age_s": round(s.ingestion.data_age_s()) if snap else None,
            "llm_enabled": s.settings.llm_enabled,
            "llm_provider": s.settings.llm_provider if s.settings.llm_enabled else None,
            "llm_model": s.settings.active_llm_model,
        }

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics(s: Services = Depends(svc)) -> PlainTextResponse:
        s.ingestion.data_age_s()  # actualiza el gauge de antigüedad
        return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/api/monitoring")
    def monitoring(hours: int = Query(24, ge=1, le=168), s: Services = Depends(svc)) -> dict:
        s.ingestion.data_age_s()
        return {"metrics": metrics.summary(), "series": s.store.snapshot_series(hours)}

    # --------------------------------------------------------------- datos --
    @app.get("/api/state/summary")
    def summary(s: Services = Depends(svc)) -> dict:
        return s.tools.get_network_summary()

    @app.get("/api/trains")
    def trains(
        min_delay: int | None = Query(None, ge=-30),
        group: str | None = None,
        s: Services = Depends(svc),
    ) -> dict:
        items = s.ingestion.snapshot.trains
        if min_delay is not None:
            items = [t for t in items if (t.delay_min or 0) >= min_delay]
        if group:
            items = [t for t in items if t.group == group]
        return {"count": len(items), "trains": [t.model_dump(mode="json") for t in items]}

    @app.get("/api/trains/{train_id}")
    def train(train_id: str, s: Services = Depends(svc)) -> dict:
        res = s.tools.get_train(train_id)
        if not res["encontrado"]:
            raise HTTPException(404, res["mensaje"])
        return res

    @app.get("/api/incidents")
    def incidents(only_affecting: bool = False, s: Services = Depends(svc)) -> dict:
        items = s.ingestion.snapshot.incidents
        if only_affecting:
            items = [i for i in items if i.level != "info" or i.kind in ("bus", "delay")]
        return {"count": len(items), "incidents": [i.model_dump(mode="json") for i in items]}

    @app.get("/api/anomalies")
    def anomalies(min_severity: Severity = Severity.BAJA, s: Services = Depends(svc)) -> dict:
        items = [a for a in s.ingestion.anomalies if a.severity.rank >= min_severity.rank]
        return {"count": len(items), "anomalies": [a.model_dump(mode="json") for a in items]}

    @app.get("/api/sources")
    def sources(s: Services = Depends(svc)) -> dict:
        snap = s.ingestion.snapshot
        return {
            "mode": snap.mode,
            "taken_at": snap.taken_at,
            "attribution": snap.attribution,
            "sources": [x.model_dump() for x in snap.sources],
        }

    @app.post("/api/ingest", responses={401: {"description": "Token no válido"}})
    async def ingest(
        x_admin_token: str | None = Header(default=None),
        s: Services = Depends(svc),
    ) -> dict:
        expected = s.settings.admin_token
        if expected and not secrets.compare_digest(x_admin_token or "", expected):
            raise HTTPException(401, "Token de administración no válido.")
        # Enfriamiento atómico (candado + último intento) para no superar los
        # límites de uso de las APIs externas; ver IngestionService.try_manual_refresh.
        refreshed = await run_in_threadpool(s.ingestion.try_manual_refresh, s.settings.ingest_cooldown_s)
        snap = s.ingestion.snapshot
        return {
            "refreshed": refreshed,
            "mode": snap.mode,
            "trains": len(snap.trains),
            "incidents": len(snap.incidents),
            "anomalies": len(s.ingestion.anomalies),
        }

    # ------------------------------------------------------------ agente --
    @app.post("/api/chat")
    async def chat(body: ChatRequest, request: Request, s: Services = Depends(svc)) -> dict:
        client_id = request.client.host if request.client else "anon"
        if not s.limiter.allow(client_id):
            raise HTTPException(429, "Demasiadas preguntas; espera un minuto.")
        answer = await run_in_threadpool(s.agent.ask, body.question, [t.model_dump() for t in body.history])
        return answer.to_dict()

    @app.post("/api/agent/briefing")
    async def briefing(request: Request, s: Services = Depends(svc)) -> dict:
        client_id = request.client.host if request.client else "anon"
        if not s.limiter.allow(client_id):
            raise HTTPException(429, "Demasiadas peticiones; espera un minuto.")
        return (await run_in_threadpool(s.agent.briefing)).to_dict()

    # ------------------------------------------------------------- RAG --
    @app.get("/api/kb/documents")
    def kb_documents(s: Services = Depends(svc)) -> dict:
        return {"documents": s.kb.documents}

    @app.get("/api/kb/search")
    def kb_search(
        q: str = Query(..., min_length=2, max_length=500),
        top_k: int = Query(4, ge=1, le=10),
        s: Services = Depends(svc),
    ) -> dict:
        return {"results": [r.to_dict() for r in s.kb.search(q, top_k=top_k)]}

    return app


app = create_app()
