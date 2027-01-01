#include <stdio.h>
#include <string.h>
#include <math.h>
#include "grbl.h"

void isr_TIMER1_COMPA_vect(void);
void __real_protocol_execute_realtime(void);
void __real_st_prep_buffer(void);

static int failures = 0;
static int ticks = 0;
static int soft_stop_pwm_violations = 0;
static int mid_stop_active = 0;
static int mid_stop_at_tick = -1;
static int mid_stop_ticks = 0;
static int rt_stop_next = 0;

#define CHECK(cond) do { if (!(cond)) { printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); failures++; } } while (0)
#define TICKS_PER_PREP 4

static void check_pwm_during_stop(void)
{
  if (sys.soft_stop && (TCCR2A & (1 << COM2A1))) { soft_stop_pwm_violations++; }
}

void __wrap_protocol_execute_realtime(void)
{
  if (rt_stop_next > 0) {
    rt_stop_next--;
    system_set_exec_soft_stop_flag();
  }
  __real_protocol_execute_realtime();
  check_pwm_during_stop();
}

void __wrap_st_prep_buffer(void)
{
  int i;
  __real_st_prep_buffer();
  if (TIMSK1 & (1 << OCIE1A)) {
    for (i = 0; i < TICKS_PER_PREP; i++) {
      if (!(TIMSK1 & (1 << OCIE1A))) { break; }
      isr_TIMER1_COMPA_vect();
      ticks++;
      if (mid_stop_active) { mid_stop_ticks++; }
      check_pwm_during_stop();
    }
  }
  if (mid_stop_active && mid_stop_at_tick >= 0 && mid_stop_ticks >= mid_stop_at_tick) {
    system_set_exec_soft_stop_flag();
    mid_stop_at_tick = -1;
  }
  check_pwm_during_stop();
}

static void init_fw(void)
{
  memset(&settings, 0, sizeof(settings));
  settings.steps_per_mm[X_AXIS] = 200.0;
  settings.steps_per_mm[Y_AXIS] = 200.0;
  settings.steps_per_mm[Z_AXIS] = 200.0;
  settings.max_rate[X_AXIS] = 500.0;
  settings.max_rate[Y_AXIS] = 500.0;
  settings.max_rate[Z_AXIS] = 500.0;
  settings.acceleration[X_AXIS] = 100.0;
  settings.acceleration[Y_AXIS] = 100.0;
  settings.acceleration[Z_AXIS] = 100.0;
  settings.max_travel[X_AXIS] = -200.0;
  settings.max_travel[Y_AXIS] = -200.0;
  settings.max_travel[Z_AXIS] = -200.0;
  settings.pulse_microseconds = 10;
  settings.stepper_idle_lock_time = 0xff;
  settings.junction_deviation = 0.01;
  settings.arc_tolerance = 0.002;
  settings.rpm_max = 12000.0;
  settings.rpm_min = 0.0;
  settings.flags = 0;

  UCSR0A = (1 << UDRE0);
  memset(&sys, 0, sizeof(sys));
  sys.state = STATE_IDLE;
  sys.f_override = 100;
  sys.r_override = 100;
  sys.spindle_speed_ovr = 100;
  sys_rt_exec_state = 0;
  sys_rt_exec_alarm = 0;
  sys_rt_exec_motion_override = 0;
  sys_rt_exec_accessory_override = 0;
  sys_rt_exec_limit = 0;
  sys_rt_exec_soft_stop = 0;
  sys_probe_state = 0;
  memset(sys_position, 0, sizeof(sys_position));
  memset(&gc_state, 0, sizeof(gc_state));

  spindle_init();
  stepper_init();
  plan_reset();
  st_reset();
  plan_sync_position();
  gc_sync_position();
  TCCR2A = 0;
  OCR2A = 0;
  PORTB = 0;
  DDRB = 0;
  ticks = 0;
  soft_stop_pwm_violations = 0;
  mid_stop_active = 0;
  mid_stop_at_tick = -1;
  mid_stop_ticks = 0;
  rt_stop_next = 0;
}

static void start_spindle_move(float x_target)
{
  float target[N_AXIS];
  plan_line_data_t pl;
  memset(&pl, 0, sizeof(pl));
  target[X_AXIS] = x_target;
  target[Y_AXIS] = 0.0;
  target[Z_AXIS] = 0.0;
  pl.feed_rate = 300.0;
  pl.condition = PL_COND_FLAG_SPINDLE_CW;
  pl.spindle_speed = 6000.0;
  sys.step_control = STEP_CONTROL_NORMAL_OP;
  uint8_t res = plan_buffer_line(target, &pl);
  CHECK(res == PLAN_OK);
  sys.state = STATE_CYCLE;
  sys_rt_exec_state = 0;
  system_clear_exec_soft_stop_flag();
  st_prep_buffer();
  st_wake_up();
}

