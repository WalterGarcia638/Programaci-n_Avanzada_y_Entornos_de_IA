"""Agente determinista sin LLM.

Se usa cuando no hay credenciales de Anthropic o el LLM no está disponible.
Interpreta la intención con reglas, llama a las mismas herramientas que el
agente con LLM y redacta la respuesta con plantillas. Permite que la
aplicación funcione siempre (y que los tests no dependan de una API externa).
"""

from __future__ import annotations

import re

from railcontrol.agent.guardrails import OUT_OF_SCOPE_MESSAGE, _norm, is_in_domain
from railcontrol.agent.tools import RailTools, ToolContext

_SEV_ICON = {"critica": "🔴", "alta": "🟠", "media": "🟡", "baja": "🔵"}


class OfflineAgent:
    def __init__(self, tools: RailTools) -> None:
        self.tools = tools

    def run(self, question: str) -> tuple[str, ToolContext]:
        ctx = ToolContext()
        q = _norm(question)
        parts: list[str] = []

        train_match = re.search(r"\b(?:tren\s*(?:n(?:um|º|o)?\.?\s*)?)?(\d{4,5})\b", q)
        wants_procedure = re.search(
            r"protocolo|procedimiento|que (hago|hacer|debo)|como (actuar|actuo|proceder|gestionar)|"
            r"actuacion|que se hace|normativa|escal",
            q,
        )
        wants_delays = re.search(r"retras|puntual|demora|tarde", q)
        wants_incidents = re.search(r"incidenc|aviso|obra|interrump|corte|cortad", q)
        wants_anomalies = re.search(r"anomal|alerta|prioriz|grave|critic|urgente|problema", q)
        wants_summary = re.search(r"resumen|estado|situacion|como (esta|va)|general|panorama", q)

        if train_match:
            parts.append(self._train(train_match.group(1), ctx))
        if wants_delays:
            parts.append(self._delays(q, ctx))
        if wants_incidents:
            parts.append(self._incidents(q, ctx))
        if wants_anomalies:
            parts.append(self._anomalies(ctx))
        if wants_summary or (not parts and not wants_procedure and is_in_domain(question)):
            parts.insert(0, self._summary(ctx))
        if wants_procedure or (wants_anomalies and not wants_procedure):
            # "¿Qué hago...?" pide pasos: se orienta la búsqueda a las secciones de actuación.
            asks_action = re.search(r"que (hago|hacer|debo)|como (actuar|actuo|proceder)", q)
            query = f"{question} actuación inmediata pasos" if asks_action else question
            parts.append(self._procedures(query, ctx))

        if not parts:
            return OUT_OF_SCOPE_MESSAGE, ctx
        header = "_Modo sin LLM: respuesta generada con reglas a partir de los datos y procedimientos._"
        return header + "\n\n" + "\n\n".join(p for p in parts if p), ctx

    def briefing(self) -> tuple[str, ToolContext]:
        ctx = ToolContext()
        parts = [self._summary(ctx), self._anomalies(ctx, min_severity="media", limit=8)]
        top = self.tools.list_anomalies(min_severity="alta", limit=3, ctx=ctx)["anomalias"]
        seen: set[str] = set()
        for a in top:
            if a["procedure_query"] and a["procedure_query"] not in seen:
                seen.add(a["procedure_query"])
                parts.append(
                    f"**Procedimiento para:** {a['title']}\n"
                    + self._procedures(a["procedure_query"], ctx, top_k=2)
                )
        return "## Informe de situación\n\n" + "\n\n".join(parts), ctx

    # ---------------------------------------------------------- bloques --
    def _summary(self, ctx: ToolContext) -> str:
        s = self.tools.get_network_summary(ctx=ctx)
        ctx.calls.append({"name": "get_network_summary", "input": {}, "ok": True})
        groups = ", ".join(f"{k}: {v}" for k, v in s["trenes_por_grupo"].items())
        sev = ", ".join(f"{k}: {v}" for k, v in s["anomalias_por_severidad"].items()) or "ninguna"
        mode = "⚠️ **datos de muestra (no actuales)**" if s["modo_datos"] == "sample" else "tiempo real"
        return (
            f"**Estado de la red** ({mode}, {s['instante']}):\n"
            f"- Trenes en circulación: **{s['trenes_total']}** ({groups})\n"
            f"- Con retraso ≥5 min: **{s['trenes_con_retraso_5min']}** · ≥15 min: "
            f"**{s['trenes_con_retraso_15min']}** · retraso medio {s['retraso_medio_min']} min, "
            f"p90 {s['retraso_p90_min']} min\n"
            f"- Incidencias activas: **{s['incidencias_activas']}**\n"
            f"- Anomalías detectadas: {sev}"
        )

    def _delays(self, q: str, ctx: ToolContext) -> str:
        m = re.search(r"(\d{1,3})\s*min", q)
        min_delay = int(m.group(1)) if m else 15
        product = next(
            (
                p
                for p in (
                    "avlo",
                    "avant",
                    "ave",
                    "alvia",
                    "euromed",
                    "intercity",
                    "cercanias",
                    "regional",
                    "media distancia",
                )
                if re.search(rf"\b{p}\b", q)
            ),
            None,
        )
        if product == "cercanias":
            product = "cercanías"
        res = self.tools.list_delayed_trains(min_delay=min_delay, product=product, limit=10, ctx=ctx)
        ctx.calls.append({"name": "list_delayed_trains", "input": {"min_delay": min_delay}, "ok": True})
        if not res["trenes"]:
            return (
                f"No hay trenes con retraso ≥ {min_delay} min" + (f" de {product}" if product else "") + "."
            )
        rows = "\n".join(
            f"| {t['product']} {t['id']} | {t['origin'] or '?'} → {t['destination'] or '?'} | "
            f"**{t['delay_min']}** | {t['next_station'] or '-'} |"
            for t in res["trenes"]
        )
        return (
            f"**Trenes con retraso ≥ {min_delay} min** ({res['total']} en total):\n\n"
            "| Tren | Recorrido | Retraso (min) | Próxima parada |\n|---|---|---|---|\n" + rows
        )

    def _incidents(self, q: str, ctx: ToolContext) -> str:
        line = re.search(r"\b([cr]\d{1,2}[a-z]?)\b", q)
        res = self.tools.list_incidents(
            line=line.group(1) if line else None, only_affecting=not line, limit=8, ctx=ctx
        )
        ctx.calls.append({"name": "list_incidents", "input": {}, "ok": True})
        if not res["incidencias"]:
            return "No hay incidencias activas que coincidan."
        rows = "\n".join(
            f"- **{i['titulo']}** ({i['fuente']}, {i['nivel']}"
            + (f", líneas {', '.join(i['lineas'])}" if i["lineas"] else "")
            + f"): {i['texto'][:220]}"
            for i in res["incidencias"]
        )
        return f"**Incidencias activas** ({res['total']}):\n{rows}"

    def _anomalies(self, ctx: ToolContext, min_severity: str = "media", limit: int = 6) -> str:
        res = self.tools.list_anomalies(min_severity=min_severity, limit=limit, ctx=ctx)
        ctx.calls.append({"name": "list_anomalies", "input": {"min_severity": min_severity}, "ok": True})
        if not res["anomalias"]:
            return "No se han detectado anomalías relevantes."
        rows = "\n".join(
            f"{i}. {_SEV_ICON.get(a['severity'], '')} **{a['title']}** — {a['description'][:220]}"
            for i, a in enumerate(res["anomalias"], 1)
        )
        return f"**Anomalías prioritarias** ({res['total']} con severidad ≥ {min_severity}):\n{rows}"

    def _procedures(self, query: str, ctx: ToolContext, top_k: int = 3) -> str:
        res = self.tools.search_procedures(query=query, top_k=top_k, ctx=ctx)
        ctx.calls.append({"name": "search_procedures", "input": {"query": query}, "ok": True})
        if not res["resultados"]:
            return "No he encontrado procedimientos aplicables en la base de conocimiento."
        blocks = []
        for r in res["resultados"]:
            text = r["texto"].strip()
            blocks.append(f"> {r['cita']}\n> " + text[:700].replace("\n", "\n> "))
        return "**Procedimiento aplicable:**\n\n" + "\n\n".join(blocks)

    def _train(self, train_id: str, ctx: ToolContext) -> str:
        res = self.tools.get_train(train_id, ctx=ctx)
        ctx.calls.append({"name": "get_train", "input": {"train_id": train_id}, "ok": True})
        if not res["encontrado"]:
            return res["mensaje"]
        t = res["tren"]
        text = (
            f"**{t['product']} {t['id']}**: {t['origin'] or '?'} → {t['destination'] or '?'}. "
            f"Retraso: **{t['delay_min'] if t['delay_min'] is not None else 'desconocido'} min**. "
            f"Próxima parada: {t['next_station'] or 'desconocida'}. "
            f"Velocidad: {t['speed_kmh'] if t['speed_kmh'] is not None else '?'} km/h."
        )
        if res["anomalias"]:
            text += "\n" + "\n".join(
                f"- {_SEV_ICON.get(a['severity'], '')} {a['title']}" for a in res["anomalias"]
            )
        return text
