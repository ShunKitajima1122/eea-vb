/* SPDX-License-Identifier: GPL-3.0-or-later
 * v9 adapted pilot. Original patched/main.c remains a separate benchmark.
 * Calibration/acquisition/settings diagnostics reuse the v8 companion core.
 */
#define FTALAT_COMPANION_NO_MAIN
#define FTALAT_COMPANION_CAPACITY 768U
#define FTALAT_COMPANION_TAG "# version=9; supporting diagnostics for adapted latency; not the author runTest"
static unsigned background_requested=1500000;
static int trace30;
static const char *trace_online;
#define FTALAT_TIMED_CYCLES trace30
/* offline_probe.c supplies its own online CPU set, including reduced runs. */
#ifndef FTALAT_ONLINE_EXPECTED
#define FTALAT_ONLINE_EXPECTED trace_online
#endif
#define FTALAT_BACKGROUND_REQUEST background_requested
#include "settling_probe.c"
#ifdef FTALAT_INTEL_TRANSITIONS
#include "intel_levels.h"
#else
#include "amd_acpi.h"
#endif
#include "amd_calibration.h"
#include <sys/resource.h>

#ifndef FTALAT_TARGET_REQUEST
#define FTALAT_TARGET_REQUEST(cpu,khz) setFreq(cpu,khz)
#endif
#ifndef FTALAT_RETURN_REQUEST
#define FTALAT_RETURN_REQUEST(khz) request_frequency(khz)
#endif
#ifndef FTALAT_RAW_HEADER
#define FTALAT_RAW_HEADER "# method=adapted_v9 strategy=%s paper_equivalent=0\n"
#endif
#define PILOT_N 100U
#define RETURN_US 100000U
#define STREAK_N 3U
struct trial {
    unsigned reason,target_retries,return_retries,checks,streak,ci_failed,mean_failed,wait_us;
    unsigned long long long_ticks,short_ticks,stamp;
    unsigned long target_first,return_first;
    uint64_t return_ns,post_detection_ns;
    struct row *baseline,*target,*returned;
    struct row guards[STREAK_N];
};
static struct trial trials[PILOT_N];
static unsigned attempted;
static int compare_median;
static unsigned long validation[PILOT_N][2][BLOCK_N];

static int order_ticks(const void *a,const void *b) {
    unsigned long x=*(const unsigned long *)a,y=*(const unsigned long *)b;
    return (x>y)-(x<y);
}

/* Match analyze_median_comparison.py. Sort only after the last trial.
 * The matched reference banks are indexed by frequency, not direction. */
static void report_medians(FILE *out) {
    for(unsigned phase=0;phase<2;phase++) {
        unsigned khz=refs[1-phase].khz;
        unsigned bank=khz==2800000?2:3;
        for(unsigned j=0;j<CAL_N;j++)
            fprintf(out,"# CALIBRATION_SAMPLE,%s,%u,%u,%lu\n",
                    phase?"start":"target",khz,j,calibration_samples[bank][j]);
    }
    for(unsigned i=0;i<PILOT_N;i++) {
        const struct trial *t=&trials[i];
        unsigned long (*v)[BLOCK_N]=validation[i];
        for(unsigned phase=0;phase<2;phase++)
            qsort(v[phase],BLOCK_N,sizeof(unsigned long),order_ticks);
        fprintf(out,"# VALIDATION_TRIAL,%u,%u,%llu,%llu,%lu,%lu,%lu,%lu\n",
                i,t->reason,t->long_ticks,t->short_ticks,
                v[0][BLOCK_N/2-1],v[0][BLOCK_N/2],v[1][BLOCK_N/2-1],v[1][BLOCK_N/2]);
    }
}
static FILE *raw_output,*trace_output;
static int pilot_output_done;
static const char *strategy;
static unsigned long rng_x=123456789,rng_y=362436069,rng_z=521288629;

