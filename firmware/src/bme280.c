#include "bme280.h"

static uint16_t u16le(const uint8_t *p) { return (uint16_t)(p[0] | (p[1] << 8)); }
static int16_t s16le(const uint8_t *p) { return (int16_t)u16le(p); }

void bme280_parse_calib(const uint8_t c00[26], const uint8_t c26[7], bme280_calib_t *cal)
{
    cal->T1 = u16le(&c00[0]);
    cal->T2 = s16le(&c00[2]);
    cal->T3 = s16le(&c00[4]);
    cal->P1 = u16le(&c00[6]);
    cal->P2 = s16le(&c00[8]);
    cal->P3 = s16le(&c00[10]);
    cal->P4 = s16le(&c00[12]);
    cal->P5 = s16le(&c00[14]);
    cal->P6 = s16le(&c00[16]);
    cal->P7 = s16le(&c00[18]);
    cal->P8 = s16le(&c00[20]);
    cal->P9 = s16le(&c00[22]);
    /* c00[24] (0xA0) is unused; 0xA1 is H1. */
    cal->H1 = c00[25];
    cal->H2 = s16le(&c26[0]);
    cal->H3 = c26[2];
    /* H4 and H5 are 12-bit signed values packed around 0xE5. */
    cal->H4 = (int16_t)(((int16_t)(int8_t)c26[3] * 16) | (c26[4] & 0x0F));
    cal->H5 = (int16_t)(((int16_t)(int8_t)c26[5] * 16) | (c26[4] >> 4));
    cal->H6 = (int8_t)c26[6];
}

void bme280_parse_raw(const uint8_t d[8], bme280_raw_t *raw)
{
    raw->adc_P = (int32_t)(((uint32_t)d[0] << 12) | ((uint32_t)d[1] << 4) | (d[2] >> 4));
    raw->adc_T = (int32_t)(((uint32_t)d[3] << 12) | ((uint32_t)d[4] << 4) | (d[5] >> 4));
    raw->adc_H = (int32_t)(((uint32_t)d[6] << 8) | d[7]);
}

void bme280_compensate(const bme280_calib_t *c, const bme280_raw_t *r,
                       int32_t *temp_centi, uint32_t *press_q24_8, uint32_t *hum_q22_10)
{
    /* Temperature (datasheet BME280_compensate_T_int32). */
    int32_t var1 = ((((r->adc_T >> 3) - ((int32_t)c->T1 << 1))) * (int32_t)c->T2) >> 11;
    int32_t var2 = (((((r->adc_T >> 4) - (int32_t)c->T1) * ((r->adc_T >> 4) - (int32_t)c->T1)) >> 12) *
                    (int32_t)c->T3) >> 14;
    int32_t t_fine = var1 + var2;
    *temp_centi = (t_fine * 5 + 128) >> 8;

    /* Pressure (BME280_compensate_P_int64). Bosch's reference code left-shifts
     * signed values that can be negative, which is undefined behaviour in C;
     * those shifts are written as multiplications (same result, defined). */
    int64_t p1 = (int64_t)t_fine - 128000;
    int64_t p2 = p1 * p1 * (int64_t)c->P6;
    p2 = p2 + (p1 * (int64_t)c->P5) * 131072;            /* << 17 */
    p2 = p2 + (int64_t)c->P4 * 34359738368LL;            /* << 35 */
    p1 = ((p1 * p1 * (int64_t)c->P3) >> 8) + (p1 * (int64_t)c->P2) * 4096; /* << 12 */
    p1 = ((((int64_t)1) << 47) + p1) * (int64_t)c->P1 >> 33;
    if (p1 == 0) {
        *press_q24_8 = 0; /* avoid division by zero on a blank calibration */
    } else {
        int64_t p = 1048576 - r->adc_P;
        p = ((p * 2147483648LL - p2) * 3125) / p1;      /* p << 31 */
        p1 = ((int64_t)c->P9 * (p >> 13) * (p >> 13)) >> 25;
        p2 = ((int64_t)c->P8 * p) >> 19;
        p = ((p + p1 + p2) >> 8) + (int64_t)c->P7 * 16; /* << 4 */
        *press_q24_8 = (uint32_t)p;
    }

    /* Humidity (bme280_compensate_H_int32). */
    int32_t v = t_fine - 76800;
    v = (((((r->adc_H << 14) - ((int32_t)c->H4 * 1048576) - ((int32_t)c->H5 * v)) + 16384) >> 15) *
         (((((((v * (int32_t)c->H6) >> 10) * (((v * (int32_t)c->H3) >> 11) + 32768)) >> 10) + 2097152) *
               (int32_t)c->H2 + 8192) >> 14));
    v = v - (((((v >> 15) * (v >> 15)) >> 7) * (int32_t)c->H1) >> 4);
    if (v < 0) v = 0;
    if (v > 419430400) v = 419430400;
    *hum_q22_10 = (uint32_t)(v >> 12);
}
