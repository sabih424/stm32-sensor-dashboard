"""Drive the emulated BME280 so the dashboard has something to show.

Temperature follows a slow sine around 22 C; once per cycle it rises past
the 30 C alert limit and comes back, so an alert is raised and then cleared.
Humidity drifts the other way. Commands go to Renode through its Robot
Framework remote server (XML-RPC), started with --robot-server-port 9999.
"""

from __future__ import annotations

import argparse
import math
import time
import xmlrpc.client


def profile(t: float, period: float) -> tuple[float, float]:
    phase = (t % period) / period
    temp = 22.0 + 3.0 * math.sin(2 * math.pi * phase)
    if 0.70 <= phase < 0.80:  # heat event: peaks near 34 C (sine trough is 19 C)
        temp += 15.0 * math.sin(math.pi * (phase - 0.70) / 0.10)
    hum = 45.0 - 6.0 * math.sin(2 * math.pi * phase)
    return round(temp, 2), round(hum, 2)


class Renode:
    def __init__(self, url: str):
        self.proxy = xmlrpc.client.ServerProxy(url)

    def execute(self, command: str) -> str:
        result = self.proxy.run_keyword("ExecuteCommand", [command])
        if result.get("status") != "PASS":
            raise RuntimeError(f"{command!r} failed: {result}")
        return result.get("return", "")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--renode", default="http://localhost:9999")
    ap.add_argument("--period", type=float, default=120.0, help="seconds per cycle")
    ap.add_argument("--step", type=float, default=0.5, help="seconds between updates")
    args = ap.parse_args()

    renode = Renode(args.renode)
    for _ in range(60):
        try:
            renode.execute("i2c1.bme280 Temperature")
            break
        except (OSError, xmlrpc.client.Error):
            time.sleep(1)
    t0 = time.monotonic()
    while True:
        temp, hum = profile(time.monotonic() - t0, args.period)
        renode.execute(f"i2c1.bme280 Temperature {temp:.2f}")
        renode.execute(f"i2c1.bme280 Humidity {hum:.2f}")
        time.sleep(args.step)


if __name__ == "__main__":
    main()
