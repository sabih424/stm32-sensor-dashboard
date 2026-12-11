/*
 * BME280 calibration parsing and fixed-point compensation (Bosch datasheet
 * BST-BME280-DS002, section 4.2.3 and 8.2). Pure functions with no hardware
 * access so they build and run in the host unit tests.
 */
#ifndef BME280_H
#define BME280_H

#include <stdint.h>

#define BME280_I2C_ADDR 0x76u
#define BME280_REG_CALIB00 0x88u /* 26 bytes: 0x88..0xA1 */
#define BME280_REG_ID 0xD0u
#define BME280_REG_RESET 0xE0u
#define BME280_REG_CALIB26 0xE1u /* 7 bytes: 0xE1..0xE7 */
#define BME280_REG_CTRL_HUM 0xF2u
#define BME280_REG_CTRL_MEAS 0xF4u
#define BME280_REG_CONFIG 0xF5u
#define BME280_REG_DATA 0xF7u    /* 8 bytes: press[3] temp[3] hum[2] */
#define BME280_CHIP_ID 0x60u

typedef struct {
    uint16_t T1;
    int16_t T2, T3;
    uint16_t P1;
    int16_t P2, P3, P4, P5, P6, P7, P8, P9;
    uint8_t H1;
    int16_t H2;
    uint8_t H3;
    int16_t H4, H5;
    int8_t H6;
} bme280_calib_t;

typedef struct {
    int32_t adc_T, adc_P, adc_H;
} bme280_raw_t;

void bme280_parse_calib(const uint8_t c00[26], const uint8_t c26[7], bme280_calib_t *cal);
void bme280_parse_raw(const uint8_t data[8], bme280_raw_t *raw);

/* Outputs: temperature in 0.01 degC, pressure in Pa as Q24.8,
 * humidity in %RH as Q22.10. */
void bme280_compensate(const bme280_calib_t *cal, const bme280_raw_t *raw,
                       int32_t *temp_centi, uint32_t *press_q24_8, uint32_t *hum_q22_10);

#endif
