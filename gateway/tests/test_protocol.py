import random
import struct

import pytest

from sensor_gateway.protocol import (
    PKT_TYPE_READING,
    READING_FMT,
    FrameDecoder,
    Reading,
    SequenceTracker,
    crc16_ccitt,
    decode_reading,
    encode_frame,
    encode_reading,
)

# Same bytes as GOLDEN in firmware/test/test_main.c, which the C encoder must
# reproduce exactly. Keeps the two implementations in lock-step.
GOLDEN = bytes.fromhex(
    "aa550e0107000000d2040000ca080000149c9a00c8af0000"
    "0300172e"
)


def frame(seq: int, temp: float = 22.5) -> bytes:
    return encode_frame(PKT_TYPE_READING, seq, seq * 20, encode_reading(Reading(temp, 1013.25, 45.0, 0)))


def test_crc_check_value():
    assert crc16_ccitt(b"123456789") == 0x29B1


def test_golden_frame_matches_c_encoder():
    payload = struct.pack(READING_FMT, 2250, 10132500, 45000, 3)
    assert encode_frame(PKT_TYPE_READING, 7, 1234, payload) == GOLDEN


def test_decode_golden_units():
    (f,) = FrameDecoder().feed(GOLDEN)
    r = decode_reading(f.payload)
    assert (f.seq, f.ts_ms) == (7, 1234)
    assert r.temp_c == pytest.approx(22.50)
    assert r.pressure_hpa == pytest.approx(1013.25)
    assert r.humidity_pct == pytest.approx(45.0)
    assert r.fw_dropped == 3


def test_negative_temperature_roundtrip():
    r = decode_reading(encode_reading(Reading(-12.34, 990.0, 0.0, 0)))
    assert r.temp_c == pytest.approx(-12.34)


def test_byte_at_a_time_and_random_chunks_give_same_frames():
    stream = b"".join(frame(i) for i in range(50))
    one = FrameDecoder()
    got = [f for b in stream for f in one.feed(bytes([b]))]
    assert [f.seq for f in got] == list(range(50))

    rng = random.Random(1)
    dec, out, i = FrameDecoder(), [], 0
    while i < len(stream):
        n = rng.randint(1, 40)
        out += dec.feed(stream[i : i + n])
        i += n
    assert [f.seq for f in out] == list(range(50))


def test_noise_between_frames_is_skipped():
    stream = b"\x00\xaa\xff" + frame(1) + b"\xaa" + frame(2) + b"\x55\x55"
    dec = FrameDecoder()
    assert [f.seq for f in dec.feed(stream)] == [1, 2]
    assert dec.stats.crc_errors == 0
    assert dec.stats.bytes_skipped > 0


def test_corrupted_frame_dropped_next_frame_kept():
    bad = bytearray(frame(1))
    bad[15] ^= 0x40
    dec = FrameDecoder()
    assert [f.seq for f in dec.feed(bytes(bad) + frame(2))] == [2]
    assert dec.stats.crc_errors == 1


def test_every_single_bit_flip_is_rejected():
    for i in range(2, len(GOLDEN)):
        for bit in range(8):
            bad = bytearray(GOLDEN)
            bad[i] ^= 1 << bit
            assert FrameDecoder().feed(bytes(bad)) == []


def test_oversize_length_byte_is_rejected():
    dec = FrameDecoder()
    assert [f.seq for f in dec.feed(b"\xaa\x55\xff" + frame(9))] == [9]
    assert dec.stats.len_errors == 1


def test_trailing_sync_byte_is_kept_across_chunks():
    f = frame(3)
    dec = FrameDecoder()
    assert dec.feed(b"\x01\x02" + f[:1]) == []
    assert [x.seq for x in dec.feed(f[1:])] == [3]


def test_reading_payload_length_checked():
    with pytest.raises(ValueError):
        decode_reading(b"\x00" * 13)


def test_sequence_tracker_counts_gaps():
    t = SequenceTracker()
    for s in [0, 1, 2, 5, 6, 10]:
        t.update(s)
    assert t.lost == 2 + 3
    assert t.received == 6


def test_sequence_tracker_wraps_at_32_bits():
    t = SequenceTracker()
    for s in [0xFFFFFFFE, 0xFFFFFFFF, 0, 1]:
        t.update(s)
    assert t.lost == 0 and t.resets == 0


def test_sequence_tracker_detects_reboot():
    t = SequenceTracker()
    for s in [100, 101, 0, 1]:
        t.update(s)
    assert t.lost == 0 and t.resets == 1