static void run_realtime(int max_iter, int stop_at_pos)
{
  int i;
  for (i = 0; i < max_iter; i++) {
    if (sys.state == STATE_IDLE) { break; }
    if (stop_at_pos > 0 && sys_position[X_AXIS] >= stop_at_pos) { break; }
    __wrap_protocol_execute_realtime();
  }
}

static void clear_after_stop(void)
{
  sys.soft_stop = false;
  sys_rt_exec_state = 0;
}

static void assert_stopped_clean(void)
{
  CHECK(spindle_get_state() == SPINDLE_STATE_DISABLE);
  CHECK((TCCR2A & (1 << COM2A1)) == 0);
  CHECK((TIMSK1 & (1 << OCIE1A)) == 0);
  CHECK(sys_rt_exec_soft_stop == 0);
  CHECK(sys_rt_exec_alarm == 0);
  CHECK(sys.abort == 0);
  CHECK(sys.soft_stop == 1);
  CHECK(gc_state.modal.spindle == SPINDLE_DISABLE);
  CHECK(soft_stop_pwm_violations == 0);
  CHECK(plan_get_block_buffer_count() == 0);
}

static void stop_now(void)
{
  system_set_exec_soft_stop_flag();
  __wrap_protocol_execute_realtime();
}

/* 1: stop during an M3 cycle move: the reported bug. */
static void scenario_cycle_stop(void)
{
  printf("-- cycle stop\n");
  init_fw();
  start_spindle_move(10.0);
  run_realtime(2000, 600);
  CHECK(sys.state == STATE_CYCLE);
  CHECK(spindle_get_state() == SPINDLE_STATE_CW);
  CHECK((TCCR2A & (1 << COM2A1)) != 0);
  CHECK(sys_position[X_AXIS] > 0 && sys_position[X_AXIS] < 2000);

  stop_now();

  assert_stopped_clean();
  CHECK(sys_position[X_AXIS] > 0 && sys_position[X_AXIS] < 2000);
  /* Planner/stepper/gcode positions stay step-exact (no position loss). */
  CHECK(fabs(gc_state.position[X_AXIS] - sys_position[X_AXIS] / 200.0) < 0.002);
  /* No new timer interrupts can re-enable the output. */
  check_pwm_during_stop();
  CHECK(soft_stop_pwm_violations == 0);

  clear_after_stop();
  /* A resumed G1 without a new M3 must not restore PWM. */
  {
    float target[N_AXIS] = {12.0, 0.0, 0.0};
    plan_line_data_t pl;
    memset(&pl, 0, sizeof(pl));
    pl.feed_rate = 300.0;
    pl.condition = gc_state.modal.spindle;
    pl.spindle_speed = 0.0;
    CHECK(plan_buffer_line(target, &pl) == PLAN_OK);
    sys.state = STATE_CYCLE;
    st_prep_buffer();
    st_wake_up();
    run_realtime(200, 2200);
    CHECK(spindle_get_state() == SPINDLE_STATE_DISABLE);
    CHECK((TCCR2A & (1 << COM2A1)) == 0);
    /* let it finish */
    run_realtime(5000, -1);
    clear_after_stop();
  }
  /* A new M3 restores the spindle for the next move. */
  {
    float target[N_AXIS] = {14.0, 0.0, 0.0};
    plan_line_data_t pl;
    gc_state.modal.spindle = SPINDLE_ENABLE_CW;
    gc_state.spindle_speed = 6000.0;
    spindle_sync(SPINDLE_ENABLE_CW, 6000.0);
    memset(&pl, 0, sizeof(pl));
    pl.feed_rate = 300.0;
    pl.condition = gc_state.modal.spindle;
    pl.spindle_speed = gc_state.spindle_speed;
    CHECK(plan_buffer_line(target, &pl) == PLAN_OK);
    sys.state = STATE_CYCLE;
    st_prep_buffer();
    st_wake_up();
    run_realtime(200, (int)sys_position[X_AXIS] + 50);
    CHECK(spindle_get_state() == SPINDLE_STATE_CW);
    CHECK((TCCR2A & (1 << COM2A1)) != 0);
  }
}

/* 2: stop during JOG motion. */
static void scenario_jog_stop(void)
{
  printf("-- jog stop\n");
  init_fw();
  start_spindle_move(10.0);
  sys.state = STATE_JOG;
  run_realtime(2000, 600);
  CHECK(spindle_get_state() == SPINDLE_STATE_CW);
  CHECK(sys_position[X_AXIS] > 0);

  stop_now();

  CHECK(sys.state == STATE_IDLE);
  assert_stopped_clean();
  CHECK(sys_position[X_AXIS] > 0);
}

