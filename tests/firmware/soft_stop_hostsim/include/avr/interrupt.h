#ifndef HOSTSIM_AVR_INTERRUPT_H
#define HOSTSIM_AVR_INTERRUPT_H
#define ISR(vector, ...) void isr_##vector(void)
#define EMPTY_INTERRUPT(vector) void isr_##vector(void) {}
#define sei() ((void)0)
#define cli() ((void)0)
#endif
