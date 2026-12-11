/*
 * Host-side unit tests for the firmware's protocol (framing, CRC, streaming
 * decoder) and BME280 compensation code. Built with the host compiler and
 * run by CTest; no hardware or emulator needed.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bme280.h"
#include "protocol.h"

static int tests_run, tests_failed;

#define CHECK(cond)                                                              \
    do {                                                                         \
        if (!(cond)) {                                                           \
            printf("  FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);             \
            return 1;                                                            \
        }                                                                        \
    } while (0)

#define RUN(fn)                                                                  \
    do {                                                                         \
        tests_run++;                                                             \
        if (fn()) {                                                              \
            tests_failed++;                                                      \
            printf("FAIL %s\n", #fn);                                            \
        } else {                                                                 \
            printf("ok   %s\n", #fn);                                            \
        }                                                                        \
    } while (0)

/* Golden frame, also asserted byte-for-byte by gateway/tests/test_protocol.py
 * so the C encoder and Python decoder cannot drift apart. */
static const uint8_t GOLDEN[] = {
    0xAA, 0x55, 0x0E, 0x01, 0x07, 0x00, 0x00, 0x00, 0xD2, 0x04, 0x00, 0x00,
    0xCA, 0x08, 0x00, 0x00, 0x14, 0x9C, 0x9A, 0x00, 0xC8, 0xAF, 0x00, 0x00,
    0x03, 0x00, 0x17, 0x2E,
};

static const reading_t GOLDEN_READING = {
    .temp_centi_c = 2250, .press_centi_pa = 10132500, .hum_milli_pct = 45000, .dropped = 3,
};

static size_t make_frame(uint32_t seq, const reading_t *r, uint8_t *out)
{
    uint8_t payload[READING_PAYLOAD_LEN];
    reading_pack(r, payload);
    return pkt_encode(PKT_TYPE_READING, seq, 1234, payload, READING_PAYLOAD_LEN, out, PKT_MAX_FRAME);
}

static int test_crc_check_value(void)
{
    CHECK(crc16_ccitt((const uint8_t *)"123456789", 9) == 0x29B1);
    CHECK(crc16_ccitt(NULL, 0) == 0xFFFF);
    return 0;
}

static int test_crc_incremental_matches_oneshot(void)
{
    const uint8_t *s = (const uint8_t *)"123456789";
    uint16_t c = crc16_ccitt_update(0xFFFF, s, 4);
    c = crc16_ccitt_update(c, s + 4, 5);
    CHECK(c == 0x29B1);
    return 0;
}

static int test_encode_golden_frame(void)
{
    uint8_t buf[PKT_MAX_FRAME];
    size_t n = make_frame(7, &GOLDEN_READING, buf);
    CHECK(n == sizeof GOLDEN);
    CHECK(memcmp(buf, GOLDEN, n) == 0);
    return 0;
}

static int test_encode_rejects_small_buffer(void)
{
    uint8_t payload[4] = {0}, out[10];
    CHECK(pkt_encode(1, 0, 0, payload, 4, out, sizeof out) == 0);
    CHECK(pkt_encode(1, 0, 0, payload, PKT_MAX_PAYLOAD + 1, out, sizeof out) == 0);
    return 0;
}

static int test_reading_pack_roundtrip_negative_temp(void)
{
    reading_t in = {.temp_centi_c = -1234, .press_centi_pa = 1, .hum_milli_pct = 100000, .dropped = 65535};
    uint8_t p[READING_PAYLOAD_LEN];
    reading_t out;
    reading_pack(&in, p);
    reading_unpack(p, &out);
    CHECK(out.temp_centi_c == -1234 && out.press_centi_pa == 1 && out.hum_milli_pct == 100000 &&
          out.dropped == 65535);
    return 0;
}

static int feed(pkt_decoder_t *d, const uint8_t *data, size_t n, packet_t *frames, int max)
{
    int got = 0;
    for (size_t i = 0; i < n; i++) {
        packet_t p;
        if (pkt_decoder_push(d, data[i], &p) == PKT_OK && got < max) {
            frames[got++] = p;
        }
    }
    return got;
}

static int test_decode_golden(void)
{
    pkt_decoder_t d;
    packet_t f[2];
    pkt_decoder_init(&d);
    CHECK(feed(&d, GOLDEN, sizeof GOLDEN, f, 2) == 1);
    CHECK(f[0].seq == 7 && f[0].ts_ms == 1234 && f[0].type == PKT_TYPE_READING);
    reading_t r;
    reading_unpack(f[0].payload, &r);
    CHECK(r.temp_centi_c == 2250 && r.hum_milli_pct == 45000 && r.dropped == 3);
    return 0;
}

