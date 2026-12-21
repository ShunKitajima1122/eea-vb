/* SPDX-License-Identifier: GPL-3.0-or-later
 * AMD and Intel latency-only experiment. Calibration checks PMU outside trials.
 * Reuse the ADD loop, request writer, wall clock and environment checks. */
#define FTALAT_COMPANION_NO_MAIN
static const char *latency_online;
#define FTALAT_ONLINE_EXPECTED latency_online
static unsigned background_khz;
#define FTALAT_BACKGROUND_REQUEST background_khz
#define FTALAT_TIMED_CYCLES 1
#include "settling_probe.c"
#ifdef FTALAT_INTEL_TRANSITIONS
#include "intel_levels.h"
#else
#include "amd_acpi.h"
#endif

#define MAX_TRIALS 10000
static uint64_t limit_ns=40000000ULL;
#define WINDOW 20U
#define MATCHES 5U
#define GAP_NS 100000ULL
#include "amd_calibration.h"

struct detection {
    uint64_t arrival, confirmed, end;
    unsigned checks;
};
struct result {
    struct detection start, target;
    unsigned baseline, jitter;
    const char *reason;
};

/* Update one 20-sample mean per ADD. Each of the 20 possible alignments
 * has its own streak, so no sample is counted twice in a confirmation. */
struct window {
    unsigned long ticks[WINDOW],sum;
    unsigned pos,used,streak[WINDOW];
    uint64_t first[WINDOW],time[WINDOW],previous;
};

static int sample_mean(struct window *w,struct band band,uint64_t *end) {
    unsigned long v=loop();
    *end=now_ns(CLOCK_MONOTONIC_RAW);
    if(!v)ftalat_abort("zero TSC delta");
    if(*end-w->previous>GAP_NS) {
        *w=(struct window){.previous=*end};
        return -1;
    }
    unsigned j=w->pos;
    w->sum+=v-w->ticks[j];
    w->ticks[j]=v;
    w->time[j]=w->previous;
    w->previous=*end;
    w->pos=(j+1)%WINDOW;
    if(w->used<WINDOW) {
        w->used++;
        if(w->used<WINDOW)return 0;
    }
    /* Oldest sample starts at time[pos] after rotating the buffer. */
    return *end-w->time[w->pos]<=BLOCK_NS && inside((double)w->sum/WINDOW,band);
}

/* Five fresh, disjoint windows after confirmation or after the C wait. */
static int validate(struct band band,uint64_t begin,uint64_t *end,unsigned *hits) {
    struct window w={.previous=begin};
    for(unsigned i=1;i<=5*WINDOW;i++) {
        int hit=sample_mean(&w,band,end);
        if(hit<0 || *end-begin>5*BLOCK_NS)return 0;
        if(i%WINDOW==0)*hits+=hit;
    }
    return *hits>=4;
}

static int detect_arrival(struct band band,uint64_t zero,struct detection *out) {
    struct window w={.previous=zero};
    uint64_t end;
    for(;;) {
        int hit=sample_mean(&w,band,&end);
        out->end=end-zero;
        if(out->end>=limit_ns)return 0;
        unsigned j=w.pos;
        if(hit<=0){w.streak[j]=0;continue;}
        if(!w.streak[j])w.first[j]=out->end;
        if(++w.streak[j]<MATCHES)continue;
        out->arrival=w.first[j];
        out->confirmed=out->end;
        int ok=validate(band,end,&end,&out->checks);
        out->end=end-zero;
        return ok && out->end<=limit_ns;
    }
}

static void trial(unsigned start,unsigned target,struct band a,struct band b,
                  unsigned jitter,struct result *r) {
    r->jitter=jitter;
    if(!detect_arrival(a,request_frequency(start),&r->start)) {
        r->reason=r->start.confirmed?"return_validation":"return_timeout";
    } else {
        active_us(5000+jitter);
        verify_environment();
        uint64_t end;
        if(!validate(a,now_ns(CLOCK_MONOTONIC_RAW),&end,&r->baseline))r->reason="baseline";
        else if(detect_arrival(b,request_frequency(target),&r->target))r->reason="ok";
        else r->reason=r->target.confirmed?"validation":"timeout";
    }
    verify_environment();
}

