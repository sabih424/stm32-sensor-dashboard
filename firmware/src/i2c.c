/*
 * Interrupt-driven I2C1 master (PB8 = SCL, PB9 = SDA, AF4), 100 kHz.
 * Follows the STM32F4 I2C receive sequences from RM0368 section 18.3.3
 * (separate handling for 1, 2 and >2 byte reads because of the ACK/POS
 * timing rules of this I2C peripheral version).
 */
#include "i2c.h"

#include "regs.h"

#define PCLK1_MHZ 16u

typedef enum { ST_IDLE, ST_WRITE, ST_READ } phase_t;

static struct {
    volatile phase_t phase;
    uint8_t addr;
    const uint8_t *wbuf;
    uint8_t wlen, widx;
    uint8_t *rbuf;
    uint8_t rlen, ridx;
    i2c_done_cb cb;
    void *ctx;
} xfer;

static void finish(bool ok)
{
    I2C1->CR2 &= ~(I2C_CR2_ITBUFEN | I2C_CR2_ITEVTEN | I2C_CR2_ITERREN);
    xfer.phase = ST_IDLE;
    if (xfer.cb) {
        xfer.cb(ok, xfer.ctx);
    }
}

void i2c1_init(void)
{
    RCC->AHB1ENR |= RCC_AHB1ENR_GPIOBEN;
    RCC->APB1ENR |= RCC_APB1ENR_I2C1EN;

    /* PB8/PB9: alternate function 4, open-drain, pull-up, high speed. */
    GPIOB->MODER = (GPIOB->MODER & ~(0xFu << 16)) | (0xAu << 16);
    GPIOB->OTYPER |= (1u << 8) | (1u << 9);
    GPIOB->OSPEEDR |= (0xFu << 16);
    GPIOB->PUPDR = (GPIOB->PUPDR & ~(0xFu << 16)) | (0x5u << 16);
    GPIOB->AFR[1] = (GPIOB->AFR[1] & ~0xFFu) | 0x44u;

    I2C1->CR1 = I2C_CR1_SWRST;
    I2C1->CR1 = 0;
    I2C1->CR2 = PCLK1_MHZ;
    I2C1->CCR = PCLK1_MHZ * 5u; /* standard mode: Thigh = Tlow = 5 us */
    I2C1->TRISE = PCLK1_MHZ + 1u;
    I2C1->CR1 = I2C_CR1_PE;

    nvic_enable(IRQ_I2C1_EV, 1);
    nvic_enable(IRQ_I2C1_ER, 1);
}

bool i2c1_busy(void)
{
    return xfer.phase != ST_IDLE;
}

bool i2c1_start(uint8_t addr7, const uint8_t *wbuf, uint8_t wlen,
                uint8_t *rbuf, uint8_t rlen, i2c_done_cb cb, void *ctx)
{
    if (xfer.phase != ST_IDLE || (wlen == 0 && rlen == 0)) {
        return false;
    }
    xfer.addr = addr7;
    xfer.wbuf = wbuf;
    xfer.wlen = wlen;
    xfer.widx = 0;
    xfer.rbuf = rbuf;
    xfer.rlen = rlen;
    xfer.ridx = 0;
    xfer.cb = cb;
    xfer.ctx = ctx;
    xfer.phase = wlen ? ST_WRITE : ST_READ;

    I2C1->CR1 &= ~I2C_CR1_POS;
    I2C1->CR1 |= I2C_CR1_ACK;
    I2C1->CR2 |= I2C_CR2_ITEVTEN | I2C_CR2_ITERREN | I2C_CR2_ITBUFEN;
    I2C1->CR1 |= I2C_CR1_START;
    return true;
}

static void on_addr_read(void)
{
    uint8_t n = xfer.rlen;
    if (n == 1) {
        I2C1->CR1 &= ~I2C_CR1_ACK;
        (void)I2C1->SR1;
        (void)I2C1->SR2;
        I2C1->CR1 |= I2C_CR1_STOP;
    } else if (n == 2) {
        I2C1->CR1 |= I2C_CR1_POS;
        I2C1->CR1 &= ~I2C_CR1_ACK;
        (void)I2C1->SR1;
        (void)I2C1->SR2;
        I2C1->CR2 &= ~I2C_CR2_ITBUFEN; /* wait for BTF */
    } else {
        I2C1->CR1 |= I2C_CR1_ACK;
        (void)I2C1->SR1;
        (void)I2C1->SR2;
    }
}

