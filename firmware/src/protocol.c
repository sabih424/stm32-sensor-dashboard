#include "protocol.h"

#include <string.h>

/* CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, no xorout.
 * Check value for "123456789" is 0x29B1. Bitwise rather than table-driven:
 * a 28-byte frame every 20 ms costs a few microseconds and saves 512 B flash. */
uint16_t crc16_ccitt_update(uint16_t crc, const uint8_t *data, size_t len)
{
    for (size_t i = 0; i < len; i++) {
        crc ^= (uint16_t)data[i] << 8;
        for (int b = 0; b < 8; b++) {
            crc = (crc & 0x8000u) ? (uint16_t)((crc << 1) ^ 0x1021u) : (uint16_t)(crc << 1);
        }
    }
    return crc;
}

uint16_t crc16_ccitt(const uint8_t *data, size_t len)
{
    return crc16_ccitt_update(0xFFFFu, data, len);
}

static void put_u16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put_u32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static uint16_t get_u16(const uint8_t *p)
{
    return (uint16_t)(p[0] | (p[1] << 8));
}

static uint32_t get_u32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

size_t pkt_encode(uint8_t type, uint32_t seq, uint32_t ts_ms,
                  const uint8_t *payload, uint8_t len,
                  uint8_t *out, size_t out_cap)
{
    size_t total = PKT_HDR_LEN + (size_t)len + PKT_CRC_LEN;
    if (len > PKT_MAX_PAYLOAD || out_cap < total) {
        return 0;
    }
    out[0] = PKT_SOF0;
    out[1] = PKT_SOF1;
    out[2] = len;
    out[3] = type;
    put_u32(&out[4], seq);
    put_u32(&out[8], ts_ms);
    if (len) {
        memcpy(&out[PKT_HDR_LEN], payload, len);
    }
    uint16_t crc = crc16_ccitt(&out[2], PKT_HDR_LEN - 2 + len);
    put_u16(&out[PKT_HDR_LEN + len], crc);
    return total;
}

void reading_pack(const reading_t *r, uint8_t out[READING_PAYLOAD_LEN])
{
    put_u32(&out[0], (uint32_t)r->temp_centi_c);
    put_u32(&out[4], r->press_centi_pa);
    put_u32(&out[8], r->hum_milli_pct);
    put_u16(&out[12], r->dropped);
}

void reading_unpack(const uint8_t in[READING_PAYLOAD_LEN], reading_t *r)
{
    r->temp_centi_c = (int32_t)get_u32(&in[0]);
    r->press_centi_pa = get_u32(&in[4]);
    r->hum_milli_pct = get_u32(&in[8]);
    r->dropped = get_u16(&in[12]);
}

void pkt_decoder_init(pkt_decoder_t *d)
{
    memset(d, 0, sizeof(*d));
}

static void drop_front(pkt_decoder_t *d, size_t n)
{
    memmove(d->buf, d->buf + n, d->have - n);
    d->have -= n;
}

pkt_status_t pkt_decoder_push(pkt_decoder_t *d, uint8_t byte, packet_t *out)
{
    pkt_status_t status = PKT_NONE;
    d->buf[d->have++] = byte;

    for (;;) {
        /* Hunt for the two sync bytes. */
        if (d->have >= 1 && d->buf[0] != PKT_SOF0) {
            d->bytes_skipped++;
            drop_front(d, 1);
            continue;
        }
        if (d->have >= 2 && d->buf[1] != PKT_SOF1) {
            d->bytes_skipped++;
            drop_front(d, 1);
            continue;
        }
        if (d->have < 3) {
            return status;
        }
        uint8_t len = d->buf[2];
        if (len > PKT_MAX_PAYLOAD) {
            d->len_errors++;
            status = PKT_BAD_LEN;
            drop_front(d, 1);
            continue;
        }
        size_t total = PKT_HDR_LEN + len + PKT_CRC_LEN;
        if (d->have < total) {
            return status;
        }
        uint16_t want = get_u16(&d->buf[PKT_HDR_LEN + len]);
        uint16_t got = crc16_ccitt(&d->buf[2], PKT_HDR_LEN - 2 + len);
        if (want != got) {
            /* Drop only the first sync byte: a real frame may start inside
             * the bytes we just rejected. */
            d->crc_errors++;
            status = PKT_BAD_CRC;
            drop_front(d, 1);
            continue;
        }
        out->len = len;
        out->type = d->buf[3];
        out->seq = get_u32(&d->buf[4]);
        out->ts_ms = get_u32(&d->buf[8]);
        memcpy(out->payload, &d->buf[PKT_HDR_LEN], len);
        drop_front(d, total);
        return PKT_OK;
    }
}