static unsigned random_wait(void) {
    unsigned long t;
    rng_x^=rng_x<<16;rng_x^=rng_x>>5;rng_x^=rng_x<<1;
    t=rng_x;rng_x=rng_y;rng_y=rng_z;rng_z=t^rng_x^rng_y;
    return (unsigned)(rng_z%10000U);
}
/* Return-only clock checks. Target timed detection retains loop-only probing. */
static unsigned long detect_return(unsigned long low,unsigned long high,
                                   uint64_t deadline,unsigned *retries) {
    for(unsigned n=0;n<LIMIT;n++) {
        unsigned long t=loop();
        if(!(n%256U) && now_ns(CLOCK_MONOTONIC_RAW)>=deadline){*retries=n;return 0;}
        if(t>=low && t<=high){*retries=n;return t;}
    }
    *retries=LIMIT;return 0;
}
static void pilot_output(void) {
    if(pilot_output_done)return;
    pilot_output_done=1;
    if(!raw_output || !trace_output)return;
    fprintf(raw_output,FTALAT_RAW_HEADER,strategy);
    fprintf(raw_output,"# completed_trials=%u planned_trials=%u\n",attempted,PILOT_N);
    fputs("time-long\tabs. time\ttime-short\n",raw_output);
    fputs("trial,accepted,reason_mask,long_ticks,short_ticks,timestamp_ticks,target_first_ticks,return_first_ticks,target_retries,return_retries,guard_checks,guard_streak,guard_ci_failed,guard_mean_failed,return_elapsed_ns,post_detection_ns,random_wait_us,baseline_mean,baseline_sd,baseline_low,baseline_high,target_mean,target_sd,target_low,target_high,return_mean,return_sd,return_low,return_high,guard1_mean,guard1_sd,guard1_low,guard1_high,guard2_mean,guard2_sd,guard2_low,guard2_high,guard3_mean,guard3_sd,guard3_low,guard3_high\n",trace_output);
    unsigned accepted=0;
    unsigned long long stamp0=attempted?trials[0].stamp:0,last_stamp=stamp0;
    struct row empty={0};
    for(unsigned i=0;i<attempted;i++) {
        const struct trial *t=&trials[i];
        int valid=!t->reason;
        if(valid){accepted++;last_stamp=t->stamp;}
        fprintf(raw_output,"%llu\t%llu\t%llu\n",valid?t->long_ticks:0,last_stamp-stamp0,valid?t->short_ticks:0);
        const struct row *b=t->baseline?t->baseline:&empty,*v=t->target?t->target:&empty,*r=t->returned?t->returned:&empty;
        fprintf(trace_output,"%u,%d,%u,%llu,%llu,%llu,%lu,%lu,%u,%u,%u,%u,%u,%u,%llu,%llu,%u,%.6f,%.6f,%lu,%lu,%.6f,%.6f,%lu,%lu,%.6f,%.6f,%lu,%lu",
            i,valid,t->reason,t->long_ticks,t->short_ticks,t->stamp,t->target_first,t->return_first,t->target_retries,t->return_retries,
            t->checks,t->streak,t->ci_failed,t->mean_failed,(unsigned long long)t->return_ns,(unsigned long long)t->post_detection_ns,t->wait_us,
            b->mean,b->sd,b->low,b->high,v->mean,v->sd,v->low,v->high,r->mean,r->sd,r->low,r->high);
        for(unsigned j=0;j<STREAK_N;j++)fprintf(trace_output,",%.6f,%.6f,%lu,%lu",t->guards[j].mean,t->guards[j].sd,t->guards[j].low,t->guards[j].high);
        fputc('\n',trace_output);
    }
    if(compare_median && attempted==PILOT_N && trials[PILOT_N-1].returned)report_medians(raw_output);
    int bad=ferror(raw_output)||ferror(trace_output);
    if(fclose(raw_output))bad=1;
    if(fclose(trace_output))bad=1;
    raw_output=trace_output=NULL;
    if(bad)ftalat_abort("adapted raw/trace output failed");
    fprintf(stderr,"ADAPTED_SUMMARY attempted=%u accepted=%u strategy=%s paper_equivalent=0\n",attempted,accepted,strategy);
}
/* Optional post-detection monitor. First block reuses the actual validation.
 * No CSV writes or sorting until the entire pilot has finished. */
#define POST_LIMIT 192U
#define POST_NS 5000000ULL
struct post_block {
    uint64_t begin_ns,end_ns,cpu_ns,cycles;
    unsigned long ticks[BLOCK_N];
};
static struct post_block (*post)[POST_LIMIT];
static unsigned post_count[PILOT_N];
static FILE *post_stream;

