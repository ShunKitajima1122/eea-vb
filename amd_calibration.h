/* SPDX-License-Identifier: GPL-3.0-or-later
 * Shared fixed-frequency controls for AMD and Intel latency and request traces. */
#ifndef AMD_CALIBRATION_H
#define AMD_CALIBRATION_H

#define BLOCK_NS 200000ULL
#ifdef FTALAT_INTEL_TRANSITIONS
/* 100 dependent ADD sequences alone can exceed 200 us below 512 MHz. */
static uint64_t control_block_ns=BLOCK_NS;
#else
#define control_block_ns BLOCK_NS
#endif
static double tsc_mhz;

struct band { double center, low, high; };
struct fixed { double means[100]; unsigned count; };

static int cmp_ulong(const void *a,const void *b) {
    unsigned long x=*(const unsigned long *)a,y=*(const unsigned long *)b;
    return (x>y)-(x<y);
}
static int cmp_double(const void *a,const void *b) {
    double x=*(const double *)a,y=*(const double *)b;
    return (x>y)-(x<y);
}

/* At most one block of deltas lives on the stack. Sort only when trimming
 * could affect the mean. */
static double trimmed(unsigned long *v) {
    unsigned long lo=v[0],hi=v[0],sum=0;
    for(unsigned j=0;j<BLOCK_N;j++) {
        if(!v[j])ftalat_abort("zero TSC delta");
        if(v[j]<lo)lo=v[j];
        if(v[j]>hi)hi=v[j];
        sum+=v[j];
    }
    unsigned n=BLOCK_N;
    if(hi>2*lo) {
        qsort(v,n,sizeof(*v),cmp_ulong);
        unsigned long cutoff=v[n/2-1]+v[n/2];
        while(v[n-1]>cutoff)sum-=v[--n];
    }
    return n>=90 ? (double)sum/n : 0;
}

static __attribute__((noinline,noclone)) void record_ticks(unsigned long *v,uint64_t *start,uint64_t *end) {
    *start=now_ns(CLOCK_MONOTONIC_RAW);
    for(unsigned j=0;j<BLOCK_N;j++)v[j]=loop();
    *end=now_ns(CLOCK_MONOTONIC_RAW);
}

static double measure(void) {
    unsigned long v[BLOCK_N];
    uint64_t start,end;
    record_ticks(v,&start,&end);
    if(end<=start || end-start>control_block_ns)return 0;
    return trimmed(v);
}

static int inside(double d,struct band band) {return d>=band.low && d<=band.high;}

static double fixed_median(struct fixed *c) {
    for(unsigned i=0;i<100;i++) {
        double d=measure();
        if(d)c->means[c->count++]=d;
    }
    if(c->count<90)ftalat_abort("invalid latency controls");
    qsort(c->means,c->count,sizeof(double),cmp_double);
    return (c->means[(c->count-1)/2]+c->means[c->count/2])/2;
}

static double pmu_limit_mhz(unsigned khz) {
    return fmin(75.,khz*.00005);
}

static double latency_calibrate(unsigned khz,struct fixed *c) {
    request_frequency(khz);
    active_us(200000);
    verify_environment();
    /* Independent check: actual cycles over busy thread time, with a pinned
     * event. The moving-window detector never reads the PMU. */
    uint64_t w0=now_ns(CLOCK_MONOTONIC_RAW),c0=cycles_read(),t0=now_ns(CLOCK_THREAD_CPUTIME_ID);
    active_us(5000);
    uint64_t dt=now_ns(CLOCK_THREAD_CPUTIME_ID)-t0,dc=cycles_read()-c0;
    uint64_t wall=now_ns(CLOCK_MONOTONIC_RAW)-w0;
    double mhz=dt?1000.*dc/dt:0;
    fprintf(stderr,"LATENCY_PMU khz=%u measured_mhz=%.6f thread_ns=%llu wall_ns=%llu\n",
            khz,mhz,(unsigned long long)dt,(unsigned long long)wall);
    if(!dt || dt<.9*wall || dt>wall || fabs(mhz-khz/1000.)>pmu_limit_mhz(khz))
        ftalat_abort("fixed PMU frequency mismatch");
    double d=fixed_median(c);
    verify_environment();
    /* Record the core cycles implied by the requested frequency before any
     * plausibility decision, so a rejected endpoint still leaves its value. */
    double cycles=d*(khz/1000.)/tsc_mhz;
    fprintf(stderr,"LATENCY_FIXED khz=%u median_ticks=%.6f usable=%u tsc_mhz=%.9f cycles=%.3f min=%.6f max=%.6f\n",
            khz,d,c->count,tsc_mhz,cycles,c->means[0],c->means[c->count-1]);
    return d;
}

static struct band make_band(unsigned khz,double d,double slope,const struct fixed *c) {
    double f=khz/1000.;
    struct band b={d,d+slope*(1/(f+100)-1/f)/2,d+slope*(1/(f-100)-1/f)/2};
    unsigned hits=0;
    for(unsigned i=0;i<c->count;i++)hits+=inside(c->means[i],b);
    if(hits<80)ftalat_abort("unstable latency controls");
    fprintf(stderr,"LATENCY_CONTROL khz=%u center=%.6f low=%.6f high=%.6f usable=%u hits=%u\n",
            khz,d,b.low,b.high,c->count,hits);
    return b;
}


static double calibrate_pair(unsigned low,unsigned high,struct band *lower,struct band *upper) {
#ifdef FTALAT_INTEL_TRANSITIONS
    if(low<800000)control_block_ns=(160000000000ULL+low-1)/low;
#endif
    struct fixed ctrl[2]={0};
    double dl=latency_calibrate(low,&ctrl[0]);
    double dh=latency_calibrate(high,&ctrl[1]);
    if(fabs(dl*low/(dh*high)-1)>.05)ftalat_abort("inconsistent fixed ADD durations");
    /* dl and dh are medians of valid block means. Frequencies are in MHz. */
    double slope=(dl-dh)/(1000./low-1000./high);
    if(slope<=0)ftalat_abort("invalid endpoint order");
    struct band l=make_band(low,dl,slope,&ctrl[0]);
    struct band h=make_band(high,dh,slope,&ctrl[1]);
    if(l.low<=h.high)ftalat_abort("overlapping latency bands");
    *lower=l;
    *upper=h;
    return slope;
}
#endif
