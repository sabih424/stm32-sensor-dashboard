/*
 * BME280 -> framed UART telemetry.
 *
 *  TIM2 update IRQ (SAMPLE_HZ)  -> starts an interrupt-driven I2C burst read
 *  I2C1 event IRQ (read done)   -> pushes the raw sample into a queue
 *  main loop                    -> compensates, frames with CRC, queues for DMA
 *  DMA1 stream 6 IRQ            -> streams the TX ring buffer out of USART2
 *
 * The CPU sleeps (WFI) whenever the queue is empty.
 */
#include <stdbool.h>
#include <stdint.h>

#include "bme280.h"
#include "i2c.h"
#include "protocol.h"
#include "regs.h"
#include "uart_tx.h"

#ifndef SAMPLE_HZ
#define SAMPLE_HZ 50u
#endif
#define CORE_HZ 16000000u /* HSI, no PLL: reset default clock tree */
#define UART_BAUD 115200u
#define QUEUE_LEN 8u      /* power of two */

typedef struct {
    uint32_t ts_ms;
    uint8_t data[8];
} raw_sample_t;

static volatile uint32_t g_ms;
static volatile uint16_t g_dropped;

static raw_sample_t queue[QUEUE_LEN];
static volatile uint32_t q_head, q_tail;
static raw_sample_t in_progress;
static const uint8_t data_reg = BME280_REG_DATA;

void SysTick_Handler(void)
{
    g_ms++;
}

static void led_init(void)
{
    RCC->AHB1ENR |= RCC_AHB1ENR_GPIOAEN;
    GPIOA->MODER = (GPIOA->MODER & ~(3u << 10)) | (1u << 10); /* PA5 = LD2 */
}

static void led_toggle(void)
{
    GPIOA->ODR ^= (1u << 5);
}

static void delay_ms(uint32_t ms)
{
    uint32_t start = g_ms;
    while ((uint32_t)(g_ms - start) < ms) {
    }
}

static void on_read_done(bool ok, void *ctx)
{
    (void)ctx;
    if (!ok) {
        g_dropped++;
        return;
    }
    uint32_t h = q_head;
    if (h - q_tail >= QUEUE_LEN) {
        g_dropped++; /* main loop fell behind */
        return;
    }
    queue[h & (QUEUE_LEN - 1u)] = in_progress;
    q_head = h + 1u;
}

void TIM2_IRQHandler(void)
{
    TIM2->SR = ~TIM_SR_UIF;
    if (i2c1_busy()) {
        g_dropped++; /* previous read still running: sample slot missed */
        return;
    }
    in_progress.ts_ms = g_ms;
    if (!i2c1_start(BME280_I2C_ADDR, &data_reg, 1, in_progress.data, 8, on_read_done, 0)) {
        g_dropped++;
    }
}

static void sample_timer_init(uint32_t hz)
{
    RCC->APB1ENR |= RCC_APB1ENR_TIM2EN;
    TIM2->PSC = (CORE_HZ / 1000000u) - 1u; /* 1 MHz tick */
    TIM2->ARR = (1000000u / hz) - 1u;
    TIM2->EGR = TIM_EGR_UG;
    TIM2->SR = 0;
    TIM2->DIER = TIM_DIER_UIE;
    nvic_enable(IRQ_TIM2, 3);
    TIM2->CR1 = TIM_CR1_CEN;
}

static bool bme280_setup(bme280_calib_t *cal)
{
    uint8_t id = 0;
    if (!i2c1_read_regs(BME280_I2C_ADDR, BME280_REG_ID, &id, 1) || id != BME280_CHIP_ID) {
        return false;
    }
    uint8_t c00[26], c26[7];
    if (!i2c1_read_regs(BME280_I2C_ADDR, BME280_REG_CALIB00, c00, sizeof c00) ||
        !i2c1_read_regs(BME280_I2C_ADDR, BME280_REG_CALIB26, c26, sizeof c26)) {
        return false;
    }
    bme280_parse_calib(c00, c26, cal);
    /* x1 oversampling on all channels, filter off, 0.5 ms standby, normal
     * mode: the sensor converts continuously (~8 ms per cycle) and we read
     * the latest result at SAMPLE_HZ. ctrl_hum must be written first. */
    return i2c1_write_reg(BME280_I2C_ADDR, BME280_REG_CTRL_HUM, 0x01) &&
           i2c1_write_reg(BME280_I2C_ADDR, BME280_REG_CONFIG, 0x00) &&
           i2c1_write_reg(BME280_I2C_ADDR, BME280_REG_CTRL_MEAS, 0x27);
}

int main(void)
{
    SYST_RVR = CORE_HZ / 1000u - 1u;
    SYST_CVR = 0;
    SYST_CSR = 7u; /* processor clock, interrupt, enable */

    led_init();
    uart2_init(UART_BAUD);
    i2c1_init();

    bme280_calib_t cal;
    while (!bme280_setup(&cal)) {
        led_toggle();
        delay_ms(250);
    }

    sample_timer_init(SAMPLE_HZ);

    uint32_t seq = 0;
    for (;;) {
        irq_disable();
        if (q_head == q_tail) {
            wfi(); /* pending IRQ wakes us even with PRIMASK set */
            irq_enable();
            continue;
        }
        irq_enable();

        raw_sample_t s = queue[q_tail & (QUEUE_LEN - 1u)];
        q_tail++;

        bme280_raw_t raw;
        bme280_parse_raw(s.data, &raw);
        int32_t t;
        uint32_t p, h;
        bme280_compensate(&cal, &raw, &t, &p, &h);

        reading_t r = {
            .temp_centi_c = t,
            .press_centi_pa = (uint32_t)(((uint64_t)p * 100u) >> 8),
            .hum_milli_pct = (uint32_t)(((uint64_t)h * 1000u) >> 10),
            .dropped = g_dropped,
        };
        uint8_t payload[READING_PAYLOAD_LEN];
        reading_pack(&r, payload);
        uint8_t frame[PKT_MAX_FRAME];
        size_t n = pkt_encode(PKT_TYPE_READING, seq, s.ts_ms, payload, READING_PAYLOAD_LEN,
                              frame, sizeof frame);
        if (uart2_send(frame, n)) {
            seq++;
        } else {
            g_dropped++;
        }
        if ((seq % SAMPLE_HZ) == 0u) {
            led_toggle(); /* ~1 Hz blink while streaming */
        }
    }
}
