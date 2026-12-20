/* SPDX-License-Identifier: GPL-3.0-or-later
 * v8 diagnostic companion. This is NOT a latency benchmark.
 * Reuses author loop.h and CI formulas; never changes normal ftalat decisions.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <glob.h>
#include <limits.h>
#include <math.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "patched/portability.h"
#include "patched/FreqSetter.h"
#include "patched/FreqGetter.h"
#include "patched/utils.h"
#include "patched/ConfInterval.h"
#include "patched/loop.h"

#ifndef FTALAT_BACKGROUND_REQUEST
#define FTALAT_BACKGROUND_REQUEST 1500000U
#endif
#define CAL_N 10000U
#define BLOCK_N 100U
#define CONTROL_BLOCKS 30U
#define TRIALS 10U
#define LIMIT 1000000U
#ifndef FTALAT_COMPANION_CAPACITY
#define FTALAT_COMPANION_CAPACITY 512U
#endif
#define CAPACITY FTALAT_COMPANION_CAPACITY
#ifndef FTALAT_COMPANION_TAG
#define FTALAT_COMPANION_TAG "# version=8; reference=200ms-warmup then shared 100-sample acquisition; startup-reference=v7-style comparison only"
#endif
struct reference { unsigned khz; double mean,sd; unsigned long low,high,q1,q3; };
struct row {
    const char *kind; int trial,checkpoint_us,iterations;
    unsigned khz,n; uint64_t request_ns,detected_ns,start_ns,end_ns,cpu_ns,cycles;
    unsigned long first,low,high,ref_low,ref_high;
    double mean,sd; int overlap;
};
static struct row rows[CAPACITY];
static unsigned used,cpu,requested;
static unsigned long samples[CAL_N];
static struct reference refs[2]; /* 0=start, 1=target */
static struct reference startup_refs[2];
static unsigned long calibration_samples[4][CAL_N];
static unsigned calibration_counts[4];
static FILE *calibration_output;
static int output_done;

static uint64_t now_ns(clockid_t id) {
    struct timespec t;
    if(clock_gettime(id,&t))ftalat_abort("diagnostic clock failed");
    return (uint64_t)t.tv_sec*1000000000ULL+(uint64_t)t.tv_nsec;
}
static uint64_t cycles_read(void) {
#ifdef FTALAT_TIMED_CYCLES
    if(FTALAT_TIMED_CYCLES) {
        /* --cycles-times pins the event and reports both scheduling times.
         * Reject partial PMU coverage instead of treating it as a slowdown. */
        struct { uint64_t cycles,enabled,running; } sample;
        static uint64_t enabled,running;
        static int in_block;
        if(read(4,&sample,sizeof(sample))!=(ssize_t)sizeof(sample))
            ftalat_abort("pinned cycles counter unavailable");
        if(in_block && (sample.running<=running || sample.enabled-enabled!=sample.running-running))
            ftalat_abort("incomplete PMU coverage in request trace");
        enabled=sample.enabled;running=sample.running;in_block=!in_block;
        return sample.cycles;
    }
#endif
    uint64_t c;
    if(read(4,&c,sizeof(c))!=(ssize_t)sizeof(c))ftalat_abort("diagnostic cycles read failed");
    return c;
}
static void active_until(uint64_t deadline) {
    while(now_ns(CLOCK_MONOTONIC_RAW)<deadline) { }
}
static void active_us(unsigned us) {
    active_until(now_ns(CLOCK_MONOTONIC_RAW)+(uint64_t)us*1000);
}
static struct row *new_row(const char *kind,int trial,unsigned khz,int offset,
                           uint64_t request,uint64_t detected,int iterations) {
    if(used==CAPACITY)ftalat_abort("diagnostic row capacity exhausted");
    struct row *r=&rows[used++];
    r->kind=kind;r->trial=trial;r->khz=khz;r->checkpoint_us=offset;
    r->request_ns=request;r->detected_ns=detected;r->iterations=iterations;r->overlap=-1;
    return r;
}
static void summarize(struct row *r,const struct reference *ref,unsigned n) {
    r->n=n;r->mean=average(n,samples);r->sd=sd(n,r->mean,samples);
    confidenceInterval(n,r->mean,r->sd,&r->low,&r->high);
    if(ref){r->ref_low=ref->low;r->ref_high=ref->high;
        r->overlap=!(r->high<ref->low || r->low>ref->high);}
}
/* Shared acquisition call site for calibration blocks, controls and checks.
 * GCC must not inline/clone a specialized version for each caller. The optional
 * detected sample predates these counter/clock windows. */
