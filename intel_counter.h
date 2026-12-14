/* SPDX-License-Identifier: GPL-3.0-or-later */
#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <linux/perf_event.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

/* Preserve the author's dependency chain and TSC boundaries in strict C11. */
#define asm __asm__
#include "patched/loop.h"
#undef asm
extern inline unsigned long loop();

struct loop_sample {
    uint64_t begin, end, ticks;
};

struct sample {
    uint64_t wall, thread, cycles, cost, enabled, running;
    int valid;
};

static struct perf_event_mmap_page *pmu;
static void fail(const char *message)
{
    perror(message);
    exit(1);
}

static uint64_t now(clockid_t clock)
{
    struct timespec t;
    if (clock_gettime(clock, &t))
        fail("clock_gettime");
    return (uint64_t)t.tv_sec * 1000000000 + (uint64_t)t.tv_nsec;
}

static void wait_until(uint64_t due)
{
    while (now(CLOCK_MONOTONIC_RAW) < due)
        __asm__ volatile("pause");
}

/* Read the inherited task-local perf event. Metadata is sampled with the
 * kernel's sequence counter, so an unscheduled/multiplexed interval is visible. */
static struct sample sample_counter(void)
{
    struct sample s = {0};
    uint64_t begin = now(CLOCK_MONOTONIC_RAW);
    for (int attempt = 0; pmu && attempt < 3; ++attempt) {
        unsigned seq = __atomic_load_n(&pmu->lock, __ATOMIC_ACQUIRE);
        if (seq & 1)
            continue;
        unsigned index = pmu->index;
        uint64_t offset = (uint64_t)pmu->offset;
        unsigned width = pmu->pmc_width;
        s.enabled = pmu->time_enabled;
        s.running = pmu->time_running;
        if (pmu->cap_user_rdpmc && index && width && width <= 64) {
            unsigned lo, hi;
            __asm__ volatile("lfence; rdpmc; lfence" : "=a"(lo), "=d"(hi)
                             : "c"(index - 1) : "memory");
            uint64_t value = ((uint64_t)hi << 32) | lo;
            unsigned shift = 64 - width;
            s.cycles = offset + (uint64_t)((int64_t)(value << shift) >> shift);
        } else {
            break;
        }
        __atomic_thread_fence(__ATOMIC_ACQ_REL);
        if (seq == __atomic_load_n(&pmu->lock, __ATOMIC_RELAXED)) {
            s.valid = index != 0;
            break;
        }
    }
    if (!s.valid) {
        uint64_t result[3];
        if (read(4, result, sizeof(result)) == sizeof(result)) {
            s.cycles = result[0];
            s.enabled = result[1];
            s.running = result[2];
            s.valid = s.running != 0;
        }
    }
    uint64_t end = now(CLOCK_MONOTONIC_RAW);
    s.wall = begin + (end - begin) / 2;
    s.cost = end - begin;
    s.thread = now(CLOCK_THREAD_CPUTIME_ID);
    return s;
}

static unsigned number(const char *input, unsigned max)
{
    char *end;
    errno = 0;
    unsigned long n = strtoul(input, &end, 10);
    if (errno || end == input || *end || n > max) {
        fprintf(stderr, "Invalid argument: %s\n", input);
        exit(2);
    }
    return (unsigned)n;
}