static int test_decode_back_to_back_frames(void)
{
    uint8_t stream[PKT_MAX_FRAME * 3];
    size_t n = 0;
    for (uint32_t s = 0; s < 3; s++) {
        n += make_frame(s, &GOLDEN_READING, stream + n);
    }
    pkt_decoder_t d;
    packet_t f[4];
    pkt_decoder_init(&d);
    CHECK(feed(&d, stream, n, f, 4) == 3);
    CHECK(f[0].seq == 0 && f[1].seq == 1 && f[2].seq == 2);
    CHECK(d.crc_errors == 0 && d.bytes_skipped == 0);
    return 0;
}

static int test_decode_skips_leading_noise(void)
{
    uint8_t stream[64] = {0x00, 0xAA, 0x13, 0x55, 0xAA, 0xAA};
    memcpy(stream + 6, GOLDEN, sizeof GOLDEN);
    pkt_decoder_t d;
    packet_t f[2];
    pkt_decoder_init(&d);
    CHECK(feed(&d, stream, 6 + sizeof GOLDEN, f, 2) == 1);
    CHECK(f[0].seq == 7);
    return 0;
}

static int test_decode_rejects_bad_crc_then_recovers(void)
{
    uint8_t stream[PKT_MAX_FRAME * 2];
    memcpy(stream, GOLDEN, sizeof GOLDEN);
    stream[14] ^= 0x01; /* flip one payload bit */
    memcpy(stream + sizeof GOLDEN, GOLDEN, sizeof GOLDEN);
    pkt_decoder_t d;
    packet_t f[2];
    pkt_decoder_init(&d);
    CHECK(feed(&d, stream, 2 * sizeof GOLDEN, f, 2) == 1);
    CHECK(d.crc_errors == 1);
    return 0;
}

static int test_decode_every_single_bit_flip_detected(void)
{
    /* CRC-16 detects all 1-bit errors: no corrupted copy may decode. */
    for (size_t byte = 2; byte < sizeof GOLDEN; byte++) {
        for (int bit = 0; bit < 8; bit++) {
            uint8_t s[sizeof GOLDEN];
            memcpy(s, GOLDEN, sizeof s);
            s[byte] ^= (uint8_t)(1u << bit);
            pkt_decoder_t d;
            packet_t f[1];
            pkt_decoder_init(&d);
            CHECK(feed(&d, s, sizeof s, f, 1) == 0);
        }
    }
    return 0;
}

static int test_decode_recovers_frame_hidden_in_bad_length(void)
{
    /* A sync word followed by a length that would swallow the next real frame. */
    uint8_t stream[8 + sizeof GOLDEN] = {0xAA, 0x55, 0x30, 0x01, 0, 0, 0, 0};
    memcpy(stream + 8, GOLDEN, sizeof GOLDEN);
    pkt_decoder_t d;
    packet_t f[2];
    pkt_decoder_init(&d);
    int got = feed(&d, stream, sizeof stream, f, 2);
    /* The bogus frame needs 62 bytes, so the decoder waits; pad with noise
     * until it completes, fails its CRC and the real frame is rescanned. */
    uint8_t pad[64];
    memset(pad, 0x00, sizeof pad);
    got += feed(&d, pad, sizeof pad, f + got, 2 - got);
    CHECK(got == 1);
    CHECK(f[0].seq == 7);
    CHECK(d.crc_errors >= 1);
    return 0;
}

static int test_decode_rejects_oversize_length(void)
{
    uint8_t stream[3 + sizeof GOLDEN] = {0xAA, 0x55, 0xFF};
    memcpy(stream + 3, GOLDEN, sizeof GOLDEN);
    pkt_decoder_t d;
    packet_t f[2];
    pkt_decoder_init(&d);
    CHECK(feed(&d, stream, sizeof stream, f, 2) == 1);
    CHECK(d.len_errors == 1);
    return 0;
}

/* BMP280/BME280 datasheet worked example (BST-BMP280-DS001, section 3.12):
 * T = 25.08 degC, p = 100653.27 Pa. */