static __attribute__((noinline,noclone)) void collect_samples(struct row *r,unsigned n,
                                                              int have_first,unsigned long first) {
    uint64_t c0=cycles_read(),t0=now_ns(CLOCK_THREAD_CPUTIME_ID);
    r->start_ns=now_ns(CLOCK_MONOTONIC_RAW);
    unsigned i=0;
    if(have_first)samples[i++]=first;
    for(;i<n;i++)samples[i]=loop();
    r->end_ns=now_ns(CLOCK_MONOTONIC_RAW);
    uint64_t t1=now_ns(CLOCK_THREAD_CPUTIME_ID),c1=cycles_read();
    if(t1>t0)r->cpu_ns=t1-t0;
    if(c1>=c0)r->cycles=c1-c0;
    r->first=samples[0];
}
static struct row *block(const char *kind,int trial,const struct reference *ref,
                         int offset,uint64_t request,uint64_t detected,int iterations,
                         int have_first,unsigned long first) {
    struct row *r=new_row(kind,trial,ref->khz,offset,request,detected,iterations);
    collect_samples(r,BLOCK_N,have_first,first);
    summarize(r,ref->low && ref->high?ref:NULL,BLOCK_N);return r;
}
static void frequency_probe(const char *kind,int trial,unsigned khz) {
    struct row *r=new_row(kind,trial,khz,-1,0,0,-1);
    uint64_t c0=cycles_read(),t0=now_ns(CLOCK_THREAD_CPUTIME_ID);
    r->start_ns=now_ns(CLOCK_MONOTONIC_RAW);
    active_until(r->start_ns+5000000ULL);
    r->end_ns=now_ns(CLOCK_MONOTONIC_RAW);
    uint64_t t1=now_ns(CLOCK_THREAD_CPUTIME_ID),c1=cycles_read();
    if(t1>t0)r->cpu_ns=t1-t0;
    if(c1>=c0)r->cycles=c1-c0;
}
static uint64_t request_frequency(unsigned khz) {
    setFreq(cpu,khz);requested=khz;return now_ns(CLOCK_MONOTONIC_RAW);
}
static int read_word(const char *path,char *value,size_t n) {
    FILE *f=fopen(path,"r");if(!f)return -1;
    int ok=fgets(value,(int)n,f)!=NULL;fclose(f);
    if(!ok)return -1;
    value[strcspn(value,"\r\n")]=0;return 0;
}
#ifdef FTALAT_INTEL_TRANSITIONS
/* policy IDs need not be the same as the logical CPU IDs.  The caller
 * supplies the preflight plan in the same lexical order as glob(). */
