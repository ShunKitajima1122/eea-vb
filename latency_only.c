/* SPDX-License-Identifier: GPL-3.0-or-later
 * AMD latency-only experiment. Generic calibration checks PMU outside trials.
 * Reuse the ADD loop, request writer, wall clock and environment checks. */
#define FTALAT_COMPANION_NO_MAIN
static const char *latency_online="0-15";
#define FTALAT_ONLINE_EXPECTED latency_online
static unsigned background_khz;
#define FTALAT_BACKGROUND_REQUEST background_khz
#ifdef FTALAT_ACPI_PMU
#define FTALAT_TIMED_CYCLES 1
#endif
#include "settling_probe.c"
#include "amd_acpi.h"

#define MAX_TRIALS 10000
static uint64_t limit_ns=40000000ULL;
#define WINDOW 20U
#define MATCHES 5U
#define GAP_NS 100000ULL
#define BLOCK_NS 200000ULL
static unsigned quantum=42;
static double tsc_mhz=4200;

struct band { double center, low, high; };
struct detection {
    uint64_t arrival, confirmed, end;
    unsigned checks;
};
struct result {
    struct detection start, target;
    unsigned baseline, jitter;
    const char *reason;
};
struct fixed { double means[100]; unsigned count; int adjacent; unsigned long gcd; };

static int cmp_ulong(const void *a,const void *b) {
    unsigned long x=*(const unsigned long *)a,y=*(const unsigned long *)b;
    return (x>y)-(x<y);
}
static int cmp_double(const void *a,const void *b) {
    double x=*(const double *)a,y=*(const double *)b;
    return (x>y)-(x<y);
}

/* At most one block of deltas lives on the stack. Sort only when trimming
 * could affect the mean. Two adjacent multiples establish gcd and spacing. */
static double trimmed(unsigned long *v,struct fixed *control) {
    unsigned long lo=v[0],hi=v[0],sum=0;
    for(unsigned j=0;j<BLOCK_N;j++) {
        if(!v[j] || (quantum && v[j]%quantum))ftalat_abort("unexpected TSC quantum");
        if(control && !quantum) {
            unsigned long x=control->gcd,y=v[j];
            while(y){unsigned long rem=x%y;x=y;y=rem;}
            control->gcd=x;
        }
        if(v[j]<lo)lo=v[j];
        if(v[j]>hi)hi=v[j];
        sum+=v[j];
    }
    if(quantum && control && !control->adjacent) {
        for(unsigned j=0;j<BLOCK_N;j++)
            if(v[j]==lo+quantum)control->adjacent=1;
    }
    unsigned n=BLOCK_N;
    if(hi>2*lo) {
        qsort(v,n,sizeof(*v),cmp_ulong);
        unsigned long cutoff=v[n/2-1]+v[n/2];
        while(v[n-1]>cutoff)sum-=v[--n];
    }
    return n>=90 ? (double)sum/n : 0;
}

static __attribute__((noinline,noclone)) double measure(uint64_t *start,uint64_t *end,struct fixed *ctrl) {
    unsigned long v[BLOCK_N];
    *start=now_ns(CLOCK_MONOTONIC_RAW);
    for(unsigned j=0;j<BLOCK_N;j++)v[j]=loop();
    *end=now_ns(CLOCK_MONOTONIC_RAW);
    if(*end<=*start || *end-*start>BLOCK_NS)return 0;
    return trimmed(v,ctrl);
}

static int inside(double d,struct band band) {return d>=band.low && d<=band.high;}

static double latency_calibrate(unsigned khz,struct fixed *c) {
    request_frequency(khz);
    active_us(200000);
    verify_environment();
#ifdef FTALAT_ACPI_PMU
    /* Independent check: actual cycles over busy thread time, with a pinned
     * event. The moving-window detector never reads the PMU. */
    uint64_t w0=now_ns(CLOCK_MONOTONIC_RAW),c0=cycles_read(),t0=now_ns(CLOCK_THREAD_CPUTIME_ID);
    active_us(5000);
    uint64_t dt=now_ns(CLOCK_THREAD_CPUTIME_ID)-t0,dc=cycles_read()-c0;
    uint64_t wall=now_ns(CLOCK_MONOTONIC_RAW)-w0;
    double mhz=dt?1000.*dc/dt:0;
    fprintf(stderr,"LATENCY_PMU khz=%u measured_mhz=%.6f thread_ns=%llu wall_ns=%llu\n",
            khz,mhz,(unsigned long long)dt,(unsigned long long)wall);
    if(dt<.9*wall || dt>wall || fabs(mhz-khz/1000.)>fmin(50.,khz*.00005))
        ftalat_abort("fixed PMU frequency mismatch");
#endif
    for(unsigned i=0;i<100;i++) {
        uint64_t s,e;
        double d=measure(&s,&e,c);
        if(d)c->means[c->count++]=d;
    }
    verify_environment();
    if((quantum && !c->adjacent) || c->count<90)ftalat_abort("invalid latency controls");
    qsort(c->means,c->count,sizeof(double),cmp_double);
    double d=(c->means[(c->count-1)/2]+c->means[c->count/2])/2;
    /* Record the core cycles implied by the requested frequency before any
     * plausibility decision, so a rejected endpoint still leaves its value. */
    double cycles=d*(khz/1000.)/tsc_mhz;
    fprintf(stderr,"LATENCY_FIXED khz=%u median_ticks=%.6f usable=%u tsc_mhz=%.9f cycles=%.3f expected_cycles=1080 ratio=%.6f min=%.6f max=%.6f\n",
            khz,d,c->count,tsc_mhz,cycles,cycles/1080.,c->means[0],c->means[c->count-1]);
    return d;
}