static int test_bme280_datasheet_temperature_pressure(void)
{
    bme280_calib_t c = {0};
    c.T1 = 27504; c.T2 = 26435; c.T3 = -1000;
    c.P1 = 36477; c.P2 = -10685; c.P3 = 3024; c.P4 = 2855; c.P5 = 140;
    c.P6 = -7; c.P7 = 15500; c.P8 = -14600; c.P9 = 6000;
    bme280_raw_t r = {.adc_T = 519888, .adc_P = 415148, .adc_H = 0};
    int32_t t;
    uint32_t p, h;
    bme280_compensate(&c, &r, &t, &p, &h);
    CHECK(t == 2508);
    long diff = (long)p - 25767236L; /* 100653.27 Pa in Q24.8 */
    CHECK(labs(diff) <= 128);        /* within 0.5 Pa */
    return 0;
}

static int test_bme280_parse_calib_byte_layout(void)
{
    /* H4/H5 are 12-bit values sharing register 0xE5. */
    uint8_t c00[26] = {0}, c26[7] = {0};
    c00[0] = 0x70; c00[1] = 0x6B;               /* T1 = 27504 */
    c00[4] = 0x18; c00[5] = 0xFC;               /* T3 = -1000 */
    c00[25] = 75;                               /* H1 */
    c26[0] = 0x69; c26[1] = 0x01;               /* H2 = 361 */
    c26[2] = 0;                                 /* H3 */
    c26[3] = 0x14; c26[4] = 0x21; c26[5] = 0x03; /* H4 = 0x141 = 321, H5 = 0x032 = 50 */
    c26[6] = 0xE2;                              /* H6 = -30 */
    bme280_calib_t c;
    bme280_parse_calib(c00, c26, &c);
    CHECK(c.T1 == 27504 && c.T3 == -1000 && c.H1 == 75 && c.H2 == 361);
    CHECK(c.H4 == 321 && c.H5 == 50 && c.H6 == -30);
    return 0;
}

static int test_bme280_parse_raw(void)
{
    const uint8_t d[8] = {0x65, 0x5A, 0xC0, 0x7E, 0xED, 0x00, 0x66, 0x4F};
    bme280_raw_t r;
    bme280_parse_raw(d, &r);
    CHECK(r.adc_P == 415148);
    CHECK(r.adc_T == 519888);
    CHECK(r.adc_H == 0x664F);
    return 0;
}

static int test_bme280_humidity_is_clamped(void)
{
    bme280_calib_t c = {0};
    c.T1 = 27504; c.T2 = 26435; c.T3 = -1000;
    c.H2 = 361; c.H4 = 321; c.H5 = 50; c.H6 = 30;
    int32_t t;
    uint32_t p, h;
    bme280_raw_t lo = {.adc_T = 519888, .adc_P = 0, .adc_H = 0};
    bme280_compensate(&c, &lo, &t, &p, &h);
    CHECK(h == 0);
    bme280_raw_t hi = {.adc_T = 519888, .adc_P = 0, .adc_H = 0xFFFF};
    bme280_compensate(&c, &hi, &t, &p, &h);
    CHECK(h <= 102400); /* never above 100 %RH (Q22.10) */
    return 0;
}

static int test_bme280_blank_calibration_no_div_by_zero(void)
{
    bme280_calib_t c = {0};
    bme280_raw_t r = {.adc_T = 500000, .adc_P = 400000, .adc_H = 30000};
    int32_t t;
    uint32_t p, h;
    bme280_compensate(&c, &r, &t, &p, &h);
    CHECK(p == 0);
    return 0;
}

int main(void)
{
    RUN(test_crc_check_value);
    RUN(test_crc_incremental_matches_oneshot);
    RUN(test_encode_golden_frame);
    RUN(test_encode_rejects_small_buffer);
    RUN(test_reading_pack_roundtrip_negative_temp);
    RUN(test_decode_golden);
    RUN(test_decode_back_to_back_frames);
    RUN(test_decode_skips_leading_noise);
    RUN(test_decode_rejects_bad_crc_then_recovers);
    RUN(test_decode_every_single_bit_flip_detected);
    RUN(test_decode_recovers_frame_hidden_in_bad_length);
    RUN(test_decode_rejects_oversize_length);
    RUN(test_bme280_datasheet_temperature_pressure);
    RUN(test_bme280_parse_calib_byte_layout);
    RUN(test_bme280_parse_raw);
    RUN(test_bme280_humidity_is_clamped);
    RUN(test_bme280_blank_calibration_no_div_by_zero);
    printf("%d tests, %d failed\n", tests_run, tests_failed);
    return tests_failed ? 1 : 0;
}