static void record_post(unsigned trial,uint64_t origin,const struct row *initial) {
    struct row extra={0};
    const struct row *r=initial;
    for(unsigned j=0;j<POST_LIMIT;j++) {
        if(j) {
            extra=(struct row){0};
            collect_samples(&extra,BLOCK_N,0,0);
            r=&extra;
        }
        struct post_block *v=&post[trial][j];
        v->begin_ns=r->start_ns-origin;
        v->end_ns=r->end_ns-origin;
        v->cpu_ns=r->cpu_ns;
        v->cycles=r->cycles;
        memcpy(v->ticks,samples,sizeof(v->ticks));
        if(v->end_ns>=POST_NS) {
            post_count[trial]=j+1;
            return;
        }
    }
    ftalat_abort("post-detection block capacity exceeded");
}

static void write_post(void) {
    fputs("trial,block,begin_ns,end_ns,thread_ns,cycles",post_stream);
    for(unsigned k=0;k<BLOCK_N;k++)fprintf(post_stream,",tick_%u",k);
    fputc('\n',post_stream);
    for(unsigned i=0;i<PILOT_N;i++)for(unsigned j=0;j<post_count[i];j++) {
        const struct post_block *v=&post[i][j];
        fprintf(post_stream,"%u,%u,%llu,%llu,%llu,%llu",i,j,
                (unsigned long long)v->begin_ns,(unsigned long long)v->end_ns,
                (unsigned long long)v->cpu_ns,(unsigned long long)v->cycles);
        for(unsigned k=0;k<BLOCK_N;k++)fprintf(post_stream,",%lu",v->ticks[k]);
        fputc('\n',post_stream);
    }
    if(ferror(post_stream) || fclose(post_stream))ftalat_abort("post-detection output failed");
    free(post);
    post=NULL;
}

static void run_pilot(void) {
    const struct reference *start=&refs[0],*target=&refs[1];
    request_frequency(start->khz);waitCurFreq(cpu,start->khz);active_us(20000);
    for(unsigned i=0;i<PILOT_N;i++) {
        struct trial *t=&trials[i];attempted=i+1;
        /* Observational baseline only; not an extra acceptance filter. */
        t->baseline=block("baseline",(int)i,start,-1,0,0,-1,0,0);
        unsigned long long before,after_write,after_detect;
        requested=target->khz;
        sync_rdtsc1(before);
        FTALAT_TARGET_REQUEST(cpu,target->khz);
        sync_rdtsc1(after_write);
        int target_tries;
        unsigned long first=detect(target->q1,target->q3,&target_tries);
        sync_rdtsc2(after_detect);
        uint64_t origin=post?now_ns(CLOCK_MONOTONIC_RAW):0;
        t->long_ticks=after_detect-before;t->short_ticks=after_detect-after_write;t->stamp=after_detect;
        t->target_retries=(unsigned)target_tries;
        t->target_first=first;
        if(!first){t->reason|=1;ftalat_abort("adapted target detection limit");}
        t->target=block("target-validation",(int)i,target,-1,0,0,target_tries,1,first);
        if(compare_median)memcpy(validation[i][0],samples,sizeof(validation[i][0]));
        if(!t->target->overlap)t->reason|=2;
        if(post)record_post(i,origin,t->target);

        uint64_t return_start=FTALAT_RETURN_REQUEST(start->khz),deadline=return_start+(uint64_t)RETURN_US*1000;
        unsigned long low=start->q1,high=start->q3;
        if(!strcmp(strategy,"wait-5ms")){
            low=(unsigned long)ceil(start->low*.95);high=(unsigned long)floor(start->high*1.05);
        }
        first=detect_return(low,high,deadline,&t->return_retries);
        t->return_first=first;
        uint64_t arrival=now_ns(CLOCK_MONOTONIC_RAW);
        if(!first){t->reason|=8;t->return_ns=arrival-return_start;ftalat_abort("adapted return detection limit");}
        if(!strcmp(strategy,"wait-5ms")) {
            active_until(arrival+5000000ULL);
        } else {
            while(t->streak<STREAK_N && now_ns(CLOCK_MONOTONIC_RAW)<deadline) {
                struct row check={0};
                collect_samples(&check,BLOCK_N,0,0);summarize(&check,start,BLOCK_N);t->checks++;
                int mean_ok=check.mean>=start->q1 && check.mean<=start->q3;
                if(!check.overlap)t->ci_failed++;
                if(!mean_ok)t->mean_failed++;
                if(check.overlap && mean_ok) {
                    t->guards[t->streak++]=check;
                } else {t->streak=0;memset(t->guards,0,sizeof(t->guards));}
                if(t->streak<STREAK_N)active_us(100);
            }
            if(t->streak<STREAK_N){t->reason|=8;t->return_ns=now_ns(CLOCK_MONOTONIC_RAW)-return_start;ftalat_abort("adapted sustained-return timeout");}
        }
        t->returned=block("return-validation",(int)i,start,-1,return_start,arrival,-1,0,0);
        t->return_ns=now_ns(CLOCK_MONOTONIC_RAW)-return_start;
        t->post_detection_ns=t->returned->start_ns-arrival;
        if(t->return_ns>(uint64_t)RETURN_US*1000){t->reason|=8;ftalat_abort("adapted return deadline exceeded");}
        if(compare_median)memcpy(validation[i][1],samples,sizeof(validation[i][1]));
        if(!t->returned->overlap)t->reason|=4;
        verify_environment();
        t->wait_us=random_wait();active_us(t->wait_us);
    }
}
/* Continuous observation, independent of the v9 hit/return detector.
 * Keep the original ADD loop and collect_samples counter boundaries. */