/* Independent plausibility guard for this 1024-ADD sequence at the selected TSC rate.
 * Stable values at a wrong endpoint must not define their own good band.
 * Checked after both endpoints are logged. */
static int plausible(unsigned khz,double d) {
    return fabs(d*(khz/1000.)/(1080.*tsc_mhz)-1)<=.05;
}

static struct band make_band(unsigned khz,double d,double slope,const struct fixed *c) {
    double f=khz/1000.;
    struct band b={d,d+slope*(1/(f+100)-1/f)/2,d+slope*(1/(f-100)-1/f)/2};
    unsigned hits=0;
    for(unsigned i=0;i<c->count;i++)hits+=inside(c->means[i],b);
    if(!quantum)fprintf(stderr,"LATENCY_TSC khz=%u observed_gcd=%lu tsc_mhz=%.9f\n",khz,c->gcd,tsc_mhz);
    if(hits<80)ftalat_abort("unstable latency controls");
    fprintf(stderr,"LATENCY_CONTROL khz=%u center=%.6f low=%.6f high=%.6f usable=%u hits=%u\n",
            khz,d,b.low,b.high,c->count,hits);
    return b;
}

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
    if(!v || (quantum && v%quantum))ftalat_abort("unexpected TSC quantum");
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
    if(argc!=7 && argc!=8)return 2;
#ifdef FTALAT_ACPI_PMU
    if(argc!=8 || strcmp(argv[4],"amd-acpi") || !amd_plan(argv[5],argv[7],levels))return 2;
    latency_online=argv[7];
    char *end;
    tsc_mhz=strtod(argv[6],&end);
    if(*end || !isfinite(tsc_mhz) || tsc_mhz<100 || tsc_mhz>10000)return 2;
    quantum=0;
    background_khz=levels[0];
    unsigned spread=(levels[2]?levels[2]:levels[1])-levels[0];
    unsigned ms=10+(spread+99999)/100000;
    if(ms>40)limit_ns=(ms>80?80:ms)*1000000ULL;
#else
    {
        int p24=!strcmp(argv[4],"epyc7443p"),g16=!strcmp(argv[4],"epyc9124");
        int f16=!strcmp(argv[4],"epyc9175f");
        if(!p24 && !g16 && !f16 && strcmp(argv[4],"epyc7373x"))return 2;
        if(p24)latency_online="0-23";
        /* EPYC 7443P with SMT on: CPUs 0-47 online, sibling of CPU n is n+24. */
        if(argc==8){
            if(!p24 || strcmp(argv[7],"smt"))return 2;
            latency_online="0-47";
        }
        unsigned base=f16?4200:p24?2850:g16?3000:3050;
        char tail;
        if(sscanf(argv[5],"%7u,%7u,%7u%c",&levels[0],&levels[1],&levels[2],&tail)!=3 ||
           levels[0]<1000000 || levels[0]>2000000 || levels[2]<2800000 || levels[2]>base*1000U ||
           levels[1]<levels[0]+200000 || levels[2]<levels[1]+200000 ||
           levels[0]%1000 || levels[1]%1000 || levels[2]%1000)return 2;
        char *end;
        double measured=strtod(argv[6],&end);
        double tolerance=f16?21.:base*.02;
        if(*end || !isfinite(measured) || fabs(measured-base)>tolerance)return 2;
        background_khz=levels[0];
        /* The 9175F keeps its 42-tick and nominal 4200 tick/us calibration. */
        if(!f16){quantum=0;tsc_mhz=measured;}
    }
#endif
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
    unsigned low=start<target?start:target,high=start<target?target:start;
    struct fixed ctrl[2]={0};
    double dl=latency_calibrate(low,&ctrl[0]);
    double dh=latency_calibrate(high,&ctrl[1]);
#ifdef FTALAT_ACPI_PMU
    if(fabs(dl*low/(dh*high)-1)>.05)ftalat_abort("inconsistent fixed ADD durations");
#else
    if(!plausible(low,dl) || !plausible(high,dh))ftalat_abort("implausible fixed ADD duration");
#endif
    double slope=(dl-dh)/(1000./low-1000./high);
    if(slope<=0)ftalat_abort("invalid endpoint order");
    struct band l=make_band(low,dl,slope,&ctrl[0]);
    struct band h=make_band(high,dh,slope,&ctrl[1]);
    if(l.low<=h.high)ftalat_abort("overlapping latency bands");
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