/* 3: stop while feed hold is active. */
static void scenario_hold_stop(void)
{
  printf("-- hold stop\n");
  init_fw();
  start_spindle_move(10.0);
  run_realtime(2000, 600);
  CHECK(spindle_get_state() == SPINDLE_STATE_CW);
  system_set_exec_state_flag(EXEC_FEED_HOLD);
  run_realtime(200, -1);
  /* Feed hold may need one realtime pass to enter HOLD. */
  {
    int i;
    for (i = 0; i < 50 && sys.state != STATE_HOLD; i++) {
      __wrap_protocol_execute_realtime();
    }
  }
  CHECK(sys.state == STATE_HOLD);
  CHECK(spindle_get_state() == SPINDLE_STATE_CW);

  stop_now();

  CHECK(sys.state == STATE_IDLE);
  assert_stopped_clean();
  CHECK(sys_position[X_AXIS] > 0);
}

/* 3b: stop while the main loop is suspended in feed hold.
 * protocol_exec_rt_suspend() loops on protocol_exec_rt_system() only, so a soft stop
 * pending while suspended must be serviced by protocol_exec_rt_system(). */
static void scenario_hold_suspend_stop(void)
{
  printf("-- hold suspend stop\n");
  init_fw();
  start_spindle_move(10.0);
  run_realtime(2000, 600);
  CHECK(spindle_get_state() == SPINDLE_STATE_CW);
  system_set_exec_state_flag(EXEC_FEED_HOLD);
  run_realtime(200, -1);
  {
    int i;
    for (i = 0; i < 50 && sys.state != STATE_HOLD; i++) {
      __wrap_protocol_execute_realtime();
    }
  }
  CHECK(sys.state == STATE_HOLD);
  CHECK(spindle_get_state() == SPINDLE_STATE_CW);
  sys.suspend |= SUSPEND_HOLD_COMPLETE;

  system_set_exec_soft_stop_flag();
  protocol_exec_rt_system();

  CHECK(sys.state == STATE_IDLE);
  CHECK(sys.suspend == SUSPEND_DISABLE);
  assert_stopped_clean();
}

/* 4: stop while IDLE with manual M3 on: spindle must stop, nothing else changes. */
static void scenario_idle_stop(void)
{
  printf("-- idle stop\n");
  init_fw();
  int32_t pos_before = sys_position[X_AXIS];
  spindle_sync(SPINDLE_ENABLE_CW, 6000.0);
  gc_state.modal.spindle = SPINDLE_ENABLE_CW;
  sys.spindle_speed = 6000.0;
  CHECK(spindle_get_state() == SPINDLE_STATE_CW);

  stop_now();

  CHECK(sys.state == STATE_IDLE);
  assert_stopped_clean();
  CHECK(sys_position[X_AXIS] == pos_before);
}

/* 5: stop while ALARM: alarm and position preserved, spindle off. */
static void scenario_alarm_stop(void)
{
  printf("-- alarm stop\n");
  init_fw();
  sys.state = STATE_ALARM;
  int32_t pos_before = sys_position[X_AXIS];
  spindle_sync(SPINDLE_ENABLE_CW, 6000.0);
  gc_state.modal.spindle = SPINDLE_ENABLE_CW;
  sys.spindle_speed = 6000.0;
  CHECK(spindle_get_state() == SPINDLE_STATE_CW);

  stop_now();

  assert_stopped_clean();
  CHECK(sys.state == STATE_ALARM);
  CHECK(sys_position[X_AXIS] == pos_before);
}

/* 6: stop during homing: Idle, no Alarm, position preserved, spindle off. */
static void scenario_homing_stop(void)
{
  printf("-- homing stop\n");
  init_fw();
  settings.max_travel[X_AXIS] = -1.0;
  settings.max_travel[Y_AXIS] = -1.0;
  settings.max_travel[Z_AXIS] = -1.0;
  settings.homing_seek_rate = 500.0;
  settings.homing_feed_rate = 100.0;
  settings.homing_dir_mask = 0;
  settings.homing_pulloff = 1.0;
  spindle_sync(SPINDLE_ENABLE_CW, 6000.0);
  gc_state.modal.spindle = SPINDLE_ENABLE_CW;
  sys.spindle_speed = 6000.0;
  sys.state = STATE_HOMING;
  mid_stop_active = 1;
  mid_stop_ticks = 0;
  mid_stop_at_tick = 60;

  limits_go_home(HOMING_CYCLE_0);

  mid_stop_active = 0;
  CHECK(sys.state == STATE_IDLE);
  CHECK(sys_rt_exec_soft_stop == 0);
  CHECK(sys_rt_exec_alarm == 0);
  CHECK(sys.abort == 0);
  CHECK(sys.soft_stop == 1);
  CHECK(spindle_get_state() == SPINDLE_STATE_DISABLE);
  CHECK((TCCR2A & (1 << COM2A1)) == 0);
  CHECK(gc_state.modal.spindle == SPINDLE_DISABLE);
  CHECK(soft_stop_pwm_violations == 0);
  CHECK(plan_get_block_buffer_count() == 0);
  CHECK(sys_position[X_AXIS] != 0 || sys_position[Y_AXIS] != 0 || sys_position[Z_AXIS] != 0);
  printf("   homing stopped at x=%d y=%d z=%d after %d ticks\n",
         (int)sys_position[X_AXIS], (int)sys_position[Y_AXIS], (int)sys_position[Z_AXIS], mid_stop_ticks);
}

