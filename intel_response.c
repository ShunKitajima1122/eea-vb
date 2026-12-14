/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Single requests. The guardian's task counter belongs to the main thread. */
#include "intel_counter.h"
#include <sys/prctl.h>

enum { LOW_KHZ = 1500000, PRE = 200000, POST = 2000000,
       MAX_DELAY = 1000000, MAX_RUNS = 215, MAX_EDGES = 700, MAX_ADDS = 20000 };

struct run {
    unsigned from, to;
    uint64_t initial, begin, done;
    atomic_uint_fast64_t due, finish;
    size_t edges, adds;
    struct sample edge[MAX_EDGES];
    struct loop_sample add[MAX_ADDS];
};
static struct run runs[MAX_RUNS];
static cpu_set_t controller;

static void require(int ok, const char *reason)
{
    if (!ok) {
        fprintf(stderr, "RESPONSE_ERROR %s\n", reason);
        exit(1);
    }
}

static void request(unsigned khz)
{
    char value[16];
    int n = snprintf(value, sizeof(value), "%u", khz);
    if (lseek(3, 0, SEEK_SET) < 0 || write(3, value, n) != n)
        fail("scaling_setspeed");
}

static void *send_one(void *arg)
{
    struct run *r = arg;
    if (sched_setaffinity(0, sizeof(controller), &controller))
        fail("sender affinity");
    request(r->from);
    r->initial = now(CLOCK_MONOTONIC_RAW);
    /* Deterministic jitter avoids deliberately synchronizing with a 1 ms timer. */
    uint64_t due = r->initial + 20000000 + ((r - runs) * 619 % 1000) * 1000;
    atomic_store(&r->due, due);
    wait_until(due);
    r->begin = now(CLOCK_MONOTONIC_RAW);
    request(r->to);
    r->done = now(CLOCK_MONOTONIC_RAW);
    atomic_store(&r->finish, r->done + POST);
    return NULL;
}

static void observe(struct run *r, uint64_t step)
{
    uint64_t due;
    while (!(due = atomic_load(&r->due)))
        __asm__ volatile("pause");
    wait_until(due - PRE);
    r->edge[r->edges++] = sample_counter();
    uint64_t next = r->edge[0].wall + step;
    for (;;) {
        struct sample prev = r->edge[r->edges-1];
        uint64_t finish = atomic_load(&r->finish);
        if (finish && prev.wall >= finish)
            break;
        require(prev.wall < due + MAX_DELAY + POST, "writer too late");
        require(r->edges < MAX_EDGES, "PMU buffer exhausted");
        uint64_t t = now(CLOCK_MONOTONIC_RAW);
        while (t < next) {
            require(r->adds < MAX_ADDS, "ADD buffer exhausted");
            struct loop_sample *a = &r->add[r->adds++];
            a->begin = t;
            a->ticks = loop();
            t = a->end = now(CLOCK_MONOTONIC_RAW);
        }
        struct sample end = sample_counter();
        r->edge[r->edges++] = end;
        /* A scheduling gap remains visible. Never synthesize catch-up readings. */
        next = end.wall >= next + step ? end.wall + step : next + step;
    }
}

static void record(unsigned id, unsigned from, unsigned to, uint64_t step)
{
    require(id < MAX_RUNS, "too many trials");
    struct run *r = &runs[id];
    r->from = from;
    r->to = to;
    pthread_t writer;
    require(!pthread_create(&writer, NULL, send_one, r), "create writer");
    observe(r, step);
    require(!pthread_join(writer, NULL), "join writer");
    require(r->done <= atomic_load(&r->due) + MAX_DELAY, "request delayed over 1 ms");
}

/* Defer all formatting and I/O until all observations are over. */
static void output(unsigned id)
{
    const struct run *r = &runs[id];
    printf("R,%u,%u,%u,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%zu,%zu\n",
           id, r->from, r->to, r->initial, (uint64_t)atomic_load(&r->due),
           r->begin, r->done, r->edges, r->adds);
    for (size_t k = 0; k < r->edges; ++k) {
        struct sample s = r->edge[k];
        printf("P,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%d\n",
               s.wall, s.cycles, s.thread, s.cost, s.enabled, s.running, s.valid);
    }
    for (size_t k = 0; k < r->adds; ++k) {
        struct loop_sample a = r->add[k];
        printf("A,%" PRIu64 ",%" PRIu64 ",%" PRIu64 "\n", a.begin, a.end, a.ticks);
    }
}

int main(int argc, char **argv)
{
    require(argc == 6 && getuid() && geteuid() && prctl(PR_GET_NO_NEW_PRIVS,0,0,0,0)==1,
            "expected guardian child: CPU HIGH_KHZ WINDOW_US TRIALS MIDPOINT");
    unsigned cpu = number(argv[1], CPU_SETSIZE-1), high = number(argv[2], 2800000);
    unsigned us = number(argv[3], 10), n = number(argv[4], 100), mid = number(argv[5], 1);
    require((high == 2300000 || high == 2800000) && (us == 5 || us == 10) &&
            (n == 10 || n == 100), "unexpected plan");
    alarm(40);
    require(sched_getscheduler(0) == SCHED_OTHER &&
            !sched_getaffinity(0, sizeof(controller), &controller) &&
            CPU_COUNT(&controller) == 1 && !CPU_ISSET(cpu, &controller), "controller affinity");
    cpu_set_t target;
    CPU_ZERO(&target);
    CPU_SET(cpu, &target);
    if (sched_setaffinity(0, sizeof(target), &target))
        fail("target affinity");
    long page = sysconf(_SC_PAGESIZE);
    require(page > 0, "invalid page size");
    pmu = mmap(NULL, (size_t)page, PROT_READ, MAP_SHARED, 4, 0);
    if (pmu == MAP_FAILED)
        pmu = NULL;
    unsigned fixed[] = {LOW_KHZ, 2000000, 2100000, high, 2050000};
    unsigned total = (4 + mid)*3 + n*2;
    memset(runs, 0, total*sizeof(*runs));
    require(sample_counter().valid, "task cycle counter unavailable");
    (void)loop();
    uint64_t step = us*1000;
    unsigned id = 0;
    for (unsigned j=0; j<3; ++j)
        for (unsigned k=0; k<4+mid; ++k)
            record(id++, fixed[k], fixed[k], step);
    for (unsigned i=0; i<n; ++i) {
        record(id++, LOW_KHZ, high, step);
        record(id++, high, LOW_KHZ, step);
    }
    for (unsigned i=0; i<id; ++i)
        output(i);
    require(!fflush(stdout) && !ferror(stdout), "writing capture");
    fprintf(stderr, "RESPONSE_COMPLETE trials=%u cpu=%u window_us=%u\n",id,cpu,us);
    return 0;
}
