// SPDX-License-Identifier: GPL-3.0-or-later
// Unprivileged FD 3 writer. No perf event or per-sample clock syscall.
#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <time.h>
#include <unistd.h>
#include <x86intrin.h>

enum { LOW=1500000, MAX_RUNS=242, LIMIT=20000, EXCHANGES=128 };
struct sample { uint64_t start, end; };
struct run {
    unsigned from, to, count;
    uint64_t initial, begin, done;
    atomic_uint_fast64_t due, finish;
    struct sample samples[LIMIT];
};
static struct run runs[MAX_RUNS];
static cpu_set_t controller;
static double ticks_us;

static void check(int ok, const char *what)
{
    if (!ok) {
        fprintf(stderr, "TSC_ERROR %s\n", what);
        exit(1);
    }
}

static inline uint64_t stamp(void)
{
    unsigned aux;
    uint64_t t = __rdtscp(&aux);
    _mm_lfence();
    return t;
}

static uint64_t raw_ns(void)
{
    struct timespec ts;
    check(!clock_gettime(CLOCK_MONOTONIC_RAW, &ts), "clock");
    return ts.tv_sec*1000000000ULL + ts.tv_nsec;
}

// Keep the tightest bracket around the reference clock.
static uint64_t anchor(uint64_t *wall)
{
    uint64_t best=UINT64_MAX, tick=0;
    for (int i=0; i<32; ++i) {
        uint64_t a=stamp(), w=raw_ns(), b=stamp();
        if (b-a < best) {
            best=b-a;
            tick=a+best/2;
            *wall=w;
        }
    }
    check(best<30000, "unstable reference clock");
    return tick;
}

static double rate(void)
{
    uint64_t w0=0,w1=0, t0=anchor(&w0);
    while (raw_ns()-w0 < 30000000) _mm_pause();
    uint64_t t1=anchor(&w1);
    double r=(t1-t0)*1000.0/(w1-w0);
    check(r>500 && r<6000, "TSC rate");
    return r;
}

static atomic_int ask, reply;
static uint64_t remote;
static double other_rate;

static void pin_controller(void)
{
    check(!sched_setaffinity(0,sizeof(controller),&controller), "controller affinity");
}

static void *peer(void *unused)
{
    (void)unused;
    pin_controller();
    other_rate=rate();
    for (int i=1; i<=EXCHANGES; ++i) {
        while (atomic_load(&ask)!=i) _mm_pause();
        remote=stamp();
        atomic_store(&reply,i);
    }
    return NULL;
}

static void check_clock(void)
{
    pthread_t thread;
    atomic_store(&ask,0);
    atomic_store(&reply,0);
    check(!pthread_create(&thread,NULL,peer,NULL), "clock peer");
    double local=rate();
    if (!ticks_us) ticks_us=local;
    int64_t lo=INT64_MIN, hi=INT64_MAX;
    for (int i=1; i<=EXCHANGES; ++i) {
        int64_t a=stamp();
        atomic_store(&ask,i);
        while (atomic_load(&reply)!=i) _mm_pause();
        int64_t b=stamp(), t=remote;
        if (t-b>lo) lo=t-b;
        if (t-a<hi) hi=t-a;
    }
    check(!pthread_join(thread,NULL), "clock join");
    fprintf(stderr,"CLOCK local_mhz=%.6f controller_mhz=%.6f offset_ticks=[%" PRId64 ",%" PRId64 "]\n",
            local,other_rate,lo,hi);
    check(lo<=hi && lo>=-ticks_us*.5 && hi<=ticks_us*.5, "CPU TSC offset not bounded within 500 ns");
    check(local/ticks_us>.9999 && local/ticks_us<1.0001 &&
          other_rate/ticks_us>.9999 && other_rate/ticks_us<1.0001, "TSC rate mismatch");
}

static void request(unsigned khz)
{
    char s[24];
    int n=snprintf(s,sizeof(s),"%u",khz);
    check(lseek(3,0,SEEK_SET)>=0 && write(3,s,n)==n, "scaling_setspeed");
}

