#ifndef HOSTSIM_AVR_IO_H
#define HOSTSIM_AVR_IO_H
#include <stdint.h>
extern volatile uint8_t PORTB, PORTC, PORTD;
extern volatile uint8_t DDRB, DDRC, DDRD;
extern volatile uint8_t PINB, PINC, PIND;
extern volatile uint8_t TCCR0A, TCCR0B, TCNT0, OCR0A, OCR0B, TIMSK0, TIFR0;
extern volatile uint8_t TCCR1A, TCCR1B, TCCR1C, TCNT1L, TCNT1H, OCR1AL, OCR1AH, OCR1BL, OCR1BH, ICR1L, ICR1H, TIMSK1, TIFR1;
extern volatile uint8_t TCCR2A, TCCR2B, TCNT2, OCR2A, OCR2B, TIMSK2, TIFR2, ASSR;
extern volatile uint8_t UCSR0A, UCSR0B, UCSR0C, UBRR0L, UBRR0H, UDR0, UDRIE0;
extern volatile uint8_t EECR, EEDR, EEARL, EEARH;
extern volatile uint8_t SREG, SPMCSR, MCUSR, MCUCR, WDTCSR;
extern volatile uint8_t PCICR, PCIFR, PCMSK0, PCMSK1, PCMSK2, EIMSK, EIFR, EICRA;
extern volatile uint8_t GTCCR;
// 16-bit combined aliases are awkward on host: grbl uses 16-bit names for some
#define OCR1A (*(volatile uint16_t *)&hostsim_OCR1A)
extern volatile uint16_t hostsim_OCR1A;
#define ICR1 (*(volatile uint16_t *)&hostsim_ICR1)
extern volatile uint16_t hostsim_ICR1;
#define TCNT1 (*(volatile uint16_t *)&hostsim_TCNT1)
extern volatile uint16_t hostsim_TCNT1;
#define EEAR (*(volatile uint16_t *)&hostsim_EEAR)
extern volatile uint16_t hostsim_EEAR;
#define UBRR0 (*(volatile uint16_t *)&hostsim_UBRR0)
extern volatile uint16_t hostsim_UBRR0;
#define ADC (*(volatile uint16_t *)&hostsim_ADC)
extern volatile uint16_t hostsim_ADC;
// bit positions
#define CS00 0
#define CS01 1
#define CS02 2
#define CS10 0
#define CS11 1
#define CS12 2
#define CS20 0
#define CS21 1
#define CS22 2
#define WGM00 0
#define WGM01 1
#define WGM02 3
#define WGM10 0
#define WGM11 1
#define WGM12 3
#define WGM13 4
#define COM0A0 6
#define COM0A1 7
#define COM0B0 4
#define COM0B1 5
#define COM1A0 6
#define COM1A1 7
#define COM1B0 4
#define COM1B1 5
#define COM2A0 6
#define COM2A1 7
#define COM2B0 4
#define COM2B1 5
#define TOIE0 0
#define OCIE0A 1
#define OCIE0B 2
#define TOIE1 0
#define OCIE1A 1
#define OCIE1B 2
#define ICIE1 5
#define TOIE2 0
#define OCIE2A 1
#define OCIE2B 2
#define OCF0A 1
#define OCF0B 2
#define OCF1A 1
#define OCF1B 2
#define ICF1 5
#define OCF2A 1
#define OCF2B 2
#define ICNC1 7
#define ICES1 6
#define WGM20 0
#define WGM21 1
#define WGM22 3
#define FOC0A 7
#define FOC0B 6
#define FOC1A 7
#define FOC1B 6
#define FOC2A 7
#define FOC2B 6
#define RXEN0 4
#define TXEN0 3
#define RXCIE0 7
#define UDRIE 5
#define UDRE0 5
#define TXC0 6
#define RXC0 7
#define U2X0 1
#define UCSZ00 1
#define UCSZ01 2
#define UCSZ02 2
#define UPM00 4
#define UPM01 5
#define USBS0 3
#define URSEL 7
#define EERE 0
#define EEPE 1
#define EEMPE 2
#define EERIE 3
#define EERE_ 0
#define EEWE 1
#define EEMWE 2
#define WDIE 6
#define WDE 3
#define WDP0 0
#define WDP1 1
#define WDP2 2
#define WDP3 5
#define WDCE 4
#define WDRF 3
#define BORF 2
#define EXTRF 1
#define PORF 0
#define PCIE0 0
#define PCIE1 1
#define PCIE2 2
#define PCIF0 0
#define PCIF1 1
#define PCIF2 2
#define INT0 0
#define INT1 1
#define ISC00 0
#define ISC01 1
#define ISC10 0
#define ISC11 1
#define PB0 0
#define PB1 1
#define PB2 2
#define PB3 3
#define PB4 4
#define PB5 5
#define PC0 0
#define PC1 1
#define PC2 2
#define PC3 3
#define PC4 4
#define PC5 5
#define PD0 0
#define PD1 1
#define PD2 2
#define PD3 3
#define PD4 4
#define PD5 5
#define PD6 6
#define PD7 7
#define PUD 4
#define IVCE 0
#define IVSEL 1
#define SPIE 7
#define SPE 6
#define MSTR 4
#define SPR00 0
#define SPR01 1
#define SPR10 2
#define SPR11 3
#define TWIE 0
#define TWEN 2
#define TWEA 6
#define TWSTA 5
#define TWSTO 4
#define TWWC 3
#define TWINT 7
#define TWGCE 0
#define WCOL 3
#define TWPS0 0
#define TWPS1 1
#define SPMEN 0
#define SELFPRGEN 0
#define PGERS 1
#define PGWRT 2
#define BLBSET 3
#define RWWSRE 4
#define RWWSB 6
#define SPMIE 7
#define SIGRD 5
#define RWW 3
#define ADEN 7
#define ADSC 6
#define ADATE 5
#define ADIF 4
#define ADIE 3
#define ADPS0 0
#define ADPS1 1
#define ADPS2 2
#define ADLAR 5
#define REFS0 6
#define REFS1 7
#define MUX0 0
#define MUX1 1
#define MUX2 2
#define MUX3 3
#endif
