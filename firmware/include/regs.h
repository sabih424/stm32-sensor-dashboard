/*
 * Minimal STM32F401 register map: only the peripherals this firmware touches.
 * Addresses and bit positions are from RM0368 (STM32F401xB/C/D/E reference
 * manual). Kept in-tree instead of pulling ST's CMSIS device pack so the
 * build has no network or vendor-package dependency.
 */
#ifndef REGS_H
#define REGS_H

#include <stdint.h>

#define REG32(addr) (*(volatile uint32_t *)(addr))

/* ---- RCC ---- */
typedef struct {
    volatile uint32_t CR, PLLCFGR, CFGR, CIR, AHB1RSTR, AHB2RSTR, _r0[2];
    volatile uint32_t APB1RSTR, APB2RSTR, _r1[2];
    volatile uint32_t AHB1ENR, AHB2ENR, _r2[2];
    volatile uint32_t APB1ENR, APB2ENR;
} rcc_t;
#define RCC ((rcc_t *)0x40023800u)
#define RCC_AHB1ENR_GPIOAEN (1u << 0)
#define RCC_AHB1ENR_GPIOBEN (1u << 1)
#define RCC_AHB1ENR_DMA1EN (1u << 21)
#define RCC_APB1ENR_TIM2EN (1u << 0)
#define RCC_APB1ENR_USART2EN (1u << 17)
#define RCC_APB1ENR_I2C1EN (1u << 21)

/* ---- GPIO ---- */
typedef struct {
    volatile uint32_t MODER, OTYPER, OSPEEDR, PUPDR, IDR, ODR, BSRR, LCKR, AFR[2];
} gpio_t;
#define GPIOA ((gpio_t *)0x40020000u)
#define GPIOB ((gpio_t *)0x40020400u)

/* ---- USART ---- */
typedef struct {
    volatile uint32_t SR, DR, BRR, CR1, CR2, CR3, GTPR;
} usart_t;
#define USART2 ((usart_t *)0x40004400u)
#define USART_SR_TC (1u << 6)
#define USART_SR_TXE (1u << 7)
#define USART_CR1_RE (1u << 2)
#define USART_CR1_TE (1u << 3)
#define USART_CR1_UE (1u << 13)
#define USART_CR3_DMAT (1u << 7)

/* ---- I2C ---- */
typedef struct {
    volatile uint32_t CR1, CR2, OAR1, OAR2, DR, SR1, SR2, CCR, TRISE, FLTR;
} i2c_t;
#define I2C1 ((i2c_t *)0x40005400u)
#define I2C_CR1_PE (1u << 0)
#define I2C_CR1_START (1u << 8)
#define I2C_CR1_STOP (1u << 9)
#define I2C_CR1_ACK (1u << 10)
#define I2C_CR1_POS (1u << 11)
#define I2C_CR1_SWRST (1u << 15)
#define I2C_CR2_ITERREN (1u << 8)
#define I2C_CR2_ITEVTEN (1u << 9)
#define I2C_CR2_ITBUFEN (1u << 10)
#define I2C_SR1_SB (1u << 0)
#define I2C_SR1_ADDR (1u << 1)
#define I2C_SR1_BTF (1u << 2)
#define I2C_SR1_RXNE (1u << 6)
#define I2C_SR1_TXE (1u << 7)
#define I2C_SR1_BERR (1u << 8)
#define I2C_SR1_ARLO (1u << 9)
#define I2C_SR1_AF (1u << 10)
#define I2C_SR1_OVR (1u << 11)

/* ---- TIM2 (general-purpose, 32-bit) ---- */
typedef struct {
    volatile uint32_t CR1, CR2, SMCR, DIER, SR, EGR, CCMR1, CCMR2, CCER, CNT, PSC, ARR;
} tim_t;
#define TIM2 ((tim_t *)0x40000000u)
#define TIM_CR1_CEN (1u << 0)
#define TIM_DIER_UIE (1u << 0)
#define TIM_SR_UIF (1u << 0)
#define TIM_EGR_UG (1u << 0)

/* ---- DMA1 ---- */
typedef struct {
    volatile uint32_t CR, NDTR, PAR, M0AR, M1AR, FCR;
} dma_stream_t;
typedef struct {
    volatile uint32_t LISR, HISR, LIFCR, HIFCR;
    dma_stream_t S[8];
} dma_t;
#define DMA1 ((dma_t *)0x40026000u)
#define DMA_SxCR_EN (1u << 0)
#define DMA_SxCR_TEIE (1u << 2)
#define DMA_SxCR_TCIE (1u << 4)
#define DMA_SxCR_DIR_M2P (1u << 6)
#define DMA_SxCR_MINC (1u << 10)
#define DMA_SxCR_CHSEL(n) ((uint32_t)(n) << 25)
/* Stream 6 flags live in HISR/HIFCR. */
#define DMA_HISR_TEIF6 (1u << 19)
#define DMA_HISR_TCIF6 (1u << 21)
#define DMA_HIFCR_ALL6 (0x3Du << 16)

/* ---- SysTick / NVIC (Cortex-M4 core) ---- */
#define SYST_CSR REG32(0xE000E010u)
#define SYST_RVR REG32(0xE000E014u)
#define SYST_CVR REG32(0xE000E018u)
#define NVIC_ISER(n) REG32(0xE000E100u + 4u * (n))
#define NVIC_IPR8(irq) (*(volatile uint8_t *)(0xE000E400u + (irq)))

static inline void nvic_enable(unsigned irq, uint8_t prio)
{
    NVIC_IPR8(irq) = (uint8_t)(prio << 4);
    NVIC_ISER(irq >> 5) = 1u << (irq & 31u);
}

/* IRQ numbers (RM0368 table 38). */
#define IRQ_DMA1_STREAM6 17u
#define IRQ_TIM2 28u
#define IRQ_I2C1_EV 31u
#define IRQ_I2C1_ER 32u

static inline void irq_disable(void) { __asm volatile("cpsid i" ::: "memory"); }
static inline void irq_enable(void) { __asm volatile("cpsie i" ::: "memory"); }
static inline void wfi(void) { __asm volatile("wfi"); }

#endif
