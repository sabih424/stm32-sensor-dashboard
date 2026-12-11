"""Measure sample rate, end-to-end latency and packet loss of the live stack.

Connects to the dashboard WebSocket like a browser would and records every
reading it receives for --seconds. A reading only reaches the WebSocket after
it has crossed UART -> gateway (CRC check) -> MQTT -> backend -> TimescaleDB
commit, so:

  * end-to-end latency = time the WebSocket client receives the reading
    minus gw_rx_ns (the gateway's clock when it read the frame's last byte).
    Both clocks are the same host clock (all containers share it).
  * packet loss = sequence numbers the board sent in the window that never
    arrived, as a share of all it sent (first..last seq seen).
  * sample rate = frames / board-clock seconds, from the board's own ts_ms.

Raw per-reading data and a summary are written to --out as JSON.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import websockets


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile (no interpolation): a value that was observed."""
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(-(-q * len(s) // 1)) - 1))
    return s[k]


async def collect(url: str, seconds: float) -> list[dict]:
    rows: list[dict] = []
    async with websockets.connect(url, max_size=None) as ws:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=left)
            except asyncio.TimeoutError:
                break
            recv_ns = time.time_ns()
            msg = json.loads(raw)
            if msg.get("type") != "readings":
                continue
            for m in msg["items"]:
                rows.append({
                    "device": m["device"], "seq": m["seq"], "ts_ms": m["ts_ms"],
                    "fw_dropped": m["fw_dropped"], "gw_rx_ns": m["gw_rx_ns"],
                    "ingest_ns": m["ingest_ns"], "recv_ns": recv_ns,
                })
    return rows


def only_device(rows: list[dict], device: str | None) -> tuple[str, list[dict], int]:
    """Keep one device's readings (default: the one with the most readings)."""
    if not rows:
        raise SystemExit("no readings received; is the stack running?")
    device = device or Counter(r["device"] for r in rows).most_common(1)[0][0]
    kept = [r for r in rows if r["device"] == device]
    return device, kept, len(rows) - len(kept)


def summarize(rows: list[dict], wall_s: float) -> dict:
    if len(rows) < 2:
        raise SystemExit(f"only {len(rows)} readings received; is the stack running?")
    seqs = sorted({r["seq"] for r in rows})
    expected = seqs[-1] - seqs[0] + 1
    received = len(seqs)
    dup = len(rows) - received
    e2e = [(r["recv_ns"] - r["gw_rx_ns"]) / 1e6 for r in rows]
    db = [(r["ingest_ns"] - r["gw_rx_ns"]) / 1e6 for r in rows]
    by_seq = sorted(rows, key=lambda r: r["seq"])
    board_span_ms = by_seq[-1]["ts_ms"] - by_seq[0]["ts_ms"]
    gaps = [b["ts_ms"] - a["ts_ms"] for a, b in zip(by_seq, by_seq[1:]) if b["seq"] == a["seq"] + 1]
    host_span_s = (max(r["gw_rx_ns"] for r in rows) - min(r["gw_rx_ns"] for r in rows)) / 1e9

    def stats(xs):
        return {"n": len(xs), "p50": percentile(xs, 0.50), "p95": percentile(xs, 0.95),
                "p99": percentile(xs, 0.99), "max": max(xs), "mean": statistics.fmean(xs)}

    return {
        "measured_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "wall_seconds": round(wall_s, 1),
        "device": rows[0]["device"],
        "frames_received": received,
        "duplicates": dup,
        "seq_first": seqs[0],
        "seq_last": seqs[-1],
        "frames_expected": expected,
        "frames_lost": expected - received,
        "loss_pct": 100.0 * (expected - received) / expected,
        "fw_dropped_start": by_seq[0]["fw_dropped"],
        "fw_dropped_end": by_seq[-1]["fw_dropped"],
        "board_clock_seconds": board_span_ms / 1000.0,
        "sample_rate_board_hz": (by_seq[-1]["seq"] - by_seq[0]["seq"]) / (board_span_ms / 1000.0),
        "sample_interval_ms": {"mean": statistics.fmean(gaps), "min": min(gaps), "max": max(gaps),
                               "stdev": statistics.pstdev(gaps)},
        "host_clock_seconds": host_span_s,
        "throughput_host_fps": (received - 1) / host_span_s if host_span_s else None,
        "latency_e2e_ms": stats(e2e),
        "latency_gateway_to_db_commit_ms": stats(db),
    }


def fetch_json(url: str):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.load(r)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="ws://localhost:8000/ws")
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--seconds", type=float, default=600)
    ap.add_argument("--out", default="results")
    ap.add_argument("--device", help="device to measure (default: the one with most readings)")
    ap.add_argument("--from-raw", help="recompute the summary from a saved readings-*.jsonl; "
                    "gateway counters are copied from the matching measurement-*.json")
    args = ap.parse_args()

    if args.from_raw:
        raw = Path(args.from_raw)
        rows = [json.loads(line) for line in raw.read_text().splitlines() if line.strip()]
        stamp = raw.stem.removeprefix("readings-")
        orig_path = raw.parent.parent / f"measurement-{stamp}.json"
        orig = json.loads(orig_path.read_text())
        device, rows, excluded = only_device(rows, args.device)
        summary = summarize(rows, orig["wall_seconds"])
        summary["measured_at_utc"] = orig["measured_at_utc"]
        summary["other_device_rows_excluded"] = excluded
        for k in ("gateway_counters_delta", "backend_rejected_delta"):
            summary[k] = orig[k]
        summary["recomputed_from_raw"] = raw.name
        orig_path.write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary, indent=2))
        return

    before = fetch_json(f"{args.api}/api/status")
    t0 = time.monotonic()
    rows = asyncio.run(collect(args.url, args.seconds))
    wall = time.monotonic() - t0
    after = fetch_json(f"{args.api}/api/status")

    raw_rows = rows
    device, rows, excluded = only_device(rows, args.device)
    summary = summarize(rows, wall)
    summary["other_device_rows_excluded"] = excluded
    gw_b = before["gateways"].get(device, {})
    gw_a = after["gateways"].get(device, {})
    summary["gateway_counters_delta"] = {k: gw_a.get(k, 0) - gw_b.get(k, 0)
                                         for k in ("frames_ok", "crc_errors", "len_errors", "seq_lost", "bytes_skipped")}
    summary["backend_rejected_delta"] = after["rejected"] - before["rejected"]

    out = Path(args.out)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (out / f"measurement-{stamp}.json").write_text(json.dumps(summary, indent=2))
    with open(out / "raw" / f"readings-{stamp}.jsonl", "w") as f:
        for r in raw_rows:
            f.write(json.dumps(r) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
