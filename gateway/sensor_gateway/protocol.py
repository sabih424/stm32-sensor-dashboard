"""Host-side decoder for the firmware's framed protocol.

Mirrors firmware/include/protocol.h. Frame layout (little-endian):

    AA 55 | len u8 | type u8 | seq u32 | ts_ms u32 | payload[len] | crc16 u16

The CRC is CRC-16/CCITT-FALSE over everything after the two sync bytes.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

SOF = b"\xaa\x55"
HDR_LEN = 12
CRC_LEN = 2
MAX_PAYLOAD = 64
PKT_TYPE_READING = 0x01
READING_FMT = "<iIIH"  # temp 0.01 C, pressure 0.01 Pa, humidity 0.001 %RH, dropped
READING_LEN = struct.calcsize(READING_FMT)


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF). crc16_ccitt(b"123456789") == 0x29B1."""
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


@dataclass(frozen=True)
class Frame:
    type: int
    seq: int
    ts_ms: int
    payload: bytes


@dataclass(frozen=True)
class Reading:
    temp_c: float
    pressure_hpa: float
    humidity_pct: float
    fw_dropped: int


def encode_frame(ftype: int, seq: int, ts_ms: int, payload: bytes) -> bytes:
    """Build a frame exactly as the firmware does (used by tests and the simulator)."""
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload too long")
    body = struct.pack("<BBII", len(payload), ftype, seq & 0xFFFFFFFF, ts_ms & 0xFFFFFFFF) + payload
    return SOF + body + struct.pack("<H", crc16_ccitt(body))


def encode_reading(r: Reading) -> bytes:
    return struct.pack(
        READING_FMT,
        round(r.temp_c * 100),
        round(r.pressure_hpa * 10000),
        round(r.humidity_pct * 1000),
        r.fw_dropped,
    )


def decode_reading(payload: bytes) -> Reading:
    if len(payload) != READING_LEN:
        raise ValueError(f"reading payload must be {READING_LEN} bytes, got {len(payload)}")
    temp, press, hum, dropped = struct.unpack(READING_FMT, payload)
    return Reading(
        temp_c=temp / 100.0,
        pressure_hpa=press / 10000.0,  # 0.01 Pa -> hPa
        humidity_pct=hum / 1000.0,
        fw_dropped=dropped,
    )


@dataclass
class DecoderStats:
    frames_ok: int = 0
    crc_errors: int = 0
    len_errors: int = 0
    bytes_skipped: int = 0


@dataclass
class FrameDecoder:
    """Incremental decoder. Feed it arbitrary chunks; it returns complete frames.

    On a bad CRC or impossible length it drops a single byte and rescans, so a
    real frame that starts inside a corrupted one is still recovered.
    """

    stats: DecoderStats = field(default_factory=DecoderStats)
    _buf: bytearray = field(default_factory=bytearray)

    def feed(self, data: bytes) -> list[Frame]:
        self._buf.extend(data)
        out: list[Frame] = []
        buf = self._buf
        while True:
            start = buf.find(SOF)
            if start < 0:
                # Keep a trailing 0xAA: it may be the first half of a sync word.
                keep = 1 if buf.endswith(b"\xaa") else 0
                self.stats.bytes_skipped += len(buf) - keep
                del buf[: len(buf) - keep]
                break
            if start:
                self.stats.bytes_skipped += start
                del buf[:start]
            if len(buf) < 3:
                break
            length = buf[2]
            if length > MAX_PAYLOAD:
                self.stats.len_errors += 1
                del buf[:1]
                continue
            total = HDR_LEN + length + CRC_LEN
            if len(buf) < total:
                break
            body = bytes(buf[2 : HDR_LEN + length])
            (want,) = struct.unpack_from("<H", buf, HDR_LEN + length)
            if crc16_ccitt(body) != want:
                self.stats.crc_errors += 1
                del buf[:1]
                continue
            ftype = buf[3]
            seq, ts_ms = struct.unpack_from("<II", buf, 4)
            out.append(Frame(ftype, seq, ts_ms, bytes(buf[HDR_LEN : HDR_LEN + length])))
            self.stats.frames_ok += 1
            del buf[:total]
        return out


@dataclass
class SequenceTracker:
    """Counts frames lost on the link from gaps in the 32-bit sequence number."""

    expected: int | None = None
    received: int = 0
    lost: int = 0
    resets: int = 0

    def update(self, seq: int) -> int:
        """Record seq; return how many frames were skipped before it."""
        self.received += 1
        gap = 0
        if self.expected is not None and seq != self.expected:
            gap = (seq - self.expected) & 0xFFFFFFFF
            if gap > 0x7FFFFFFF or seq == 0:
                # Went backwards or restarted at 0: the board rebooted.
                self.resets += 1
                gap = 0
            else:
                self.lost += gap
        self.expected = (seq + 1) & 0xFFFFFFFF
        return gap
