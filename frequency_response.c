/* SPDX-License-Identifier: GPL-3.0-or-later
 * Separate APERF/MPERF response experiment. No V-B detection loop is used.
 * FD3 is delegated by the unchanged guardian. RDPRU runs without privileges.
 */
#define _GNU_SOURCE
#include <cpuid.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <inttypes.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

struct point { uint64_t before,after,thread,aperf,mperf; };
struct record { const char *phase; int trial; unsigned khz,index; uint64_t request_begin,request_end; struct point a,b; };
static struct record *records;
static size_t used,capacity;
static unsigned requested;
static unsigned background_khz = 1500000;
static const char *topology;
static int dumped;

static void fail(const char *message) { fprintf(stderr,"FREQUENCY_RESPONSE_ERROR: %s (errno=%d)\n",message,errno);exit(1); }
static uint64_t clock_ns(clockid_t id) {
    struct timespec t;if(clock_gettime(id,&t))fail("clock_gettime");
    return (uint64_t)t.tv_sec*1000000000ULL+(uint64_t)t.tv_nsec;
}
#ifndef FREQUENCY_RESPONSE_TESTING
static uint64_t counter(unsigned selector) {
    unsigned lo,hi;
    /* RDPRU is not a timestamp. Keep compiler and dispatch ordering explicit;
       the pair remains sequential, not atomic. Read brackets are retained. */
    __asm__ volatile("lfence; .byte 0x0f,0x01,0xfd; lfence" : "=a"(lo),"=d"(hi) : "c"(selector) : "memory");
    return ((uint64_t)hi<<32)|lo;
}
#else
static uint64_t counter(unsigned selector);
#endif
static struct point sample(void) {
    struct point p;p.before=clock_ns(CLOCK_MONOTONIC_RAW);
    p.thread=clock_ns(CLOCK_THREAD_CPUTIME_ID);
    p.mperf=counter(0);p.aperf=counter(1);
    p.after=clock_ns(CLOCK_MONOTONIC_RAW);return p;
}
static uint64_t midpoint(struct point p) { return p.before+(p.after-p.before)/2; }
static void busy_until(uint64_t deadline) {
    /* Same active polling load in controls and transitions. No sleeps/PAUSE. */
    while(clock_ns(CLOCK_MONOTONIC_RAW)<deadline)__asm__ volatile("" ::: "memory");
}
static unsigned number(const char *s,unsigned lo,unsigned hi) {
    char *end;errno=0;unsigned long n=strtoul(s,&end,10);
    if(errno || !*s || *end || n<lo || n>hi)fail("invalid numeric argument");
    return (unsigned)n;
}
static int word(const char *path,char *value,size_t n) {
    FILE *f=fopen(path,"r");if(!f)return -1;
    int ok=fgets(value,(int)n,f)!=NULL;fclose(f);
    if(!ok)return -1;
    value[strcspn(value,"\r\n")]=0;return 0;
}
static void environment(void) {
    char value[128],path[512];
    if(word("/sys/devices/system/cpu/online",value,sizeof(value)) || strcmp(value,topology))fail("online topology changed");
    if(word("/sys/devices/system/cpu/cpufreq/boost",value,sizeof(value)) || strcmp(value,"0"))fail("global Boost changed");
    for(unsigned cpu=0;cpu<16;cpu++) {
        if(!strcmp(topology,"0,2") && cpu!=0 && cpu!=2)continue;
        const char *attrs[]={"affected_cpus","scaling_governor","scaling_setspeed","boost"};
        char id[24],khz[24];snprintf(id,sizeof(id),"%u",cpu);snprintf(khz,sizeof(khz),"%u",cpu==2?requested:background_khz);
        const char *values[]={id,"userspace",khz,"0"};
        for(unsigned j=0;j<4;j++) {
            snprintf(path,sizeof(path),"/sys/devices/system/cpu/cpufreq/policy%u/%s",cpu,attrs[j]);
            if(word(path,value,sizeof(value)) || strcmp(value,values[j]))fail("active policy configuration changed");
        }
    }
    if(sched_getcpu()!=2)fail("measurement moved off CPU2");
}
static void request(unsigned khz) {
    char text[24];int n=snprintf(text,sizeof(text),"%u",khz);
    if(lseek(3,0,SEEK_SET)<0 || write(3,text,(size_t)n)!=n)fail("frequency request");
    requested=khz;
}
static void dump(void) {
    if(dumped || !records)return;
    dumped=1;
    puts("phase,trial,requested_khz,index,request_begin_ns,request_end_ns,a_before_ns,a_after_ns,b_before_ns,b_after_ns,a_thread_ns,b_thread_ns,a_aperf,b_aperf,a_mperf,b_mperf");
    for(size_t i=0;i<used;i++) {
        struct record *r=&records[i];
        printf("%s,%d,%u,%u,%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64"\n",
               r->phase,r->trial,r->khz,r->index,r->request_begin,r->request_end,
               r->a.before,r->a.after,r->b.before,r->b.after,r->a.thread,r->b.thread,
               r->a.aperf,r->b.aperf,r->a.mperf,r->b.mperf);
    }
    if(fflush(stdout) || ferror(stdout)){fputs("FREQUENCY_RESPONSE_ERROR: output write failed\n",stderr);_exit(1);}
}
static void windows(const char *phase,int trial,unsigned khz,unsigned n,unsigned us,uint64_t begin,uint64_t end) {
    struct point a=sample();
    for(unsigned i=0;i<n;i++) {
        busy_until(midpoint(a)+(uint64_t)us*1000);
        struct point b=sample();
        if(used>=capacity)fail("record capacity exceeded");
        records[used++]=(struct record){phase,trial,khz,i,begin,end,a,b};a=b;
    }
}
static void calibration_gate(unsigned khz) {
    unsigned good=0;
    for(size_t i=used-30;i<used;i++) {
        struct point a=records[i].a,b=records[i].b;
        uint64_t wall=midpoint(b)-midpoint(a);
        if(b.aperf<=a.aperf || b.mperf<=a.mperf || b.thread<=a.thread || !wall)continue;
        double f=4200000.0*(double)(b.aperf-a.aperf)/(double)(b.mperf-a.mperf);
        double active=(double)(b.thread-a.thread)/(double)wall;
        if(f>=khz*.95 && f<=khz*1.05 && active>=.9 && active<=1.05 &&
           wall<=1500000 && a.after-a.before<=wall/10 && b.after-b.before<=wall/10)good++;
    }
    fprintf(stderr,"RESPONSE_CALIBRATION khz=%u nominal_khz=4200000 accepted=%u/30\n",khz,good);
    if(good<27)fail("fixed-frequency APERF/MPERF calibration gate failed; no trials started");
}
static void capability(void) {
    unsigned a,b,c,d;
    if(!__get_cpuid(0,&a,&b,&c,&d) || b!=0x68747541 || d!=0x69746e65 || c!=0x444d4163 ||
       !__get_cpuid(0x80000008,&a,&b,&c,&d) || !(b&(1U<<4)) || (d>>16)<1)
        fail("RDPRU APERF/MPERF not supported by CPUID; no settings changed");
    struct point p=sample();busy_until(p.after+1000000ULL);struct point q=sample();
    if(q.aperf<=p.aperf || q.mperf<=p.mperf)fail("RDPRU counters do not advance; no settings changed");
    fprintf(stderr,"RDPRU_CHECK pass=1 pair_read_ns=%"PRIu64" counter_aperf_delta=%"PRIu64" counter_mperf_delta=%"PRIu64"\n",
            p.after-p.before,q.aperf-p.aperf,q.mperf-p.mperf);
}
int main(int argc,char **argv) {
    if(argc==2 && !strcmp(argv[1],"--check")){capability();return 0;}
    if((argc!=8 && argc!=9) || strcmp(argv[7],"frequency-response-v1")) {
        fputs("Usage: frequency_response START_KHZ TARGET_KHZ WINDOW_US TRIALS POST_MS online|offline frequency-response-v1 [BACKGROUND_KHZ]\n",stderr);return 2;
    }
    unsigned start=number(argv[1],1500000,2800000),target=number(argv[2],1500000,2800000);
    unsigned us=number(argv[3],25,1000),trials=number(argv[4],1,50),post_ms=number(argv[5],10,200);
    if(argc==9)background_khz=number(argv[8],1500000,2800000);
    if((start!=1500000 && start!=2800000) || (target!=1500000 && target!=2800000) ||
       (background_khz!=1500000 && background_khz!=2800000) ||
       (strcmp(argv[6],"online") && strcmp(argv[6],"offline")))fail("unsupported condition");
    topology=!strcmp(argv[6],"offline")?"0,2":"0-15";
    if(getuid()==0 || geteuid()==0)fail("run measurement without root");
    cpu_set_t mask;CPU_ZERO(&mask);CPU_SET(2,&mask);
    if(sched_setaffinity(0,sizeof(mask),&mask))fail("pin CPU2");
    capability();
    char fdpath[256];ssize_t length=readlink("/proc/self/fd/3",fdpath,sizeof(fdpath)-1);
    if(length<0)fail("missing delegated FD3");
    fdpath[length]=0;
    if(strcmp(fdpath,"/sys/devices/system/cpu/cpufreq/policy2/scaling_setspeed"))fail("unexpected FD3");
    unsigned pre_n=(5000+us-1)/us,post_n=(post_ms*1000+us-1)/us;
    capacity=60+(size_t)trials*(pre_n+post_n);
    if(capacity>100000)fail("too many windows; reduce trials/post duration or increase window size");
    records=calloc(capacity,sizeof(*records));if(!records)fail("allocate records");
    if(atexit(dump))fail("atexit");
    alarm(120);
    requested=1500000;environment();
    for(unsigned i=0;i<2;i++) {
        unsigned khz=i?2800000:1500000;
        request(khz);busy_until(clock_ns(CLOCK_MONOTONIC_RAW)+200000000ULL);environment();
        windows("calibration",-1,khz,30,1000,0,0);
        calibration_gate(khz);
    }
    for(unsigned trial=0;trial<trials;trial++) {
        request(start);busy_until(clock_ns(CLOCK_MONOTONIC_RAW)+100000000ULL);environment();
        size_t first=used;
        windows("baseline",(int)trial,start,pre_n,us,0,0);
        uint64_t begin=clock_ns(CLOCK_MONOTONIC_RAW);request(target);uint64_t end=clock_ns(CLOCK_MONOTONIC_RAW);
        for(size_t j=first;j<used;j++){records[j].request_begin=begin;records[j].request_end=end;}
        windows("post",(int)trial,target,post_n,us,begin,end);environment();
    }
    dump();
    fprintf(stderr,"FREQUENCY_RESPONSE_COMPLETE trials=%u rows=%zu topology=%s start_khz=%u target_khz=%u\n",trials,used,argv[6],start,target);
    free(records);records=NULL;return 0;
}