static void *send_one(void *arg)
{
    struct run *r=arg;
    pin_controller();
    request(r->from);
    r->initial=stamp();
    uint64_t due=r->initial+(uint64_t)((20000+((r-runs)*619)%1000)*ticks_us);
    atomic_store(&r->due,due);
    while (stamp()<due) _mm_pause();
    r->begin=stamp();
    request(r->to);
    r->done=stamp();
    atomic_store(&r->finish,r->done+(uint64_t)(2001*ticks_us));
    return NULL;
}

static inline struct sample measure(void)
{
    struct sample s;
    s.start=stamp();
    __asm__ volatile("xorl %%eax,%%eax\n\t.rept 1024\n\taddl $1,%%eax\n\t.endr"
                     ::: "eax","cc","memory");
    s.end=stamp();
    return s;
}

static void record(unsigned id, unsigned from, unsigned to)
{
    struct run *r=&runs[id];
    r->from=from;
    r->to=to;
    pthread_t thread;
    check(!pthread_create(&thread,NULL,send_one,r), "writer");
    uint64_t due;
    while (!(due=atomic_load(&r->due))) _mm_pause();
    uint64_t start=due-(uint64_t)(201*ticks_us), limit=due+(uint64_t)(3100*ticks_us);
    while (stamp()<start) _mm_pause();
    for (;;) {
        check(r->count<LIMIT, "sample capacity");
        struct sample s=measure();
        r->samples[r->count++]=s;
        uint64_t finish=atomic_load_explicit(&r->finish,memory_order_acquire);
        if (finish && s.end>=finish) break;
        check(s.end<limit, "writer timeout");
    }
    check(!pthread_join(thread,NULL) && r->done-due<=1000*ticks_us, "request delayed over 1 ms");
}

static unsigned number(const char *s, unsigned max)
{
    char *end;
    unsigned long x=strtoul(s,&end,10);
    check(*s && !*end && x<=max,"argument");
    return x;
}

int main(int argc, char **argv)
{
    check(argc==4 && getuid() && geteuid() && prctl(PR_GET_NO_NEW_PRIVS,0,0,0,0)==1,
          "expected guardian child: CPU HIGH_KHZ TRIALS");
    unsigned cpu=number(argv[1],CPU_SETSIZE-1), high=number(argv[2],2800000), n=number(argv[3],100);
    check((high==2300000 || high==2800000) && (n==10 || n==100), "plan");
    alarm(40);
    check(sched_getscheduler(0)==SCHED_OTHER && !sched_getaffinity(0,sizeof(controller),&controller)
          && CPU_COUNT(&controller)==1 && !CPU_ISSET(cpu,&controller), "controller");
    cpu_set_t target;
    CPU_ZERO(&target);
    CPU_SET(cpu,&target);
    check(!sched_setaffinity(0,sizeof(target),&target), "target");
    unsigned total=3*((high-LOW)/100000+1)+2*n;
    memset(runs,0,total*sizeof(*runs));
    check_clock();
    unsigned id=0;
    for (int j=0; j<3; ++j)
        for (unsigned f=LOW; f<=high; f+=100000)
            record(id++,f,f);
    for (unsigned i=0; i<n; ++i) {
        record(id++,LOW,high);
        record(id++,high,LOW);
    }
    check_clock();
    printf("T,%.9f\n",ticks_us);
    for (unsigned i=0; i<id; ++i) {
        struct run *r=&runs[i];
        printf("R,%u,%u,%u,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%u\n",
               i,r->from,r->to,r->initial,(uint64_t)atomic_load(&r->due),r->begin,r->done,r->count);
        for (unsigned j=0; j<r->count; ++j)
            printf("%" PRIu64 ",%" PRIu64 "\n",r->samples[j].start,r->samples[j].end);
    }
    check(!fflush(stdout) && !ferror(stdout),"capture output");
    fprintf(stderr,"RESPONSE_COMPLETE trials=%u cpu=%u window_us=0\n",id,cpu);
    return 0;
}