#define TRACE_PRE 5
/* 4.2 GHz can yield more than 768 blocks of 100 ADD sequences in 20 ms. */
#define TRACE_CAP 1024
#define SWEEP_CAP 2048
struct trace_block {
    struct row window;
    unsigned long ticks[BLOCK_N];
};
struct request_trace {
    uint64_t before,done;
    int count;
    unsigned extra_wait_us;
    int capacity;
    struct trace_block *blocks;
};

/* Verify the fit against fresh blocks at both endpoints before any trial.
 * Only calibration reads the pinned PMU event and thread CPU clock. */
static const char *trace_calibration_path;
static void calibrate_trace(const unsigned *freq) {
    struct band bands[2];
    double b=calibrate_pair(freq[0],freq[1],&bands[0],&bands[1]);
    double a=bands[0].center-b*1000./freq[0];
    FILE *out=fopen(trace_calibration_path,"wx");
    if(!out)ftalat_abort("cannot create trace calibration");
    fputs("khz,center_ticks,check_ticks,usable,pmu_mhz,estimated_mhz,error_mhz\n",out);
    for(unsigned i=0;i<2;i++) {
        unsigned khz=freq[i];
        request_frequency(khz);
        active_us(200000);
        verify_environment();
        struct fixed check={0};
        uint64_t w0=now_ns(CLOCK_MONOTONIC_RAW),c0=cycles_read(),t0=now_ns(CLOCK_THREAD_CPUTIME_ID);
        collect_fixed(&check);
#ifndef FTALAT_INTEL_TRANSITIONS
        double d=fixed_median(&check);
#endif
        uint64_t dt=now_ns(CLOCK_THREAD_CPUTIME_ID)-t0,dc=cycles_read()-c0;
        uint64_t wall=now_ns(CLOCK_MONOTONIC_RAW)-w0;
#ifdef FTALAT_INTEL_TRANSITIONS
        select_fixed(&check,khz,bands[i].limit_ns);
        double d=fixed_median(&check);
#endif
        verify_environment();
        double pmu=dt?1000.*dc/dt:0,estimate=d>a?b/(d-a):0;
        double error=fabs(estimate-pmu),limit=pmu_limit_mhz(khz);
        fprintf(stderr,"TRACE_CHECK khz=%u pmu_mhz=%.6f estimated_mhz=%.6f error_mhz=%.6f limit_mhz=%.6f\n",
                khz,pmu,estimate,error,limit);
        if(!dt || dt<.9*wall || dt>wall || !isfinite(estimate) ||
           fabs(pmu-khz/1000.)>limit || error>limit)
            ftalat_abort("trace frequency cross-check failed");
        fprintf(out,"%u,%.17g,%.17g,%u,%.17g,%.17g,%.17g\n",
                khz,bands[i].center,d,check.count,pmu,estimate,error);
    }
    if(ferror(out) || fclose(out))ftalat_abort("trace calibration output failed");
}

static void trace_next(struct request_trace *t) {
    if(t->count==t->capacity)ftalat_abort("trace capacity exceeded");
    struct trace_block *b=&t->blocks[t->count++];
    b->window=(struct row){0};
    if(trace30) {
        record_ticks(b->ticks,&b->window.start_ns,&b->window.end_ns);
        return;
    }
    collect_samples(&b->window,BLOCK_N,0,0);
    memcpy(b->ticks,samples,sizeof(b->ticks));
}

