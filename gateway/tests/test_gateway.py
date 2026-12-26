import json

import pytest

from sensor_gateway import main as gw_main
from sensor_gateway.protocol import PKT_TYPE_READING, Reading, encode_frame, encode_reading


class FakeClient:
    def __init__(self, *a, **k):
        self.published = []

    def connect_async(self, *a, **k):
        pass

    def loop_start(self):
        pass

    def loop_stop(self):
        pass

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, json.loads(payload)))


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(gw_main.mqtt, "Client", FakeClient)
    return gw_main.Gateway("loop://", 115200, "dev1", "localhost", 1883)


def frame(seq, temp=21.0, dropped=0):
    return encode_frame(PKT_TYPE_READING, seq, seq * 20, encode_reading(Reading(temp, 1000.0, 50.0, dropped)))


def test_publishes_one_json_message_per_valid_frame(gateway):
    gateway.handle_chunk(frame(0) + frame(1, temp=-3.5), rx_ns=123)
    topics = [t for t, _ in gateway.client.published]
    assert topics == ["sensors/dev1/reading"] * 2
    msg = gateway.client.published[1][1]
    assert msg["seq"] == 1
    assert msg["ts_ms"] == 20
    assert msg["temp_c"] == pytest.approx(-3.5)
    assert msg["pressure_hpa"] == pytest.approx(1000.0)
    assert msg["gw_rx_ns"] == 123
    assert msg["device"] == "dev1"


def test_bad_crc_is_not_published_and_counted(gateway):
    bad = bytearray(frame(0))
    bad[-1] ^= 0xFF
    gateway.handle_chunk(bytes(bad) + frame(1), rx_ns=0)
    assert [m["seq"] for _, m in gateway.client.published] == [1]
    s = gateway.stats()
    assert s["crc_errors"] == 1
    assert s["published"] == 1


def test_sequence_gap_counted_as_link_loss(gateway):
    gateway.handle_chunk(frame(0) + frame(1) + frame(4), rx_ns=0)
    assert gateway.stats()["seq_lost"] == 2


def test_firmware_dropped_counter_is_forwarded(gateway):
    gateway.handle_chunk(frame(0, dropped=7), rx_ns=0)
    assert gateway.client.published[0][1]["fw_dropped"] == 7


def test_unknown_frame_type_is_not_published(gateway):
    gateway.handle_chunk(encode_frame(0x7F, 0, 0, b"\x01\x02"), rx_ns=0)
    assert gateway.client.published == []
    assert gateway.stats()["unknown_type"] == 1


def test_frame_split_across_reads(gateway):
    f = frame(5)
    gateway.handle_chunk(f[:10], rx_ns=1)
    assert gateway.client.published == []
    gateway.handle_chunk(f[10:], rx_ns=2)
    assert gateway.client.published[0][1]["gw_rx_ns"] == 2


def test_wrong_size_reading_is_counted_and_skipped(gateway):
    gateway.handle_chunk(encode_frame(PKT_TYPE_READING, 0, 0, b"\x01") + frame(1), rx_ns=0)
    assert [m["seq"] for _, m in gateway.client.published] == [1]
    assert gateway.stats()["bad_payload"] == 1
