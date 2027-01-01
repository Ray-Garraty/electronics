/*
 * Hardware-free host runner for the real patched Grbl firmware
 * (docs/specs/cnc_sender_operator_control.md OC-9).
 *
 * UART RX/TX uses the firmware serial path on stdin/stdout. A separate
 * control socket carries only virtual-clock and physical-input control; it
 * never carries UART bytes and never invokes a firmware command handler.
 */
#define _XOPEN_SOURCE 700
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ucontext.h>
#include <unistd.h>

#include "grbl.h"

void grbl_main(void);
void isr_TIMER1_COMPA_vect(void);
void isr_SERIAL_UDRE(void);
void isr_SERIAL_RX(void);
void isr_LIMIT_INT_vect(void);
void __real_delay_ms(uint16_t ms);
void __real_serial_write(uint8_t data);

static ucontext_t fw_ctx;
static ucontext_t sched_ctx;
static unsigned char fw_stack[1024 * 1024];
static int control_fd = 3;
static unsigned char eeprom[1024];
static int eeprom_ready = 0;

static void eeprom_init(void) {
  if (!eeprom_ready) {
    memset(eeprom, 0xFF, sizeof(eeprom));
    eeprom_ready = 1;
  }
}

unsigned char eeprom_get_char(unsigned int addr) {
  eeprom_init();
  return addr < sizeof(eeprom) ? eeprom[addr] : 0xFF;
}

void eeprom_put_char(unsigned int addr, unsigned char value) {
  eeprom_init();
  if (addr < sizeof(eeprom)) {
    eeprom[addr] = value;
  }
}

void memcpy_to_eeprom_with_checksum(unsigned int destination, char *source, unsigned int size) {
  unsigned char checksum = 0;
  for (; size > 0; size--) {
    checksum = (unsigned char)((checksum << 1) || (checksum >> 7));
    checksum += (unsigned char)*source;
    eeprom_put_char(destination++, (unsigned char)*source++);
  }
  eeprom_put_char(destination, checksum);
}

int memcpy_from_eeprom_with_checksum(char *destination, unsigned int source, unsigned int size) {
  unsigned char data, checksum = 0;
  for (; size > 0; size--) {
    data = eeprom_get_char(source++);
    checksum = (unsigned char)((checksum << 1) || (checksum >> 7));
    checksum += data;
    *(destination++) = (char)data;
  }
  return checksum == eeprom_get_char(source);
}

static void pump_tx(void) {
  while (UCSR0B & (1 << UDRIE0)) {
    isr_SERIAL_UDRE();
    unsigned char byte = UDR0;
    ssize_t written = write(STDOUT_FILENO, &byte, 1);
    (void)written;
  }
}

static unsigned char stdin_buf[4096];
static size_t stdin_len = 0;
static size_t stdin_pos = 0;

static void feed_rx(void) {
  if (stdin_pos >= stdin_len) {
    ssize_t count = read(STDIN_FILENO, stdin_buf, sizeof(stdin_buf));
    if (count <= 0) {
      return;
    }
    stdin_len = (size_t)count;
    stdin_pos = 0;
  }
  while (stdin_pos < stdin_len) {
    if (!(UCSR0B & (1 << RXEN0))) {
      break;
    }
    if (serial_get_rx_buffer_available() == 0) {
      break;
    }
    UDR0 = stdin_buf[stdin_pos++];
    isr_SERIAL_RX();
  }
}

static void yield_to_sched(void) {
  swapcontext(&fw_ctx, &sched_ctx);
}

void __wrap_serial_write(uint8_t data) {
  __real_serial_write(data);
  pump_tx();
}

/*
 * --wrap cannot intercept calls inside the defining translation unit. Yield at
 * the real protocol/realtime and stepper-prep entry points instead.
 */
void __cyg_profile_func_enter(void *this_fn, void *call_site) {
  (void)call_site;
  if (this_fn == (void *)&protocol_exec_rt_system || this_fn == (void *)&st_prep_buffer) {
    yield_to_sched();
  }
}

void __cyg_profile_func_exit(void *this_fn, void *call_site) {
  (void)this_fn;
  (void)call_site;
}

uint16_t __wrap_delay_ms(uint16_t ms) {
  (void)ms;
  return 0;
}

static void fw_entry(void) {
  grbl_main();
  swapcontext(&fw_ctx, &sched_ctx);
}

