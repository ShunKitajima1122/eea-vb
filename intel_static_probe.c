/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <errno.h>
#include <inttypes.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "patched/loop.h"

enum { WINDOWS = 20, SAMPLES = 1000 };

static void fail(const char *what) { perror(what); exit(1); }

static uint64_t now(clockid_t clock_id) {
    struct timespec value;
    if (clock_gettime(clock_id, &value)) fail("clock_gettime");
    return (uint64_t)value.tv_sec * 1000000000ULL + (uint64_t)value.tv_nsec;
}

static uint64_t cycles(void) {
    uint64_t value;
    if (read(4, &value, sizeof(value)) != sizeof(value)) fail("cycles read");
    return value;
}

static int compare(const void *a, const void *b) {
    unsigned long x = *(const unsigned long *)a, y = *(const unsigned long *)b;
    return (x > y) - (x < y);
}

static void read_attr(const char *policy, const char *name, char *out, size_t size) {
    char path[4096];
    if (snprintf(path, sizeof(path), "%s/%s", policy, name) >= (int)sizeof(path)) exit(1);
    FILE *file = fopen(path, "r");
    if (!file || !fgets(out, (int)size, file)) fail("read CPUFreq attribute");
    fclose(file);
    out[strcspn(out, "\r\n")] = '\0';
}

int main(int argc, char **argv) {
    if (argc != 5 || getuid() == 0 || geteuid() == 0) return 1;
    char *end;
    unsigned long cpu = strtoul(argv[1], &end, 10);
    if (*end || cpu >= CPU_SETSIZE) return 1;
    unsigned long requested = strtoul(argv[2], &end, 10);
    if (*end || !requested) return 1;
    cpu_set_t mask;
    CPU_ZERO(&mask); CPU_SET(cpu, &mask);
    if (sched_setaffinity(0, sizeof(mask), &mask)) fail("affinity");
    FILE *samples = fopen(argv[4], "w");
    if (!samples) fail("samples file");
    alarm(30);
    if (lseek(3, 0, SEEK_SET) < 0) fail("frequency seek");
    char text[32];
    int bytes = snprintf(text, sizeof(text), "%lu", requested);
    if (write(3, text, (size_t)bytes) != bytes) fail("frequency write");
    uint64_t warm_end = now(CLOCK_MONOTONIC_RAW) + 2000000000ULL;
    while (now(CLOCK_MONOTONIC_RAW) < warm_end)
        for (unsigned i = 0; i < 1000; i++) (void)loop();
    fprintf(stderr, "STATIC_READY cpu=%lu requested_khz=%lu uid=%u scheduler=%d\n",
            cpu, requested, (unsigned)getuid(), sched_getscheduler(0));
    fflush(stderr);
    puts("window,requested_khz,begin_ns,end_ns,wall_ns,thread_cpu_ns,cycles,thread_cpu_fraction,cycles_wall_khz,cycles_thread_khz,tsc_mean,tsc_median,tsc_q1,tsc_q3,tsc_min,tsc_max,governor,readback_khz");
    fputs("window,sample,tsc_ticks\n", samples);
    for (unsigned window = 0; window < WINDOWS; window++) {
        unsigned long ticks[SAMPLES];
        uint64_t w0 = now(CLOCK_MONOTONIC_RAW), t0 = now(CLOCK_THREAD_CPUTIME_ID), c0 = cycles();
        for (unsigned i = 0; i < SAMPLES; i++) ticks[i] = loop();
        while (now(CLOCK_MONOTONIC_RAW) - w0 < 500000000ULL)
            for (unsigned i = 0; i < 1000; i++) (void)loop();
        uint64_t c1 = cycles(), t1 = now(CLOCK_THREAD_CPUTIME_ID), w1 = now(CLOCK_MONOTONIC_RAW);
        if (c1 <= c0 || t1 <= t0 || w1 <= w0) return 1;
        long double sum = 0;
        for (unsigned i = 0; i < SAMPLES; i++) {
            sum += ticks[i];
            fprintf(samples, "%u,%u,%lu\n", window, i, ticks[i]);
        }
        qsort(ticks, SAMPLES, sizeof(*ticks), compare);
        char governor[64], readback[64];
        read_attr(argv[3], "scaling_governor", governor, sizeof(governor));
        read_attr(argv[3], "scaling_setspeed", readback, sizeof(readback));
        printf("%u,%lu,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64
               ",%.6Lf,%.3Lf,%.3Lf,%.6Lf,%.3Lf,%lu,%lu,%lu,%lu,%s,%s\n",
               window, requested, w0, w1, w1-w0, t1-t0, c1-c0,
               (long double)(t1-t0)/(w1-w0), (long double)(c1-c0)*1e6L/(w1-w0),
               (long double)(c1-c0)*1e6L/(t1-t0), sum/SAMPLES,
               ((long double)ticks[499]+ticks[500])/2, ticks[249], ticks[749], ticks[0], ticks[999], governor, readback);
        fflush(stdout); fflush(samples);
        if (ferror(stdout) || ferror(samples)) return 1;
    }
    if (fclose(samples)) fail("samples close");
    alarm(0);
    return 0;
}