/* Separate fixed controls. Keep the measured data path identical for both
 * controls and requests, deferring all output until after the final trial of each batch. */
#define GRID_CAL 100
static void write_controls(FILE *f,const struct request_trace *controls,const unsigned *freq) {
    fprintf(f,"khz,block,wall_ns,thread_ns,cycles");
    for(unsigned k=0;k<BLOCK_N;k++)fprintf(f,",ticks_%u",k);
    fputc('\n',f);
    for(unsigned bank=0;bank<2;bank++) {
        for(int j=0;j<GRID_CAL;j++) {
            const struct trace_block *b=&controls[bank].blocks[j];
            const struct row *r=&b->window;
            fprintf(f,"%u,%d,%llu,%llu,%llu",freq[bank],j,
                    (unsigned long long)(r->end_ns-r->start_ns),
                    (unsigned long long)r->cpu_ns,(unsigned long long)r->cycles);
            for(unsigned k=0;k<BLOCK_N;k++)fprintf(f,",%lu",b->ticks[k]);
            fputc('\n',f);
        }
    }
    if(ferror(f) || fclose(f))ftalat_abort("grid control output failed");
}

static int trace_requests(unsigned start,unsigned target,const char *control_path,
                          unsigned n,int sweep) {
    const unsigned freq[]={start<target?start:target,start<target?target:start};
    const unsigned duration_us=sweep?40000U:trace30?30000U:20000U;
    const int cap=sweep?SWEEP_CAP:trace30?4096:TRACE_CAP;
    if(sched_getscheduler(0)!=SCHED_OTHER || openFreqSetterFiles())
        ftalat_abort("request trace requires normal scheduling and frequency descriptor");
    FILE *fixed=control_path?fopen(control_path,"wx"):NULL;
    if(control_path && !fixed)ftalat_abort("cannot create grid controls");
    size_t count=n+(fixed?2:0);
    struct request_trace *data=calloc(count,sizeof(*data));
    size_t bytes=count*cap*sizeof(struct trace_block);
    struct trace_block *storage=malloc(bytes);
    if(!data || !storage)ftalat_abort("cannot allocate request traces");
    for(size_t i=0;i<bytes;i+=4096)((volatile char *)storage)[i]=0;
    for(size_t i=0;i<count;i++){
        data[i].capacity=cap;
        data[i].blocks=storage+i*cap;
    }
    if(trace30) {
        calibrate_trace(freq);
#ifdef FTALAT_INTEL_TRANSITIONS
        if(fclose(block_report))ftalat_abort("calibration block output failed");
#endif
        if(close(4))ftalat_abort("cannot release calibration PMU event");
    }
    if(fixed)for(unsigned bank=0;bank<2;bank++) {
        unsigned khz=freq[bank];
        struct request_trace *t=&data[n+bank];
        t->count=0;
        request_frequency(khz);waitCurFreq(cpu,khz);active_us(200000);
        verify_environment();
        for(int j=0;j<GRID_CAL;j++)trace_next(t);
        verify_environment();
    }
    for(unsigned i=0;i<n;i++) {
        struct request_trace *t=&data[i];
        t->count=0;
        request_frequency(start);
        /* The 30 ms pilot checks the baseline after recording all trials. */
        if(!trace30)waitCurFreq(cpu,start);
        if(trace30)t->extra_wait_us=random_wait()%1000U;
        active_us(trace30?40000U+t->extra_wait_us:(sweep?40000U:30000U));
        if(fixed) {
            t->extra_wait_us=random_wait()%1000U;
            active_us(t->extra_wait_us);
        }
        verify_environment();
        for(int j=0;j<TRACE_PRE;j++)trace_next(t);
        t->before=now_ns(CLOCK_MONOTONIC_RAW);
        t->done=request_frequency(target);
        do {
            trace_next(t);
        } while(t->blocks[t->count-1].window.end_ns-t->done<duration_us*1000ULL);
        verify_environment();
    }
    closeFreqSetterFiles();
    printf("trial,block,write_begin_ns,write_done_ns,begin_ns,end_ns");
    if(!trace30)printf(",thread_ns,cycles");
    for(unsigned k=0;k<BLOCK_N;k++)printf(",ticks_%u",k);
    putchar('\n');
    for(unsigned i=0;i<n;i++) {
        const struct request_trace *t=&data[i];
        if(fixed || trace30)fprintf(stderr,"GRID_WAIT trial=%u extra_us=%u\n",i,t->extra_wait_us);
        for(int j=0;j<t->count;j++) {
            const struct trace_block *b=&t->blocks[j];
            const struct row *r=&b->window;
            printf("%u,%d,%llu,%llu,%llu,%llu",i,j-TRACE_PRE,
                   (unsigned long long)t->before,(unsigned long long)t->done,
                   (unsigned long long)r->start_ns,(unsigned long long)r->end_ns);
            if(!trace30)printf(",%llu,%llu",(unsigned long long)r->cpu_ns,(unsigned long long)r->cycles);
            for(unsigned k=0;k<BLOCK_N;k++)printf(",%lu",b->ticks[k]);
            putchar('\n');
        }
    }
    if(fixed)write_controls(fixed,data+n,freq);
    free(storage);
    free(data);
    if(fflush(stdout) || ferror(stdout))ftalat_abort("request trace output failed");
    fprintf(stderr,"TRACE_COMPLETE trials=%u start_khz=%u target_khz=%u duration_us=%u\n",
            n,start,target,duration_us);
    return 0;
}