void I2C1_EV_IRQHandler(void)
{
    uint32_t sr1 = I2C1->SR1;

    if (sr1 & I2C_SR1_SB) {
        I2C1->DR = (uint32_t)(xfer.addr << 1) | (xfer.phase == ST_READ ? 1u : 0u);
        return;
    }
    if (sr1 & I2C_SR1_ADDR) {
        if (xfer.phase == ST_READ) {
            on_addr_read();
        } else {
            (void)I2C1->SR2; /* SR1 then SR2 read clears ADDR */
        }
        return;
    }

    if (xfer.phase == ST_WRITE) {
        if (xfer.widx < xfer.wlen && (sr1 & I2C_SR1_TXE)) {
            I2C1->DR = xfer.wbuf[xfer.widx++];
            return;
        }
        if (xfer.widx == xfer.wlen && (sr1 & (I2C_SR1_BTF | I2C_SR1_TXE))) {
            if (xfer.rlen) {
                xfer.phase = ST_READ;
                I2C1->CR1 |= I2C_CR1_START; /* repeated START */
            } else {
                I2C1->CR1 |= I2C_CR1_STOP;
                finish(true);
            }
        }
        return;
    }

    if (xfer.phase == ST_READ) {
        uint8_t left = (uint8_t)(xfer.rlen - xfer.ridx);
        if (left == 1 && (sr1 & I2C_SR1_RXNE)) {
            xfer.rbuf[xfer.ridx++] = (uint8_t)I2C1->DR;
            finish(true);
        } else if (left == 2 && (sr1 & I2C_SR1_BTF)) {
            I2C1->CR1 |= I2C_CR1_STOP;
            xfer.rbuf[xfer.ridx++] = (uint8_t)I2C1->DR;
            xfer.rbuf[xfer.ridx++] = (uint8_t)I2C1->DR;
            finish(true);
        } else if (left == 3 && (sr1 & I2C_SR1_BTF)) {
            I2C1->CR1 &= ~I2C_CR1_ACK;
            xfer.rbuf[xfer.ridx++] = (uint8_t)I2C1->DR;
        } else if (left == 3 && (sr1 & I2C_SR1_RXNE)) {
            I2C1->CR2 &= ~I2C_CR2_ITBUFEN; /* hold the last 3 bytes for BTF */
        } else if (left > 3 && (sr1 & I2C_SR1_RXNE)) {
            xfer.rbuf[xfer.ridx++] = (uint8_t)I2C1->DR;
        }
    }
}

void I2C1_ER_IRQHandler(void)
{
    I2C1->SR1 &= ~(I2C_SR1_AF | I2C_SR1_BERR | I2C_SR1_ARLO | I2C_SR1_OVR);
    I2C1->CR1 |= I2C_CR1_STOP;
    finish(false);
}

/* ---- blocking helpers (init only) ---- */

static volatile int blk_state; /* 0 running, 1 ok, -1 error */

static void blk_cb(bool ok, void *ctx)
{
    (void)ctx;
    blk_state = ok ? 1 : -1;
}

/* Give up on a stuck transaction. Without this it stays armed, and a late
 * interrupt would write through rbuf after the caller has returned. */
static void abort_transfer(void)
{
    I2C1->CR2 &= ~(I2C_CR2_ITBUFEN | I2C_CR2_ITEVTEN | I2C_CR2_ITERREN);
    xfer.cb = 0;
    xfer.phase = ST_IDLE;
    i2c1_init(); /* software reset clears the peripheral's own state */
}

static bool wait_blocking(void)
{
    for (uint32_t spin = 0; spin < 2000000u; spin++) {
        if (blk_state != 0) {
            return blk_state > 0;
        }
    }
    abort_transfer();
    return false;
}

bool i2c1_write_reg(uint8_t addr7, uint8_t reg, uint8_t val)
{
    static uint8_t buf[2];
    buf[0] = reg;
    buf[1] = val;
    blk_state = 0;
    if (!i2c1_start(addr7, buf, 2, 0, 0, blk_cb, 0)) {
        return false;
    }
    return wait_blocking();
}

bool i2c1_read_regs(uint8_t addr7, uint8_t reg, uint8_t *buf, uint8_t len)
{
    static uint8_t r;
    r = reg;
    blk_state = 0;
    if (!i2c1_start(addr7, &r, 1, buf, len, blk_cb, 0)) {
        return false;
    }
    return wait_blocking();
}