struct intel_policy { unsigned id,member,minimum; };
static struct intel_policy *intel_policies;
static size_t intel_count;
static void intel_plan(const char *plan) {
    size_t count=1;
    for(const char *p=plan;*p;p++)if(*p==',')count++;
    intel_policies=calloc(count,sizeof(*intel_policies));
    if(!intel_policies)ftalat_abort("cannot allocate policy checks");
    unsigned targets=0;
    while(intel_count<count) {
        struct intel_policy *p=&intel_policies[intel_count++];
        int used=0;
        if(sscanf(plan,"%u:%u:%u%n",&p->id,&p->member,&p->minimum,&used)!=3 ||
           !p->minimum || plan[used]!=(intel_count<count?',':'\0'))
            ftalat_abort("invalid Intel policy plan");
        if(p->member==2)targets++;
        plan+=used+(intel_count<count);
    }
    if(targets!=1)ftalat_abort("missing or duplicate target policy");
}
static void intel_request_check(unsigned observed) {
    /* userspace reports policy->cur, which can be a rounded P-state. Use
     * the PMU-checked calibration readback for each endpoint thereafter.
     * Discovery itself must be able to reject non-tracking candidates. */
#ifndef FTALAT_INTEL_SCAN
    static unsigned khz[2],readback[2];
    for(unsigned i=0;i<2;i++) {
        if(!khz[i]){khz[i]=requested;readback[i]=observed;return;}
        if(khz[i]==requested) {
            if(readback[i]!=observed)ftalat_abort("Intel target request changed");
            return;
        }
    }
    ftalat_abort("unexpected Intel endpoint");
#else
    (void)observed;
#endif
}
static void verify_environment(void) {
    char value[16384],path[PATH_MAX];
    if(cpu!=2 || sched_getcpu()!=2 || !FTALAT_ONLINE_EXPECTED ||
       read_word("/sys/devices/system/cpu/intel_pstate/no_turbo",value,sizeof(value)) || strcmp(value,"1") ||
       read_word("/sys/devices/system/cpu/online",value,sizeof(value)) ||
       strcmp(value,FTALAT_ONLINE_EXPECTED))ftalat_abort("Intel Turbo, CPU or topology changed");
    glob_t paths={0};
    if(glob("/sys/devices/system/cpu/cpufreq/policy*",0,NULL,&paths) || !intel_count)
        ftalat_abort("Intel policies unavailable");
    size_t active=0;
    for(size_t i=0;i<paths.gl_pathc;i++) {
        const char *dir=paths.gl_pathv[i];
        unsigned id,member;
        snprintf(path,sizeof(path),"%s/affected_cpus",dir);
        if(read_word(path,value,sizeof(value)))ftalat_abort("cannot read Intel policy membership");
        if(!*value)continue;
        char extra;
        if(active>=intel_count || sscanf(strrchr(dir,'/'),"/policy%u%c",&id,&extra)!=1 ||
           sscanf(value,"%u%c",&member,&extra)!=1)ftalat_abort("unexpected Intel policy");
        const struct intel_policy *p=&intel_policies[active++];
        if(p->id!=id || p->member!=member)ftalat_abort("Intel policy membership changed");
        if(member==2) {
            snprintf(path,sizeof(path),"%s/related_cpus",dir);
            if(read_word(path,value,sizeof(value)) || strcmp(value,"2"))
                ftalat_abort("Intel target policy sharing changed");
        }
        const char *attrs[]={"scaling_driver","scaling_governor","scaling_setspeed"};
        const char *expected[]={"intel_cpufreq","userspace"};
        for(unsigned j=0;j<3;j++) {
            snprintf(path,sizeof(path),"%s/%s",dir,attrs[j]);
            if(read_word(path,value,sizeof(value)) || (j<2 && strcmp(value,expected[j])))
                ftalat_abort("Intel policy driver or governor changed");
        }
        unsigned observed;
        if(sscanf(value,"%u%c",&observed,&extra)!=1 || !observed)ftalat_abort("invalid Intel request");
        if(member==2 && requested)intel_request_check(observed);
        else if(observed!=p->minimum)ftalat_abort("Intel policy minimum request changed");
    }
    globfree(&paths);
    if(active!=intel_count || sched_getcpu()!=2)ftalat_abort("Intel policy or affinity changed");
}
#else
static void verify_environment(void) {
    char value[128],path[512];glob_t g={0};
    if(read_word("/sys/devices/system/cpu/cpufreq/boost",value,sizeof(value)) || strcmp(value,"0"))
        ftalat_abort("diagnostic global Boost changed");
#ifdef FTALAT_ONLINE_EXPECTED
    const char *online=FTALAT_ONLINE_EXPECTED;
    if(online && (read_word("/sys/devices/system/cpu/online",value,sizeof(value)) || strcmp(value,online)))
        ftalat_abort("experimental online topology changed");
    const int reduced=online && !strcmp(online,"0,2");
    unsigned last=15;
    char tail;
    if(online && !reduced && (sscanf(online,"0-%4u%c",&last,&tail)!=1 || last<2 || last>=4096))
        ftalat_abort("unsupported experimental online topology");
    unsigned char seen[4096]={0};
    unsigned active_count=0;
#endif
    if(glob("/sys/devices/system/cpu/cpufreq/policy*",0,NULL,&g) || !g.gl_pathc)
        ftalat_abort("diagnostic policies unavailable");
    for(size_t i=0;i<g.gl_pathc;i++) {
        unsigned id;const char *base=strrchr(g.gl_pathv[i],'/');
        if(!base || sscanf(base,"/policy%u",&id)!=1)ftalat_abort("bad diagnostic policy path");
#ifdef FTALAT_ONLINE_EXPECTED
        if(online) {
            if(id>last || seen[id])ftalat_abort("unexpected experimental policy");
            seen[id]=1;
            /* Offline policies can return EOF. Do not read their attributes. */
            if(reduced && id!=0 && id!=2)continue;
            active_count++;
            snprintf(path,sizeof(path),"%s/affected_cpus",g.gl_pathv[i]);
            char active[32];snprintf(active,sizeof(active),"%u",id);
            if(read_word(path,value,sizeof(value)) || strcmp(value,active))
                ftalat_abort("active policy CPU membership changed");
        }
#endif
        const char *attrs[]={"scaling_governor","scaling_setspeed","boost"};
        char expected[32];snprintf(expected,sizeof(expected),"%u",id==cpu?requested:FTALAT_BACKGROUND_REQUEST);
        const char *wants[]={"userspace",expected,"0"};
        for(unsigned a=0;a<3;a++) {
            snprintf(path,sizeof(path),"%s/%s",g.gl_pathv[i],attrs[a]);
            if(read_word(path,value,sizeof(value)) || strcmp(value,wants[a]))
                ftalat_abort("diagnostic policy governor/request/Boost changed");
        }
    }
    globfree(&g);
#ifdef FTALAT_ONLINE_EXPECTED
    if(online && active_count!=(reduced?2U:last+1))
        ftalat_abort("active experimental policy missing");
#endif
    if(sched_getcpu()!=(int)cpu)ftalat_abort("diagnostic CPU affinity changed");
}
#endif
static void finish_reference(struct row *r,struct reference *ref,unsigned khz) {
    summarize(r,NULL,CAL_N);ref->khz=khz;ref->mean=r->mean;ref->sd=r->sd;
    ref->low=r->low;ref->high=r->high;
    interQuartileRange(CAL_N,samples,&ref->q1,&ref->q3);
    fprintf(stderr,"PROBE_REFERENCE kind=%s khz=%u mean=%.6f sd=%.6f ci=[%lu,%lu] iqr=[%lu,%lu]\n",
            r->kind,khz,ref->mean,ref->sd,ref->low,ref->high,ref->q1,ref->q3);
    verify_environment();
}
/* Retain the v7-style startup acquisition as an explicit diagnostic reference.
 * It is saved and compared, but never used for v8 detection/validation. */