static void start_fw(void) {
  getcontext(&fw_ctx);
  fw_ctx.uc_stack.ss_sp = fw_stack;
  fw_ctx.uc_stack.ss_size = sizeof(fw_stack);
  fw_ctx.uc_link = &sched_ctx;
  makecontext(&fw_ctx, fw_entry, 0);
}

static void run_fw_once(void) {
  swapcontext(&sched_ctx, &fw_ctx);
  feed_rx();
  pump_tx();
}

static void tick_once(void) {
  if (TIMSK1 & (1 << OCIE1A)) {
    isr_TIMER1_COMPA_vect();
  }
}

static char ctrl_line[256];
static size_t ctrl_len = 0;

static int read_control_line(void) {
  while (ctrl_len < sizeof(ctrl_line) - 1) {
    char ch;
    ssize_t count = read(control_fd, &ch, 1);
    if (count == 1) {
      if (ch == '\n') {
        ctrl_line[ctrl_len] = 0;
        ctrl_len = 0;
        return 1;
      }
      ctrl_line[ctrl_len++] = ch;
    } else if (count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
      return 0;
    } else {
      return -1;
    }
  }
  return 0;
}

static void send_state(const char *prefix) {
  char out[320];
  int pwm = (TCCR2A & (1 << COM2A1)) ? 1 : 0;
  snprintf(
      out,
      sizeof(out),
      "OK %sstate=%u suspend=%u pwm=%d probe=%u probe_cycle=%u probe_aborted=%u "
      "blocks=%u pinc=%u pinb=%u x=%ld y=%ld z=%ld\n",
      prefix,
      (unsigned)sys.state,
      (unsigned)sys.suspend,
      pwm,
      (unsigned)probe_get_state(),
      (unsigned)sys.probe_cycle,
      (unsigned)sys.probe_aborted,
      (unsigned)plan_get_block_buffer_count(),
      (unsigned)PINC,
      (unsigned)PINB,
      (long)sys_position[X_AXIS],
      (long)sys_position[Y_AXIS],
      (long)sys_position[Z_AXIS]);
  ssize_t written = write(control_fd, out, strlen(out));
  (void)written;
}

static void send_text(const char *text) {
  ssize_t written = write(control_fd, text, strlen(text));
  (void)written;
}

int main(void) {
  const char *env_fd = getenv("HOST_CTRL_FD");
  if (env_fd) {
    control_fd = atoi(env_fd);
  }
  int stdin_flags = fcntl(STDIN_FILENO, F_GETFL, 0);
  fcntl(STDIN_FILENO, F_SETFL, stdin_flags | O_NONBLOCK);
  fcntl(control_fd, F_SETFL, O_NONBLOCK);

  memset(&sys, 0, sizeof(sys));
  memset(&gc_state, 0, sizeof(gc_state));
  memset(&settings, 0, sizeof(settings));
  memset(eeprom, 0xFF, sizeof(eeprom));
  PINC = 0xFF;
  PIND = 0xFF;
  PINB = 0xFF;

  start_fw();
  run_fw_once();
  for (;;) {
    int result = read_control_line();
    if (result < 0) {
      break;
    }
    if (result == 0) {
      usleep(100);
      continue;
    }
    if (strcmp(ctrl_line, "QUIT") == 0) {
      send_text("OK\n");
      break;
    }
    if (strncmp(ctrl_line, "ADVANCE ", 8) == 0) {
      long ticks = strtol(ctrl_line + 8, NULL, 10);
      if (ticks < 0) {
        ticks = 0;
      }
      long done = 0;
      if (ticks > 0) {
        tick_once();
        done++;
      }
      run_fw_once();
      while (done < ticks) {
        tick_once();
        done++;
        run_fw_once();
      }
      char prefix[64];
      snprintf(prefix, sizeof(prefix), "advance=%ld ", done);
      send_state(prefix);
    } else if (strcmp(ctrl_line, "STATE") == 0) {
      send_state("");
    } else if (strncmp(ctrl_line, "PINC ", 5) == 0) {
      PINC = (uint8_t)strtoul(ctrl_line + 5, NULL, 0);
      send_text("OK\n");
    } else if (strncmp(ctrl_line, "PINB ", 5) == 0) {
      uint8_t previous = PINB;
      PINB = (uint8_t)strtoul(ctrl_line + 5, NULL, 0);
      if (previous != PINB) {
        isr_LIMIT_INT_vect();
      }
      send_text("OK\n");
    } else {
      send_text("ERR\n");
    }
  }
  return 0;
}
