/*
 * USART2 transmit through DMA1 stream 6, channel 4 (RM0368 table 28).
 * On a Nucleo-64 USART2 (PA2/PA3) is wired to the ST-LINK virtual COM port.
 *
 * Frames go into a ring buffer; the DMA sends the longest contiguous run
 * and the transfer-complete interrupt starts the next one, so the CPU never
 * waits on the UART.
 */
#include "uart_tx.h"

#include "regs.h"

#define PCLK1_HZ 16000000u
#define RING_SIZE 1024u /* power of two */

static uint8_t ring[RING_SIZE];
static volatile uint32_t head;   /* next write index (main loop) */
static volatile uint32_t tail;   /* next byte to send (DMA side) */
static volatile uint32_t in_flight;
static volatile bool dma_busy;

static void dma_kick(void)
{
    uint32_t h = head, t = tail;
    if (dma_busy || h == t) {
        return;
    }
    uint32_t start = t & (RING_SIZE - 1u);
    uint32_t avail = h - t;
    uint32_t run = RING_SIZE - start;
    if (run > avail) {
        run = avail;
    }
    dma_stream_t *s = &DMA1->S[6];
    DMA1->HIFCR = DMA_HIFCR_ALL6;
    s->M0AR = (uint32_t)(uintptr_t)&ring[start];
    s->NDTR = run;
    in_flight = run;
    dma_busy = true;
    s->CR |= DMA_SxCR_EN;
}

void uart2_init(uint32_t baud)
{
    RCC->AHB1ENR |= RCC_AHB1ENR_GPIOAEN | RCC_AHB1ENR_DMA1EN;
    RCC->APB1ENR |= RCC_APB1ENR_USART2EN;

    /* PA2 = TX, PA3 = RX, alternate function 7. */
    GPIOA->MODER = (GPIOA->MODER & ~(0xFu << 4)) | (0xAu << 4);
    GPIOA->AFR[0] = (GPIOA->AFR[0] & ~(0xFFu << 8)) | (0x77u << 8);

    USART2->BRR = (PCLK1_HZ + baud / 2u) / baud; /* oversampling by 16 */
    USART2->CR3 = USART_CR3_DMAT;
    USART2->CR1 = USART_CR1_UE | USART_CR1_TE | USART_CR1_RE;

    dma_stream_t *s = &DMA1->S[6];
    s->CR = 0;
    while (s->CR & DMA_SxCR_EN) {
    }
    s->PAR = (uint32_t)(uintptr_t)&USART2->DR;
    s->CR = DMA_SxCR_CHSEL(4) | DMA_SxCR_MINC | DMA_SxCR_DIR_M2P | DMA_SxCR_TCIE | DMA_SxCR_TEIE;
    nvic_enable(IRQ_DMA1_STREAM6, 2);
}

bool uart2_send(const uint8_t *data, size_t len)
{
    uint32_t h = head;
    if (RING_SIZE - (h - tail) < len) {
        return false;
    }
    for (size_t i = 0; i < len; i++) {
        ring[(h + i) & (RING_SIZE - 1u)] = data[i];
    }
    head = h + (uint32_t)len;
    irq_disable();
    dma_kick();
    irq_enable();
    return true;
}

void DMA1_Stream6_IRQHandler(void)
{
    uint32_t isr = DMA1->HISR;
    DMA1->HIFCR = DMA_HIFCR_ALL6;
    if (isr & (DMA_HISR_TCIF6 | DMA_HISR_TEIF6)) {
        DMA1->S[6].CR &= ~DMA_SxCR_EN; /* already 0 on silicon; explicit for clarity */
        tail += in_flight;
        in_flight = 0;
        dma_busy = false;
        dma_kick();
    }
}
