#ifndef UART_TX_H
#define UART_TX_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

void uart2_init(uint32_t baud);
/* Queue bytes for DMA transmission. Returns false (and queues nothing)
 * if the ring buffer has no room for the whole frame. */
bool uart2_send(const uint8_t *data, size_t len);

#endif
