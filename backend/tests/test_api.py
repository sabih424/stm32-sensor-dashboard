import asyncio
import os

import pytest

os.environ["DASHBOARD_NO_BACKGROUND"] = "1"

from fastapi import WebSocketDisconnect  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from dashboard.app import Hub, create_app  # noqa: E402


def test_index_and_health():
    with TestClient(create_app(start_background=False)) as c:
        assert c.get("/healthz").json() == {"ok": True}
        r = c.get("/")
        assert r.status_code == 200 and "BME280" in r.text


def test_status_lists_rules_and_counters():
    with TestClient(create_app(start_background=False)) as c:
        s = c.get("/api/status").json()
        assert "temp_c > 30" in s["rules"]
        assert s["ingested"] == 0 and s["active_alerts"] == []


def test_websocket_receives_broadcast():
    app = create_app(start_background=False)
    with TestClient(app) as c, c.websocket_connect("/ws") as ws:
        hub = app.state.s.hub
        assert len(hub.clients) == 1
        c.portal.call(hub.broadcast, {"type": "readings", "items": [{"seq": 1}]})
        assert ws.receive_json() == {"type": "readings", "items": [{"seq": 1}]}


def test_websocket_refuses_other_origins():
    with TestClient(create_app(start_background=False)) as c:
        with c.websocket_connect("/ws", headers={"origin": "http://testserver"}):
            pass
        with pytest.raises(WebSocketDisconnect), c.websocket_connect("/ws", headers={"origin": "http://other.example"}):
            pass


def test_hub_drops_failing_client():
    class Broken:
        async def send_text(self, _):
            raise RuntimeError("gone")

    class Ok:
        def __init__(self):
            self.got = []

        async def send_text(self, t):
            self.got.append(t)

    hub, ok = Hub(), Ok()
    hub.clients = {Broken(), ok}
    asyncio.run(hub.broadcast({"x": 1}))
    assert hub.clients == {ok} and ok.got == ['{"x": 1}']
