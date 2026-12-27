"""Validation of gateway messages and conversion to database rows."""

from __future__ import annotations

import json
import re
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

# What the database columns hold (BIGINT and INTEGER in schema.sql).
MAX_COUNTER = {"seq": 2**63 - 1, "ts_ms": 2**63 - 1, "gw_rx_ns": 2**63 - 1, "fw_dropped": 2**31 - 1}

DEVICE_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")

ROW_COLUMNS = (
    "time", "device", "seq", "board_ts_ms", "temp_c", "pressure_hpa",
    "humidity_pct", "fw_dropped", "gw_rx_ns", "ingest_ns",
)


class InvalidMessage(ValueError):
    pass


def parse_message(payload: bytes | str) -> dict:
    try:
        msg = json.loads(payload)
    except (ValueError, RecursionError) as exc:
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
        if not lo <= msg[key] <= hi:  # false for NaN too
            raise InvalidMessage(f"{key}={msg[key]!r:.40} outside sensor range [{lo}, {hi}]")
    for key, hi in MAX_COUNTER.items():
        if not 0 <= msg[key] <= hi:
            raise InvalidMessage(f"{key} outside [0, {hi}]")
    if not DEVICE_NAME.fullmatch(msg["device"]):
        raise InvalidMessage("device name must be 1-64 letters, digits, dots, dashes or underscores")
    return {k: msg[k] for k in REQUIRED}


def parse_status(device: str, payload: bytes | str) -> dict:
    """Gateway counters: a small, flat JSON object."""
    if not DEVICE_NAME.fullmatch(device):
        raise InvalidMessage("bad device name")
    if len(payload) > 4096:
        raise InvalidMessage("status message too long")
    try:
        msg = json.loads(payload)
    except (ValueError, RecursionError) as exc:
        raise InvalidMessage(f"not JSON: {exc}") from exc
    if not isinstance(msg, dict) or any(isinstance(v, (dict, list)) for v in msg.values()):
        raise InvalidMessage("status must be a flat JSON object")
    return msg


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
