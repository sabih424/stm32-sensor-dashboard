import json
from datetime import timezone

import pytest

from dashboard.ingest import ROW_COLUMNS, InvalidMessage, parse_message, parse_status, to_row

GOOD = {"device": "n1", "seq": 5, "ts_ms": 100, "temp_c": 22.5, "pressure_hpa": 1013.25,
        "humidity_pct": 45.0, "fw_dropped": 0, "gw_rx_ns": 1_700_000_000_000_000_000}


def msg(**over):
    return json.dumps({**GOOD, **over}).encode()


def test_valid_message_parses():
    assert parse_message(msg()) == GOOD


def test_extra_fields_are_dropped():
    assert "junk" not in parse_message(msg(junk=1))


@pytest.mark.parametrize("payload", [b"not json", b"[1,2]", b"\xff\xfe", b"[" * 100_000,
                                     b'{"seq": ' + b"9" * 5000 + b"}"])
def test_garbage_rejected(payload):
    with pytest.raises(InvalidMessage):
        parse_message(payload)


@pytest.mark.parametrize("field", list(GOOD))
def test_each_missing_field_rejected(field):
    d = dict(GOOD)
    del d[field]
    with pytest.raises(InvalidMessage):
        parse_message(json.dumps(d))


@pytest.mark.parametrize("over", [
    {"seq": "5"}, {"seq": True}, {"temp_c": "hot"}, {"temp_c": 200.0}, {"humidity_pct": -1},
    {"pressure_hpa": 5000}, {"fw_dropped": -1}, {"temp_c": 10**400}, {"seq": 2**63}, {"ts_ms": 2**63},
    {"fw_dropped": 2**31}, {"gw_rx_ns": 2**63}, {"gw_rx_ns": -1}, {"device": ""}, {"device": "a b"},
    {"device": "<b>n1</b>"}, {"device": "n1\n"}, {"device": "n" * 65},
])
def test_bad_values_rejected(over):
    with pytest.raises(InvalidMessage):
        parse_message(msg(**over))


def test_nan_rejected():
    with pytest.raises(InvalidMessage):
        parse_message(msg().replace(b"22.5", b"NaN"))


def test_row_matches_columns_and_uses_gateway_time():
    row = to_row(GOOD, ingest_ns=42)
    assert len(row) == len(ROW_COLUMNS)
    assert row[0].tzinfo == timezone.utc
    assert row[0].timestamp() == pytest.approx(1_700_000_000.0)
    assert row[-1] == 42


def test_largest_accepted_values_convert_to_a_row():
    big = 2**63 - 1
    row = to_row(parse_message(msg(seq=big, ts_ms=big, gw_rx_ns=big, fw_dropped=2**31 - 1)), ingest_ns=1)
    assert row[0].year == 2262


def test_status_accepts_flat_counters():
    assert parse_status("n1", b'{"crc_errors": 1}') == {"crc_errors": 1}


@pytest.mark.parametrize("device,payload", [
    ("n1", b"no"), ("n1", b"[1]"), ("n1", b'{"a": {}}'), ("n1", b"[" * 4000), ("n1", b'{"a": "' + b"x" * 5000 + b'"}'),
    ("<n1>", b"{}"),
])
def test_status_rejects_anything_else(device, payload):
    with pytest.raises(InvalidMessage):
        parse_status(device, payload)
