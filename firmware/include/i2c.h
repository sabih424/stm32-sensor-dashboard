#ifndef I2C_H
#define I2C_H

#include <stdbool.h>
#include <stdint.h>

typedef void (*i2c_done_cb)(bool ok, void *ctx);

void i2c1_init(void);
bool i2c1_busy(void);

/* Start an interrupt-driven write-then-read (repeated START) transaction.
 * Returns false if a transaction is already running. cb runs in IRQ context. */
bool i2c1_start(uint8_t addr7, const uint8_t *wbuf, uint8_t wlen,
                uint8_t *rbuf, uint8_t rlen, i2c_done_cb cb, void *ctx);

/* Blocking wrappers built on i2c1_start, used only during init. */
bool i2c1_write_reg(uint8_t addr7, uint8_t reg, uint8_t val);
bool i2c1_read_regs(uint8_t addr7, uint8_t reg, uint8_t *buf, uint8_t len);

#endif