/* 7: stop during a real G38.x probe cycle: probe aborted, no Alarm, spindle off. */
static void scenario_probe_stop(void)
{
  printf("-- probe stop\n");
  init_fw();
  settings.flags |= BITFLAG_INVERT_PROBE_PIN;
  spindle_sync(SPINDLE_ENABLE_CW, 6000.0);
  gc_state.modal.spindle = SPINDLE_ENABLE_CW;
  sys.spindle_speed = 6000.0;
  float target[N_AXIS] = {0.0, 0.0, -10.0};
  plan_line_data_t pl;
  memset(&pl, 0, sizeof(pl));
  pl.feed_rate = 300.0;
  pl.condition = PL_COND_FLAG_SPINDLE_CW;
  pl.spindle_speed = 6000.0;

  mid_stop_active = 1;
  mid_stop_ticks = 0;
  mid_stop_at_tick = 60;
  uint8_t result = mc_probe_cycle(target, &pl, 0);
  mid_stop_active = 0;

  CHECK(result == GC_PROBE_ABORT);
  CHECK(sys.state == STATE_IDLE);
  assert_stopped_clean();
  CHECK(sys.probe_aborted == false);
  CHECK(sys.probe_cycle == false);
  CHECK(sys_probe_state == PROBE_OFF);
  CHECK(sys_position[Z_AXIS] != 0);
}


/* 8: stop while gc_execute_line/mc_line is planning the current G1 block.
 * The line handler must not keep the stale pl_data (modal spindle CW) and
 * queue it after the soft-stop already disabled the spindle. */
static void scenario_line_stop(void)
{
  printf("-- line stop\n");
  init_fw();
  gc_init();
  spindle_sync(SPINDLE_ENABLE_CW, 6000.0);
  gc_state.modal.spindle = SPINDLE_ENABLE_CW;
  gc_state.spindle_speed = 6000.0;
  gc_state.feed_rate = 300.0;
  gc_state.modal.motion = MOTION_MODE_LINEAR;
  CHECK(spindle_get_state() == SPINDLE_STATE_CW);
  CHECK((TCCR2A & (1 << COM2A1)) != 0);

  rt_stop_next = 1;
  uint8_t status = gc_execute_line("G21G90G94G1X10.0Y0.0Z0.0F300");
  CHECK(status == STATUS_OK);
  /* Main loop's post-parse checkpoint: auto-cycle-start and realtime. */
  protocol_auto_cycle_start();
  __wrap_protocol_execute_realtime();

  assert_stopped_clean();
  CHECK(sys_position[X_AXIS] == 0);
  clear_after_stop();
}

/* 9: stop while an M3 line is blocked in protocol_buffer_synchronize().
 * spindle_sync must not apply the stale CW state after the soft stop, and the
 * line handler must not leave spindle CW in the modal state. */
static void scenario_m3_stop(void)
{
  printf("-- m3 stop\n");
  init_fw();
  gc_init();
  rt_stop_next = 1;
  uint8_t status = gc_execute_line("M3S6000");
  CHECK(status == STATUS_OK);
  protocol_auto_cycle_start();
  __wrap_protocol_execute_realtime();
  assert_stopped_clean();
  clear_after_stop();
}

int main(void)
{
  scenario_cycle_stop();
  scenario_jog_stop();
  scenario_hold_stop();
  scenario_hold_suspend_stop();
  scenario_idle_stop();
  scenario_alarm_stop();
  scenario_homing_stop();
  scenario_probe_stop();
  scenario_line_stop();
  scenario_m3_stop();

  if (failures) { printf("RESULT: FAIL (%d)\n", failures); return 1; }
  printf("RESULT: PASS\n");
  return 0;
}
