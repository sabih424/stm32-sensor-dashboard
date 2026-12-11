"""Validation of gateway messages and conversion to database rows."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone

REQUIRED = {
    "device": str,
    "seq": int,
    "ts_ms": int,
    "temp_c": (int, float),
    "pressure_hpa": (int, float),
    "humidity_pct": (int, float),
    "fw_dropped": int,
    "gw_rx_ns": int,
}

# Physically possible BME280 output ranges (datasheet section 1). Anything
# outside is a decoding bug, not weather, so it is rejected.
LIMITS = {
    "temp_c": (-40.0, 85.0),
    "pressure_hpa": (300.0, 1100.0),
    "humidity_pct": (0.0, 100.0),
}

ROW_COLUMNS = (
    "time", "device", "seq", "board_ts_ms", "temp_c", "pressure_hpa",
    "humidity_pct", "fw_dropped", "gw_rx_ns", "ingest_ns",
)


class InvalidMessage(ValueError):
    pass


def parse_message(payload: bytes | str) -> dict:
    try:
        msg = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise InvalidMessage(f"not JSON: {exc}") from exc
    if not isinstance(msg, dict):
        raise InvalidMessage("message must be a JSON object")
    for key, typ in REQUIRED.items():
        if key not in msg:
            raise InvalidMessage(f"missing field {key!r}")
        val = msg[key]
        if isinstance(val, bool) or not isinstance(val, typ):
            raise InvalidMessage(f"field {key!r} has wrong type {type(val).__name__}")
    for key, (lo, hi) in LIMITS.items():
        val = float(msg[key])
        if not math.isfinite(val) or not lo <= val <= hi:
            raise InvalidMessage(f"{key}={val} outside sensor range [{lo}, {hi}]")
    if msg["seq"] < 0 or msg["ts_ms"] < 0 or msg["fw_dropped"] < 0:
        raise InvalidMessage("counters must be non-negative")
    return {k: msg[k] for k in REQUIRED}


def to_row(msg: dict, ingest_ns: int) -> tuple:
    return (
        datetime.fromtimestamp(msg["gw_rx_ns"] / 1e9, tz=timezone.utc),
        msg["device"],
        msg["seq"],
        msg["ts_ms"],
        float(msg["temp_c"]),
        float(msg["pressure_hpa"]),
        float(msg["humidity_pct"]),
        msg["fw_dropped"],
        msg["gw_rx_ns"],
        ingest_ns,
    )