static void calibrate(struct reference *ref,unsigned khz,unsigned bank) {
    uint64_t request=request_frequency(khz);waitCurFreq(cpu,khz);
    struct row *r=new_row("startup-reference",-1,khz,-1,request,0,-1);
    r->start_ns=now_ns(CLOCK_MONOTONIC_RAW);
    for(unsigned i=0;i<CAL_N;i++)samples[i]=loop();
    r->end_ns=now_ns(CLOCK_MONOTONIC_RAW);r->first=samples[0];
    memcpy(calibration_samples[bank],samples,sizeof(samples));calibration_counts[bank]=CAL_N;
    finish_reference(r,ref,khz);
}
static void calibrate_matched(struct reference *ref,unsigned khz,unsigned bank) {
    uint64_t request=request_frequency(khz);waitCurFreq(cpu,khz);active_us(200000);
    struct reference pending={.khz=khz};
    uint64_t first_ns=0,last_ns=0;unsigned long first=0;
    for(unsigned b=0;b<CAL_N/BLOCK_N;b++) {
        struct row *part=block("calibration-block",(int)b,&pending,-1,request,0,-1,0,0);
        if(!b){first_ns=part->start_ns;first=part->first;}
        last_ns=part->end_ns;
        memcpy(calibration_samples[bank]+b*BLOCK_N,samples,BLOCK_N*sizeof(samples[0]));
        calibration_counts[bank]+=BLOCK_N;
        if(b+1<CAL_N/BLOCK_N)active_us(1000);
    }
    memcpy(samples,calibration_samples[bank],sizeof(samples));
    struct row *r=new_row("reference",-1,khz,-1,request,0,-1);
    r->start_ns=first_ns;r->end_ns=last_ns;r->first=first;
    finish_reference(r,ref,khz);
}
static void control(void) {
    for(unsigned phase=0;phase<2;phase++) {
        const struct reference *ref=&refs[phase];
        uint64_t request=request_frequency(ref->khz);waitCurFreq(cpu,ref->khz);
        active_us(200000); /* fixed 200-ms active warmup; no further requests */
        unsigned matches=0;
        for(unsigned i=0;i<CONTROL_BLOCKS;i++) {
            matches+=(unsigned)block("control",(int)i,ref,-1,request,0,-1,0,0)->overlap;
            active_us(1000);
        }
        frequency_probe("control-frequency",-1,ref->khz);verify_environment();
        fprintf(stderr,"PROBE_CONTROL khz=%u matching_blocks=%u total_blocks=%u (diagnostic, not a latency gate)\n",
                ref->khz,matches,CONTROL_BLOCKS);
    }
}
static unsigned long detect(unsigned long low,unsigned long high,int *iterations) {
    for(unsigned n=0;n<LIMIT;n++) {
        unsigned long t=loop();
        if(t>=low && t<=high){*iterations=(int)n;return t;}
    }
    *iterations=(int)LIMIT;return 0;
}
static void settling(void) {
    const struct reference *start=&refs[0],*target=&refs[1];
    /* Integer sample bounds exactly equivalent to the original floating tests. */
    unsigned long return_low=(unsigned long)ceil(start->low*.95);
    unsigned long return_high=(unsigned long)floor(start->high*1.05);
    const unsigned offsets[]={100,500,1000,5000,10000};
    unsigned immediate=0,late=0;
    for(unsigned trial=0;trial<TRIALS;trial++) {
        uint64_t request=request_frequency(start->khz);
        active_us(20000);
        block("baseline",(int)trial,start,-1,request,0,-1,0,0);
        request=request_frequency(target->khz);
        int tries;unsigned long first=detect(target->q1,target->q3,&tries);
        uint64_t arrival=now_ns(CLOCK_MONOTONIC_RAW);
        if(!first) {
            new_row("target-detection-limit",(int)trial,target->khz,-1,request,arrival,tries);
            ftalat_failure_snapshot("probe-target-limit",cpu);ftalat_abort("diagnostic target detection limit");
        }
        block("target-validation",(int)trial,target,-1,request,arrival,tries,1,first);
        request=request_frequency(start->khz);
        first=detect(return_low,return_high,&tries);arrival=now_ns(CLOCK_MONOTONIC_RAW);
        if(!first) {
            new_row("return-detection-limit",(int)trial,start->khz,-1,request,arrival,tries);
            ftalat_failure_snapshot("probe-return-limit",cpu);ftalat_abort("diagnostic return detection limit");
        }
        immediate+=(unsigned)block("return-validation",(int)trial,start,0,request,arrival,tries,1,first)->overlap;
        for(unsigned i=0;i<sizeof(offsets)/sizeof(offsets[0]);i++) {
            active_until(arrival+(uint64_t)offsets[i]*1000);
            struct row *r=block("return-checkpoint",(int)trial,start,(int)offsets[i],request,arrival,-1,0,0);
            if(offsets[i]==10000)late+=(unsigned)r->overlap;
        }
        frequency_probe("return-frequency",(int)trial,start->khz);verify_environment();
    }
    fprintf(stderr,"PROBE_SETTLING immediate_matching=%u late_10ms_matching=%u trials=%u (not latency validation)\n",
            immediate,late,TRIALS);
}
static void output(void) {
    if(output_done)return;
    output_done=1;
    puts("# diagnostic_only=1 latency_validated=0; companion binary, not original runTest call sites");
    puts(FTALAT_COMPANION_TAG);
    puts("# checkpoint_us is earliest offset after first return detection; actual times retained; active waits");
    puts("# short-block cycles are approximate: timing/read overhead and detected first sample are not in identical windows");
    puts("kind,trial,requested_khz,checkpoint_us,request_done_ns,detection_ns,block_start_ns,block_end_ns,sample_count,first_ticks,mean_ticks,sd_ticks,ci_low,ci_high,ref_low,ref_high,ci_overlap,detection_retries,wall_ns,thread_cpu_ns,cycles,thread_cpu_fraction,thread_cpu_khz,cycles_valid");
    for(unsigned i=0;i<used;i++) {
        const struct row *r=&rows[i];uint64_t wall=r->end_ns>r->start_ns?r->end_ns-r->start_ns:0;
        int valid=wall && r->cpu_ns && r->cycles;
        double fraction=wall?(double)r->cpu_ns/wall:0;
        double khz=valid?(double)r->cycles*1000000.0/r->cpu_ns:0;
        printf("%s,%d,%u,%d,%llu,%llu,%llu,%llu,%u,%lu,%.6f,%.6f,%lu,%lu,%lu,%lu,%d,%d,%llu,%llu,%llu,%.6f,%.0f,%d\n",
            r->kind,r->trial,r->khz,r->checkpoint_us,(unsigned long long)r->request_ns,
            (unsigned long long)r->detected_ns,(unsigned long long)r->start_ns,(unsigned long long)r->end_ns,
            r->n,r->first,r->mean,r->sd,r->low,r->high,r->ref_low,r->ref_high,r->overlap,r->iterations,
            (unsigned long long)wall,(unsigned long long)r->cpu_ns,(unsigned long long)r->cycles,fraction,khz,valid);
    }
    if(fflush(stdout))ftalat_abort("diagnostic stdout flush failed");
    if(calibration_output) {
        fputs("reference_kind,requested_khz,sample_index,block_index,ticks\n",calibration_output);
        for(unsigned bank=0;bank<4;bank++) {
            const char *kind=bank<2?"startup-reference":"reference";
            unsigned khz=bank%2?1500000:2800000;
            for(unsigned i=0;i<calibration_counts[bank];i++)
                fprintf(calibration_output,"%s,%u,%u,%d,%lu\n",kind,khz,i,bank<2?-1:(int)(i/BLOCK_N),calibration_samples[bank][i]);
        }
        int bad=ferror(calibration_output);if(fclose(calibration_output))bad=1;
        calibration_output=NULL;
        if(bad)ftalat_abort("calibration raw output failed");
    }
}
#ifndef FTALAT_COMPANION_NO_MAIN
int main(int argc,char **argv) {
    if(argc!=3 || (strcmp(argv[1],"control") && strcmp(argv[1],"settling") && strcmp(argv[1],"all"))) {
        fputs("Usage: settling_probe control|settling|all NEW_CALIBRATION_CSV (EPYC 9175F CPU2 companion)\n",stderr);return 2;
    }
    cpu=2;requested=1500000;
    ftalat_port_init(cpu);pinCPU((int)cpu);
    if(atexit(output) || openFreqSetterFiles())ftalat_abort("diagnostic initialization failed");
    calibration_output=fopen(argv[2],"wx");
    if(!calibration_output)ftalat_abort("cannot create new calibration raw CSV");
    fprintf(stderr,"PROBE_MODE version=8 mode=%s diagnostic_only=1 latency_validated=0 trials=%u\n",argv[1],TRIALS);
    verify_environment();
    calibrate(&startup_refs[1],1500000,1);calibrate(&startup_refs[0],2800000,0);
    calibrate_matched(&refs[1],1500000,3);calibrate_matched(&refs[0],2800000,2);
    if(!ftalat_calibration_separated(refs[0].low,refs[0].high,refs[1].low,refs[1].high))
        ftalat_abort("diagnostic calibration invalid or overlapping");
    if(strcmp(argv[1],"settling"))control();
    if(strcmp(argv[1],"control"))settling();
    closeFreqSetterFiles();
    output();
    fprintf(stderr,"PROBE_COMPLETE diagnostic_only=1 latency_validated=0 rows=%u\n",used);
    return 0;
}
#endif
