"""Smoke test: the firmware, running in Renode, streams valid frames.

Connects to the emulated USART2 socket, decodes frames with the gateway's
decoder and checks CRCs, sequence continuity, the 20 ms sample period on the
board clock, and that a temperature set through Renode comes back out.

    python tools/renode_smoke.py --uart localhost:3456 --renode http://localhost:9999
"""

from __future__ import annotations

import argparse
import socket
import sys
import time
import xmlrpc.client
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gateway"))
from sensor_gateway.protocol import FrameDecoder, decode_reading  # noqa: E402


def read_frames(sock, decoder, seconds):
    frames, end = [], time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            frames += decoder.feed(sock.recv(4096))
        except socket.timeout:
            pass
    return frames


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--uart", default="localhost:3456")
    ap.add_argument("--renode", default="http://localhost:9999")
    args = ap.parse_args()

    dec = FrameDecoder()
    host, port = args.uart.rsplit(":", 1)
    deadline = time.monotonic() + 120
    # Docker's port proxy accepts connections before Renode is listening, so the
    # board counts as up only once its UART has sent something.
    while True:
        sock = None
        try:
            sock = socket.create_connection((host, int(port)), timeout=1)
            data = sock.recv(4096)
            if not data:
                raise ConnectionError("UART socket closed before sending data")
            dec.feed(data)
            break
        except OSError:
            if sock:
                sock.close()
            if time.monotonic() > deadline:
                raise
            time.sleep(1)
    sock.settimeout(0.5)

    renode = xmlrpc.client.ServerProxy(args.renode)
    while True:
        try:
            renode.run_keyword("ExecuteCommand", ["i2c1.bme280 Temperature 27.25"])
            break
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(1)
    renode.run_keyword("ExecuteCommand", ["i2c1.bme280 Humidity 61.5"])
    read_frames(sock, dec, 2)  # let the new value propagate
    frames = read_frames(sock, dec, 5)

    assert len(frames) >= 50, f"only {len(frames)} frames"
    assert dec.stats.crc_errors == 0, dec.stats
    seqs = [f.seq for f in frames]
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs))), "sequence gap"
    periods = {b.ts_ms - a.ts_ms for a, b in zip(frames, frames[1:])}
    assert periods == {20}, f"board sample periods {periods}"
    r = decode_reading(frames[-1].payload)
    assert abs(r.temp_c - 27.25) < 0.02, r
    # Renode's humidity encoder uses fixed placeholder calibration, so the
    # round trip is approximate (45 -> 45.07 %RH, 61.5 -> 61.85 %RH).
    assert abs(r.humidity_pct - 61.5) < 0.5, r
    assert r.fw_dropped == 0, r
    print(f"ok: {len(frames)} frames, CRC errors 0, period 20 ms, T={r.temp_c} C, RH={r.humidity_pct} %")
    return 0


if __name__ == "__main__":
    sys.exit(main())
