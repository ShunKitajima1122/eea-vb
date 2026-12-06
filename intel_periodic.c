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

enum { LOW = 1500000, MID = 2200000, HIGH = 2800000 };
enum { MAX_REQUESTS = 10000, MAX_WINDOWS = 21000, MAX_LOOPS = 524288 };
enum { WAIT_NS = 20000000, RUN_NS = 100000000 };
enum mode { FIXED_LOW, FIXED_HIGH, REPEAT_LOW, REPEAT_HIGH, ALTERNATE, FIXED_MID };

struct request {
    uint64_t due, begin, end;
    unsigned khz;
    int status;
};
struct sample {
    uint64_t wall, thread, cycles, cost, enabled, running;
    int valid;
};

struct loop_sample {
    uint64_t begin, end, ticks;
};

static struct request requests[MAX_REQUESTS];
static struct loop_sample loops[MAX_LOOPS];
static struct sample samples[MAX_WINDOWS];
static struct perf_event_mmap_page *pmu;
static atomic_int ready;

struct run {
    enum mode mode;
    uint64_t period, start, finish;
    size_t requests;
    int error;
};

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

static int set_frequency(unsigned khz)
{
    const char *value = khz == LOW ? "1500000" : khz == MID ? "2200000" : "2800000";
    if (lseek(3, 0, SEEK_SET) < 0)
        return errno;
    ssize_t written = write(3, value, 7);
    return written == 7 ? 0 : written < 0 ? errno : EIO;
}

static void *send_requests(void *arg)
{
    struct run *run = arg;
    unsigned initial = run->mode == FIXED_HIGH || run->mode == REPEAT_HIGH ? HIGH : LOW;
    if (run->mode == FIXED_MID)
        initial = MID;
    run->error = set_frequency(initial);
    run->start = now(CLOCK_MONOTONIC_RAW) + WAIT_NS;
    run->finish = run->start + RUN_NS;
    atomic_store(&ready, run->error ? -1 : 1);
    if (run->error || run->mode == FIXED_LOW || run->mode == FIXED_HIGH || run->mode == FIXED_MID)
        return NULL;

    for (size_t i = 0; i < run->requests; ++i) {
        struct request *r = &requests[i];
        r->due = run->start + i * run->period;
        r->khz = run->mode == ALTERNATE && i % 2 == 0 ? HIGH : initial;
        wait_until(r->due);
        uint64_t start = now(CLOCK_MONOTONIC_RAW);
        if (start >= r->due + run->period) {
            r->status = -1; /* Expired slot. Never send a catch-up burst. */
            continue;
        }
        r->begin = start;
        r->status = set_frequency(r->khz);
        r->end = now(CLOCK_MONOTONIC_RAW);
        if (r->status) {
            run->error = r->status;
            break;
        }
    }
    return NULL;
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

int main(int argc, char **argv)
{
    if (argc != 5 || !getuid() || !geteuid()) {
        fputs("Usage under the unprivileged guardian child: intel_periodic CPU MODE PERIOD_US WINDOW_US (0=instruction loop)\n",
              stderr);
        return 2;
    }
    unsigned cpu = number(argv[1], CPU_SETSIZE - 1);
    unsigned mode = number(argv[2], FIXED_MID);
    unsigned period = number(argv[3], 2000);
    unsigned window = number(argv[4], 10);
    if (period < 10 || (window != 0 && window != 5 && window != 10) || period < 2 * window)
        return 2;

    alarm(4);
    cpu_set_t controller, target;
    if (sched_getaffinity(0, sizeof(controller), &controller))
        fail("controller affinity");
    if (CPU_COUNT(&controller) != 1 || CPU_ISSET(cpu, &controller)) {
        fputs("Guardian did not select a separate controller CPU\n", stderr);
        return 1;
    }
    if (window) {
        long page_size = sysconf(_SC_PAGESIZE);
        if (page_size <= 0)
            fail("page size");
        pmu = mmap(NULL, (size_t)page_size, PROT_READ, MAP_SHARED, 4, 0);
        if (pmu == MAP_FAILED)
            pmu = NULL;
        memset(samples, 0, sizeof(samples));
    } else {
        memset(loops, 0, sizeof(loops));
    }
    memset(requests, 0, sizeof(requests));
    struct run run = {.mode = (enum mode)mode, .period = (uint64_t)period * 1000,
                      .requests = RUN_NS / ((uint64_t)period * 1000)};
    pthread_t sender;
    int error = pthread_create(&sender, NULL, send_requests, &run);
    if (error) {
        errno = error;
        fail("pthread_create");
    }
    CPU_ZERO(&target);
    CPU_SET(cpu, &target);
    if (sched_setaffinity(0, sizeof(target), &target))
        fail("target affinity");
    int state;
    while ((state = atomic_load(&ready)) == 0)
        __asm__ volatile("pause");
    if (state < 0) {
        pthread_join(sender, NULL);
        errno = run.error;
        fail("initial frequency request");
    }

    size_t count = 0;
    uint64_t step = (uint64_t)window * 1000;
    wait_until(run.start);
    if (window) {
        samples[count++] = sample_counter();
        for (uint64_t due = run.start + step; due <= run.finish && count < MAX_WINDOWS;
             due += step) {
            if (now(CLOCK_MONOTONIC_RAW) >= due + step)
                continue; /* A scheduling gap becomes a long, invalid window. */
            wait_until(due);
            samples[count++] = sample_counter();
        }
    } else {
        while (count < MAX_LOOPS) {
            uint64_t begin = now(CLOCK_MONOTONIC_RAW);
            if (begin >= run.finish)
                break;
            uint64_t ticks = loop();
            uint64_t end = now(CLOCK_MONOTONIC_RAW);
            if (end > run.finish)
                break;
            loops[count++] = (struct loop_sample){begin, end, ticks};
        }
        if (count == MAX_LOOPS) {
            fputs("Instruction-loop sample buffer exhausted\n", stderr);
            return 1;
        }
    }

    error = pthread_join(sender, NULL);
    if (error) {
        errno = error;
        fail("pthread_join");
    }
    printf("META,%" PRIu64 ",%" PRIu64 ",%u,%u\n", run.start, run.finish, window, period);
    if (mode >= REPEAT_LOW && mode <= ALTERNATE) {
        for (size_t i = 0; i < run.requests && requests[i].due; ++i) {
            struct request r = requests[i];
            printf("REQUEST,%zu,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%u,%d\n",
                   i, r.due, r.begin, r.end, r.khz, r.status);
        }
    }
    for (size_t i = 0; !window && i < count; ++i) {
        struct loop_sample s = loops[i];
        printf("LOOP,%" PRIu64 ",%" PRIu64 ",%" PRIu64 "\n", s.begin, s.end, s.ticks);
    }
    for (size_t i = 1; window && i < count; ++i) {
        struct sample a = samples[i - 1], b = samples[i];
        uint64_t duration = b.wall - a.wall, execution = b.thread - a.thread;
        int valid = a.valid && b.valid && b.cycles > a.cycles &&
            duration >= step * 3 / 4 && duration <= step * 5 / 4 &&
            execution * 100 >= duration * 95 && execution * 100 <= duration * 105 &&
            a.cost <= step / 5 && b.cost <= step / 5 &&
            b.running - a.running == b.enabled - a.enabled;
        printf("WINDOW,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64
               ",%" PRIu64 ",%" PRIu64 ",%d\n",
               a.wall, b.wall, b.cycles - a.cycles, execution, a.cost, b.cost, valid);
    }
    if (fflush(stdout) || ferror(stdout) || run.error)
        return 1;
    return 0;
}