static unsigned sweep_khz(const char *arg) {
    if(!strcmp(arg,"1500000"))return 1500000;
    if(!strcmp(arg,"2800000"))return 2800000;
    if(!strcmp(arg,"4200000"))return 4200000;
    return 0;
}

int main(int argc,char **argv) {
#ifdef FTALAT_INTEL_TRANSITIONS
    if(argc!=11)return 2;
    intel_plan(argv[--argc]);
    const char *report_path=argv[--argc];
#endif
    if(argc==9 && (!strcmp(argv[1],"trace-30ms") || !strcmp(argv[1],"trace-30ms-pilot"))) {
        unsigned levels[3]={0}, f[2];
#ifdef FTALAT_INTEL_TRANSITIONS
        if(strcmp(argv[4],"intel_cpufreq") || !intel_levels(argv[5],levels))return 2;
#else
        if(strcmp(argv[4],"amd-acpi") || !amd_plan(argv[5],argv[6],levels))return 2;
#endif
        for(int i=0;i<2;i++) {
            const char *s=argv[i+2];
            if(strlen(s)<6 || strlen(s)>7 || *s=='0' || strspn(s,"0123456789")!=strlen(s))return 2;
            f[i]=(unsigned)atoi(s);
            if(f[i]!=levels[0] && f[i]!=levels[1] && f[i]!=levels[2])return 2;
        }
        if(f[0]==f[1])return 2;
        char *end;
        tsc_mhz=strtod(argv[7],&end);
        if(*end || !isfinite(tsc_mhz) || tsc_mhz<100 || tsc_mhz>10000)return 2;
        trace_calibration_path=argv[8];
        trace_online=argv[6];
        background_requested=levels[0];
        trace30=1;
        cpu=2;ftalat_port_init(cpu);pinCPU((int)cpu);
#ifdef FTALAT_INTEL_TRANSITIONS
        verify_environment();
        open_block_report(report_path);
#endif
        return trace_requests(f[0],f[1],NULL,!strcmp(argv[1],"trace-30ms")?TRIALS:2U,0);
    }
#ifdef FTALAT_INTEL_TRANSITIONS
    return 2;
#endif
    if(argc==6 && (!strcmp(argv[1],"grid-sweep") || !strcmp(argv[1],"grid-sweep-pilot"))) {
        unsigned start=sweep_khz(argv[2]),target=sweep_khz(argv[3]);
        int pilot=!strcmp(argv[1],"grid-sweep-pilot");
        if(!start || !target || start==target || strcmp(argv[5],"0"))return 2;
        cpu=2;ftalat_port_init(cpu);pinCPU((int)cpu);
        return trace_requests(start,target,argv[4],pilot?10U:100U,1);
    }
    if(argc==5 && !strcmp(argv[1],"grid-latency") &&
       ((!strcmp(argv[2],"2800000") && !strcmp(argv[3],"1500000")) ||
        (!strcmp(argv[2],"1500000") && !strcmp(argv[3],"2800000")))) {
        cpu=2;ftalat_port_init(cpu);pinCPU((int)cpu);
        return trace_requests((unsigned)atoi(argv[2]),(unsigned)atoi(argv[3]),argv[4],TRIALS,0);
    }
    const char *post_path=NULL;
    if(argc==10 && !strcmp(argv[1],"wait-5ms") && !strcmp(argv[7],"1500000") &&
       !strcmp(argv[8],"--compare-median"))post_path=argv[--argc];
    if(argc==9 && !strcmp(argv[8],"--compare-median")){compare_median=1;argc--;}
    if((argc!=7 && argc!=8) || (strcmp(argv[1],"iqr-stable") && strcmp(argv[1],"wait-5ms")) ||
       !((!strcmp(argv[2],"2800000") && !strcmp(argv[3],"1500000")) ||
         (!strcmp(argv[2],"1500000") && !strcmp(argv[3],"2800000")))) {
        fputs("Usage: adapted_ftalat iqr-stable|wait-5ms START_KHZ TARGET_KHZ NEW_CALIBRATION_CSV NEW_RAW_TXT NEW_TRIALS_CSV [BACKGROUND_KHZ [--compare-median [NEW_POST_CSV]]]\n",stderr);return 2;
    }
    if(argc==8) {
        if(strcmp(argv[7],"1500000") && strcmp(argv[7],"2800000")) {
            fputs("Invalid background frequency\n",stderr);return 2;
        }
        background_requested=(unsigned)strtoul(argv[7],NULL,10);
    }
    strategy=argv[1];cpu=2;requested=1500000;
    unsigned start=(unsigned)strtoul(argv[2],NULL,10),target=(unsigned)strtoul(argv[3],NULL,10);
    ftalat_port_init(cpu);pinCPU((int)cpu);
    if(post_path) {
        if(sched_getscheduler(0)!=SCHED_OTHER)ftalat_abort("post monitor requires normal scheduling");
        post_stream=fopen(post_path,"wx");
        post=malloc(PILOT_N*sizeof(*post));
        if(!post_stream || !post)ftalat_abort("post monitor initialization failed");
        memset(post,0,PILOT_N*sizeof(*post));
    }
    if(atexit(output) || atexit(pilot_output) || openFreqSetterFiles())ftalat_abort("adapted initialization failed");
    calibration_output=fopen(argv[4],"wx");raw_output=fopen(argv[5],"wx");trace_output=fopen(argv[6],"wx");
    if(!calibration_output || !raw_output || !trace_output)ftalat_abort("cannot create new adapted output files");
    fprintf(stderr,"ADAPTED_MODE version=9 strategy=%s start_khz=%u target_khz=%u trials=%u paper_equivalent=0\n",strategy,start,target,PILOT_N);
    fprintf(stderr,"ADAPTED_BACKGROUND khz=%u\n",background_requested);
    verify_environment();
    unsigned sb=start==2800000?0:1,tb=1-sb;
    calibrate(&startup_refs[1],target,tb);calibrate(&startup_refs[0],start,sb);
    calibrate_matched(&refs[1],target,tb+2);calibrate_matched(&refs[0],start,sb+2);
    if(!ftalat_calibration_separated(refs[0].low,refs[0].high,refs[1].low,refs[1].high))ftalat_abort("adapted calibration invalid/overlapping");
    control();
    for(unsigned i=0;i<used;i++)if(!strcmp(rows[i].kind,"control-frequency")) {
        const struct row *r=&rows[i];
        uint64_t wall=r->end_ns-r->start_ns;
        double fraction=wall?(double)r->cpu_ns/wall:0;
        double khz=r->cpu_ns?(double)r->cycles*1000000.0/r->cpu_ns:0;
        if(!r->cycles || wall<5000000ULL || fraction<.90 || fraction>1.05 || khz<r->khz*.95 || khz>r->khz*1.05)
            ftalat_abort("adapted control cycles/CPU-time/frequency gate failed");
    }
    struct rusage before,after;
    if(getrusage(RUSAGE_SELF,&before))ftalat_abort("cannot read pilot context switches");
    run_pilot();
    if(getrusage(RUSAGE_SELF,&after))ftalat_abort("cannot read pilot context switches");
    fprintf(stderr,"PILOT_SWITCHES voluntary=%ld involuntary=%ld\n",
            after.ru_nvcsw-before.ru_nvcsw,after.ru_nivcsw-before.ru_nivcsw);
    closeFreqSetterFiles();pilot_output();output();
    if(post)write_post();
    fprintf(stderr,"ADAPTED_COMPLETE trials=%u strategy=%s paper_equivalent=0 probe_rows=%u\n",attempted,strategy,used);
    return 0;
}
