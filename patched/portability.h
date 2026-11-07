/* SPDX-License-Identifier: GPL-3.0-or-later; package adapter, 2026-10-17. */
#ifndef FTALAT_PORTABILITY_H
#define FTALAT_PORTABILITY_H
#ifndef NB_WAIT_MIN_US
#define NB_WAIT_MIN_US 0
#endif
#ifndef FTALAT_WALL_SECONDS
#define FTALAT_WALL_SECONDS 3600
#endif
static inline double ftalat_cycles_khz(unsigned long long cycles, unsigned long long elapsed_us) {
    return elapsed_us ? (double)cycles * 1000.0 / (double)elapsed_us : 0.0;
}
/* A zero lower bound means the noisy calibration cannot define a relative return window. */
static inline int ftalat_calibration_separated(unsigned long lo1, unsigned long hi1,
                                              unsigned long lo2, unsigned long hi2) {
    return lo1 > 0 && lo2 > 0 && lo1 <= hi1 && lo2 <= hi2 && (hi1 < lo2 || hi2 < lo1);
}
extern unsigned int ftalat_core_id;
void ftalat_port_init(unsigned int cpu);
void ftalat_failure_snapshot(const char *phase, unsigned int cpu);
void ftalat_abort(const char *message) __attribute__((noreturn));
unsigned long long ftalat_monotonic_us(void);
#endif
