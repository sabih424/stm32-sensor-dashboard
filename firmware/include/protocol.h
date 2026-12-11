/*
 * Wire protocol shared by the firmware (encoder) and host tools (decoder).
 *
 * Frame layout, all multi-byte fields little-endian:
 *
 *   off  size  field
 *   0    1     SOF0 = 0xAA
 *   1    1     SOF1 = 0x55
 *   2    1     len  = payload length in bytes
 *   3    1     type (PKT_TYPE_*)
 *   4    4     seq  (u32, +1 per frame, wraps)
 *   8    4     ts_ms (u32, board uptime in ms when the sample was triggered)
 *   12   len   payload
 *   12+len 2   crc  CRC-16/CCITT-FALSE over bytes [2 .. 12+len)
 *
 * The CRC covers the header after the sync bytes so a corrupted length or
 * sequence number is caught, not only a corrupted payload.
 */
#ifndef PROTOCOL_H
#define PROTOCOL_H

#include <stddef.h>
#include <stdint.h>

#define PKT_SOF0 0xAAu
#define PKT_SOF1 0x55u
#define PKT_HDR_LEN 12u
#define PKT_CRC_LEN 2u
#define PKT_MAX_PAYLOAD 64u
#define PKT_MAX_FRAME (PKT_HDR_LEN + PKT_MAX_PAYLOAD + PKT_CRC_LEN)

enum {
    PKT_TYPE_READING = 0x01,
};

/* Payload of PKT_TYPE_READING (14 bytes on the wire). */
typedef struct {
    int32_t temp_centi_c;     /* 0.01 degC */
    uint32_t press_centi_pa;  /* 0.01 Pa */
    uint32_t hum_milli_pct;   /* 0.001 %RH */
    uint16_t dropped;         /* samples the firmware could not take or send */
} reading_t;

#define READING_PAYLOAD_LEN 14u

typedef struct {
    uint8_t type;
    uint32_t seq;
    uint32_t ts_ms;
    uint8_t len;
    uint8_t payload[PKT_MAX_PAYLOAD];
} packet_t;

uint16_t crc16_ccitt(const uint8_t *data, size_t len);
uint16_t crc16_ccitt_update(uint16_t crc, const uint8_t *data, size_t len);

/* Encode a frame into out. Returns frame length, or 0 if it does not fit. */
size_t pkt_encode(uint8_t type, uint32_t seq, uint32_t ts_ms,
                  const uint8_t *payload, uint8_t len,
                  uint8_t *out, size_t out_cap);

void reading_pack(const reading_t *r, uint8_t out[READING_PAYLOAD_LEN]);
void reading_unpack(const uint8_t in[READING_PAYLOAD_LEN], reading_t *r);

/* Streaming decoder: feed bytes one at a time, it resynchronises on noise. */
typedef enum {
    PKT_NONE = 0,     /* need more bytes */
    PKT_OK,           /* a valid frame is in *out */
    PKT_BAD_CRC,      /* a frame with a bad CRC was dropped */
    PKT_BAD_LEN,      /* a length byte above PKT_MAX_PAYLOAD was dropped */
} pkt_status_t;

typedef struct {
    uint8_t buf[PKT_MAX_FRAME];
    size_t have;
    uint32_t crc_errors;
    uint32_t len_errors;
    uint32_t bytes_skipped;
} pkt_decoder_t;

void pkt_decoder_init(pkt_decoder_t *d);
pkt_status_t pkt_decoder_push(pkt_decoder_t *d, uint8_t byte, packet_t *out);

#endif
