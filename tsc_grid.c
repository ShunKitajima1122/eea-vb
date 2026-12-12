// SPDX-License-Identifier: GPL-3.0-or-later
// Inspect absolute instruction results without ftalat, frequency requests or scaling.
#define _GNU_SOURCE
#include <sched.h>
#include <stdio.h>
#include <unistd.h>
#include <x86intrin.h>

enum { N = 4096 };
static unsigned long long data[2][N];

int main(void) {
    cpu_set_t mask;
    if (!getuid() || !geteuid() || sched_getscheduler(0) != SCHED_OTHER ||
        sched_getaffinity(0, sizeof(mask), &mask) || CPU_COUNT(&mask) != 1) {
        fputs("Run as a normal user under taskset -c CPU with SCHED_OTHER.\n", stderr);
        return 1;
    }
    int cpu = sched_getcpu();
    alarm(3);
    for (int mode = 0; mode < 2; ++mode) {
        unsigned aux;
        for (int i = 0; i < N; ++i) {
            for (int j = 0; j < (i % 64); ++j) __asm__ volatile("nop");
            _mm_lfence();
            data[mode][i] = mode ? __rdtscp(&aux) : __rdtsc();
            _mm_lfence();
        }
    }
    if (cpu < 0 || sched_getcpu() != cpu) return 1;
    puts("cpu,instruction,index,nops,tsc");
    for (int mode = 0; mode < 2; ++mode)
        for (int i = 0; i < N; ++i)
            printf("%d,%s,%d,%d,%llu\n", cpu, mode ? "RDTSCP" : "RDTSC", i, i%64, data[mode][i]);
    return fclose(stdout) != 0;
}