static unsigned levels[3];

static unsigned endpoint(const char *arg) {
    for(unsigned i=0;i<3;i++){
        char value[16];
        snprintf(value,sizeof(value),"%u",levels[i]);
        if(levels[i] && !strcmp(value,arg))return levels[i];
    }
    return 0;
}

int main(int argc,char **argv) {
#ifdef FTALAT_INTEL_TRANSITIONS
    if(argc!=10 || strcmp(argv[4],"intel_cpufreq") || !intel_levels(argv[5],levels))return 2;
    intel_plan(argv[9]);
#else
    if(argc!=8 || strcmp(argv[4],"amd-acpi") || !amd_plan(argv[5],argv[7],levels))return 2;
#endif
    latency_online=argv[7];
    char *end;
    tsc_mhz=strtod(argv[6],&end);
    if(*end || !isfinite(tsc_mhz) || tsc_mhz<100 || tsc_mhz>10000)return 2;
    background_khz=levels[0];
    unsigned spread=(levels[2]?levels[2]:levels[1])-levels[0];
    unsigned ms=10+(spread+99999)/100000;
    if(ms>40)limit_ns=(ms>80?80:ms)*1000000ULL;
    unsigned n=!strcmp(argv[1],"latency-only-pilot")?10:!strcmp(argv[1],"latency-only")?MAX_TRIALS:0;
    unsigned start=endpoint(argv[2]),target=endpoint(argv[3]);
    if(!n || !start || !target || start==target)return 2;
    cpu=2;
    ftalat_port_init(cpu);
    /* Keep the short pilot alarm. Only the 10,000-trial batch gets more time. */
    if(n==MAX_TRIALS)alarm(10U*FTALAT_WALL_SECONDS);
    pinCPU(cpu);
    if(sched_getscheduler(0)!=SCHED_OTHER || openFreqSetterFiles())
        ftalat_abort("expected normal scheduling and delegated CPU2");
#ifdef FTALAT_INTEL_TRANSITIONS
    verify_environment();
    open_block_report(argv[8]);
#endif
    unsigned low=start<target?start:target,high=start<target?target:start;
    struct band l,h;
    calibrate_pair(low,high,&l,&h);
#ifdef FTALAT_INTEL_TRANSITIONS
    if(fclose(block_report))ftalat_abort("calibration block output failed");
    if(close(4))ftalat_abort("cannot release calibration PMU event");
#endif
    static struct result results[MAX_TRIALS];
    unsigned long x=123456789,y=362436069,z=521288629;
    for(unsigned i=0;i<n;i++) {
        x^=x<<16;x^=x>>5;x^=x<<1;
        unsigned long t=x;x=y;y=z;z=t^x^y;
        trial(start,target,start==low?l:h,target==low?l:h,z%1000,&results[i]);
    }
    closeFreqSetterFiles();
    puts("trial,accepted,arrival_us,reason,baseline_hits,validation_hits,jitter_us,"
         "return_candidate_us,return_confirmed_us,return_end_us,return_hits,"
         "candidate_us,confirmed_us,end_us");
    for(unsigned i=0;i<n;i++) {
        const struct result *r=&results[i];
        const struct detection *a=&r->start,*b=&r->target;
        int ok=!strcmp(r->reason,"ok");
        printf("%u,%d,",i,ok);
        if(ok)printf("%.3f",b->arrival/1000.);
        printf(",%s,%u,%u,%u,%.3f,%.3f,%.3f,%u,%.3f,%.3f,%.3f\n",
               r->reason,r->baseline,b->checks,r->jitter,a->arrival/1000.,a->confirmed/1000.,
               a->end/1000.,a->checks,b->arrival/1000.,b->confirmed/1000.,b->end/1000.);
    }
    if(fflush(stdout) || ferror(stdout))ftalat_abort("latency output failed");
    fprintf(stderr,"LATENCY_COMPLETE trials=%u start_khz=%u target_khz=%u\n",n,start,target);
    return 0;
}
