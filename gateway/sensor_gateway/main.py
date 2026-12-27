"""Serial/socket -> MQTT gateway.

Reads framed telemetry from the board (a COM port, /dev/ttyACM0, or a Renode
socket terminal such as socket://renode:3456), checks every CRC, and
publishes each reading as JSON to MQTT.

Topics:
    sensors/<device>/reading   one message per valid frame (QoS 0)
    sensors/<device>/status    gateway counters every few seconds (retained)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import time

import paho.mqtt.client as mqtt
import serial

from .protocol import PKT_TYPE_READING, FrameDecoder, SequenceTracker, decode_reading

log = logging.getLogger("gateway")


def reading_message(device: str, frame, reading, rx_ns: int) -> dict:
    return {
        "device": device,
        "seq": frame.seq,
        "ts_ms": frame.ts_ms,
        "temp_c": reading.temp_c,
        "pressure_hpa": reading.pressure_hpa,
        "humidity_pct": reading.humidity_pct,
        "fw_dropped": reading.fw_dropped,
        # Host wall clock (ns) when the frame's last byte was read. Every
        # container shares one clock, so the backend and the latency probe
        # can subtract this directly.
        "gw_rx_ns": rx_ns,
    }


class Gateway:
    def __init__(self, port: str, baud: int, device: str, mqtt_host: str, mqtt_port: int):
        self.port = port
        self.baud = baud
        self.device = device
        self.decoder = FrameDecoder()
        self.seq = SequenceTracker()
        self.published = 0
        self.unknown_type = 0
        self.bad_payload = 0
        self.running = True
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"gateway-{device}")
        self.client.connect_async(mqtt_host, mqtt_port, keepalive=30)
        self.client.loop_start()

    def stats(self) -> dict:
        s = self.decoder.stats
        return {
            "frames_ok": s.frames_ok,
            "crc_errors": s.crc_errors,
            "len_errors": s.len_errors,
            "bytes_skipped": s.bytes_skipped,
            "seq_lost": self.seq.lost,
            "seq_resets": self.seq.resets,
            "published": self.published,
            "unknown_type": self.unknown_type,
            "bad_payload": self.bad_payload,
            "time_ns": time.time_ns(),
        }

    def handle_chunk(self, chunk: bytes, rx_ns: int) -> None:
        for frame in self.decoder.feed(chunk):
            gap = self.seq.update(frame.seq)
            if gap:
                log.warning("sequence gap: %d frame(s) lost before seq %d", gap, frame.seq)
            if frame.type != PKT_TYPE_READING:
                self.unknown_type += 1
                continue
            try:
                reading = decode_reading(frame.payload)
            except ValueError as exc:
                self.bad_payload += 1
                log.warning("bad reading in frame %d: %s", frame.seq, exc)
                continue
            msg = reading_message(self.device, frame, reading, rx_ns)
            self.client.publish(f"sensors/{self.device}/reading", json.dumps(msg), qos=0)
            self.published += 1

    def run(self) -> None:
        last_status = 0.0
        while self.running:
            try:
                with serial.serial_for_url(self.port, baudrate=self.baud, timeout=0.05) as link:
                    log.info("connected to %s", self.port)
                    while self.running:
                        chunk = link.read(link.in_waiting or 1)
                        if chunk:
                            self.handle_chunk(chunk, time.time_ns())
                        now = time.monotonic()
                        if now - last_status >= 2.0:
                            last_status = now
                            self.client.publish(
                                f"sensors/{self.device}/status", json.dumps(self.stats()), qos=1, retain=True
                            )
            except (serial.SerialException, OSError) as exc:
                log.warning("link error on %s: %s; retrying in 1 s", self.port, exc)
                time.sleep(1.0)
        self.client.publish(f"sensors/{self.device}/status", json.dumps(self.stats()), qos=1, retain=True)
        self.client.loop_stop()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=os.environ.get("GW_PORT", "socket://localhost:3456"),
                    help="serial port or pyserial URL (COM5, /dev/ttyACM0, socket://renode:3456)")
    ap.add_argument("--baud", type=int, default=int(os.environ.get("GW_BAUD", "115200")))
    ap.add_argument("--device", default=os.environ.get("GW_DEVICE", "nucleo-f401re"))
    ap.add_argument("--mqtt-host", default=os.environ.get("MQTT_HOST", "localhost"))
    ap.add_argument("--mqtt-port", type=int, default=int(os.environ.get("MQTT_PORT", "1883")))
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    gw = Gateway(args.port, args.baud, args.device, args.mqtt_host, args.mqtt_port)

    def stop(*_):
        gw.running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    gw.run()


if __name__ == "__main__":
    main()
