"""End-to-end test against the running compose stack (mosquitto, timescaledb,
dashboard). Skipped unless DASHBOARD_URL is set, e.g.

    docker compose up -d mosquitto timescaledb dashboard
    DASHBOARD_URL=http://localhost:8000 MQTT_HOST=localhost pytest -m integration
"""

import asyncio
import json
import os
import time
import urllib.request
import uuid

import paho.mqtt.client as mqtt
import pytest
import websockets

URL = os.environ.get("DASHBOARD_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not URL, reason="DASHBOARD_URL not set")]


def publish(device, seq, temp):
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    c.connect(os.environ.get("MQTT_HOST", "localhost"), 1883)
    c.loop_start()
    msg = {"device": device, "seq": seq, "ts_ms": seq * 20, "temp_c": temp, "pressure_hpa": 1013.0,
           "humidity_pct": 40.0, "fw_dropped": 0, "gw_rx_ns": time.time_ns()}
    c.publish(f"sensors/{device}/reading", json.dumps(msg), qos=1).wait_for_publish()
    c.loop_stop()
    c.disconnect()


def get(path):
    with urllib.request.urlopen(URL + path, timeout=5) as r:
        return json.load(r)


async def wait_for(ws, pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=end - time.monotonic()))
        if pred(msg):
            return msg
    raise AssertionError("expected message not received")


def test_reading_is_stored_pushed_and_alerts():
    device = f"it-{uuid.uuid4().hex[:8]}"
    ws_url = URL.replace("http", "ws", 1) + "/ws"

    async def scenario():
        async with websockets.connect(ws_url) as ws:
            publish(device, 1, 21.0)
            m = await wait_for(ws, lambda m: m["type"] == "readings" and any(i["device"] == device for i in m["items"]))
            item = next(i for i in m["items"] if i["device"] == device)
            assert item["temp_c"] == 21.0 and item["ingest_ns"] >= item["gw_rx_ns"]

            publish(device, 2, 35.0)
            a = await wait_for(ws, lambda m: m["type"] == "alert" and m["device"] == device)
            assert a["state"] == "raised" and a["rule"] == "temp_c > 30"

    asyncio.run(scenario())
    hist = get(f"/api/history?minutes=5&device={device}")
    assert len(hist) >= 1
    assert any(r["device"] == device and r["state"] == "raised" for r in get("/api/alerts?limit=50"))
