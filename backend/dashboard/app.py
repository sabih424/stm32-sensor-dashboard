"""MQTT -> TimescaleDB ingest, threshold alerts and a live WebSocket dashboard.

    MQTT sensors/+/reading --> queue --> batch COPY into `readings`
                                     +-> alert engine -> `alerts`
                                     +-> WebSocket push to every open dashboard
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiomqtt
import asyncpg
from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from .alerts import AlertEngine, rules_from_json
from .ingest import ROW_COLUMNS, InvalidMessage, parse_message, parse_status, to_row

log = logging.getLogger("dashboard")
HERE = Path(__file__).parent
STATIC = HERE / "static"
MAX_BATCH = 500
MAX_GATEWAYS = 100


class Hub:
    """Fan-out of JSON messages to connected WebSocket clients."""

    def __init__(self):
        self.clients: set[WebSocket] = set()

    async def broadcast(self, message: dict) -> None:
        text = json.dumps(message)
        dead = []
        for ws in list(self.clients):
            try:
                await asyncio.wait_for(ws.send_text(text), timeout=1.0)
            except Exception:  # slow or closed client: drop it, never block ingest
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


class State:
    def __init__(self):
        self.pool: asyncpg.Pool | None = None
        self.queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=10000)
        self.hub = Hub()
        self.alerts = AlertEngine(rules_from_json(os.environ.get("ALERT_RULES")))
        self.gateway_status: dict[str, dict] = {}
        self.rejected = 0
        self.ingested = 0
        self.queue_full = 0


async def connect_db(dsn: str) -> asyncpg.Pool:
    for attempt in range(60):
        try:
            pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
            async with pool.acquire() as con:
                await con.execute((HERE / "schema.sql").read_text())
            return pool
        except (OSError, asyncpg.PostgresError) as exc:
            log.info("waiting for database (%s), attempt %d", exc, attempt + 1)
            await asyncio.sleep(1.0)
    raise RuntimeError("database not reachable")


async def mqtt_loop(state: State, host: str, port: int) -> None:
    while True:
        try:
            async with aiomqtt.Client(host, port, identifier="dashboard-ingest") as client:
                await client.subscribe("sensors/+/reading")
                await client.subscribe("sensors/+/status")
                log.info("subscribed to MQTT at %s:%d", host, port)
                async for message in client.messages:
                    topic = str(message.topic)
                    if topic.endswith("/status"):
                        device = topic.split("/")[1]
                        with contextlib.suppress(InvalidMessage):
                            status = parse_status(device, message.payload)
                            if device in state.gateway_status or len(state.gateway_status) < MAX_GATEWAYS:
                                state.gateway_status[device] = status
                        continue
                    try:
                        msg = parse_message(message.payload)
                    except InvalidMessage as exc:
                        state.rejected += 1
                        log.warning("rejected message on %s: %s", topic, exc)
                        continue
                    try:
                        state.queue.put_nowait(msg)
                    except asyncio.QueueFull:
                        state.queue_full += 1
        except aiomqtt.MqttError as exc:
            log.warning("MQTT error (%s); reconnecting in 1 s", exc)
            await asyncio.sleep(1.0)


async def writer_loop(state: State) -> None:
    while True:
        batch = [await state.queue.get()]
        while len(batch) < MAX_BATCH and not state.queue.empty():
            batch.append(state.queue.get_nowait())
        ingest_ns = time.time_ns()
        rows = [to_row(m, ingest_ns) for m in batch]
        events = [e for m in batch for e in state.alerts.evaluate(m["device"], m)]
        try:
            async with state.pool.acquire() as con, con.transaction():
                await con.copy_records_to_table("readings", records=rows, columns=ROW_COLUMNS)
                if events:
                    await con.executemany(
                        "INSERT INTO alerts (device, rule, severity, state, value) VALUES ($1,$2,$3,$4,$5)",
                        [(e.device, e.rule.name, e.rule.severity, e.state, e.value) for e in events],
                    )
        except (OSError, asyncpg.PostgresError) as exc:
            log.error("dropping batch of %d after DB error: %s", len(batch), exc)
            continue
        state.ingested += len(batch)
        # Pushed only after the commit, so a reading on screen is a stored reading.
        for m in batch:
            m["ingest_ns"] = ingest_ns
        await state.hub.broadcast({"type": "readings", "items": batch})
        for e in events:
            await state.hub.broadcast({"type": "alert", **e.to_dict()})


def create_app(start_background: bool = True) -> FastAPI:
    state = State()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = []
        if start_background:
            state.pool = await connect_db(os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@localhost/sensors"))
            tasks = [
                asyncio.create_task(mqtt_loop(state, os.environ.get("MQTT_HOST", "localhost"),
                                              int(os.environ.get("MQTT_PORT", "1883")))),
                asyncio.create_task(writer_loop(state)),
            ]
        yield
        for t in tasks:
            t.cancel()
        if state.pool:
            await state.pool.close()

    app = FastAPI(title="Sensor dashboard", lifespan=lifespan)
    app.state.s = state

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/api/status")
    async def status():
        return {
            "ingested": state.ingested,
            "rejected": state.rejected,
            "queue_full": state.queue_full,
            "queue_depth": state.queue.qsize(),
            "ws_clients": len(state.hub.clients),
            "gateways": state.gateway_status,
            "rules": [r.name for r in state.alerts.rules],
            "active_alerts": [{"device": d, "rule": r.name, "severity": r.severity}
                              for d, r in state.alerts.active()],
        }

    @app.get("/api/history")
    async def history(minutes: int = Query(10, ge=1, le=1440), device: str | None = None):
        q = """
            SELECT time_bucket('1 second', time) AS t, device,
                   avg(temp_c) AS temp_c, avg(humidity_pct) AS humidity_pct,
                   avg(pressure_hpa) AS pressure_hpa
            FROM readings
            WHERE time > now() - make_interval(mins => $1) AND ($2::text IS NULL OR device = $2)
            GROUP BY t, device ORDER BY t
        """
        async with state.pool.acquire() as con:
            rows = await con.fetch(q, minutes, device)
        return [{"t": r["t"].timestamp(), "device": r["device"], "temp_c": r["temp_c"],
                 "humidity_pct": r["humidity_pct"], "pressure_hpa": r["pressure_hpa"]} for r in rows]

    @app.get("/api/alerts")
    async def alerts(limit: int = Query(50, ge=1, le=500)):
        async with state.pool.acquire() as con:
            rows = await con.fetch("SELECT * FROM alerts ORDER BY time DESC LIMIT $1", limit)
        return [{**dict(r), "time": r["time"].timestamp()} for r in rows]

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        # Browsers let any page open a WebSocket here, so accept only our own.
        origin = websocket.headers.get("origin")
        if origin and urlsplit(origin).netloc != websocket.headers.get("host"):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        state.hub.clients.add(websocket)
        try:
            while True:
                await websocket.receive_text()  # keepalive; clients send nothing else
        except WebSocketDisconnect:
            pass
        finally:
            state.hub.clients.discard(websocket)

    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
app = create_app(start_background=os.environ.get("DASHBOARD_NO_BACKGROUND") != "1")
