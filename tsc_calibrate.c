/* SPDX-License-Identifier: GPL-3.0-or-later; TSC-to-time calibration, 2026-10-17. */
#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include "patched/rdtsc.h"
static uint64_t now(void){struct timespec t;if(clock_gettime(CLOCK_MONOTONIC_RAW,&t)){perror("clock");exit(1);}return (uint64_t)t.tv_sec*1000000000ULL+t.tv_nsec;}
static int compare(const void *a,const void *b){double x=*(const double*)a,y=*(const double*)b;return (x>y)-(x<y);}
int main(int argc,char **argv){
    if(argc!=2){fprintf(stderr,"Usage: tsc_calibrate CPU\n");return 1;}
    char *end;errno=0;unsigned long cpu=strtoul(argv[1],&end,10);
    if(errno || *end || cpu>1048575)return 1;
    size_t n=CPU_ALLOC_SIZE(cpu+1);cpu_set_t *mask=CPU_ALLOC(cpu+1);if(!mask)return 1;
    CPU_ZERO_S(n,mask);CPU_SET_S(cpu,n,mask);
    if(sched_setaffinity(0,n,mask)){perror("affinity");CPU_FREE(mask);return 1;}CPU_FREE(mask);
    double values[5];puts("sample,elapsed_ns,tsc_ticks,ticks_per_us");
    for(unsigned i=0;i<5;i++){
        unsigned long long before,after;uint64_t t0=now();sync_rdtsc1(before);
        struct timespec delay={.tv_sec=0,.tv_nsec=200000000};while(nanosleep(&delay,&delay) && errno==EINTR){}
        sync_rdtsc2(after);uint64_t t1=now();
        values[i]=(double)(after-before)*1000.0/(double)(t1-t0);
        printf("%u,%" PRIu64 ",%llu,%.9f\n",i,t1-t0,after-before,values[i]);
    }
    qsort(values,5,sizeof(double),compare);
    fprintf(stderr,"tsc_ticks_per_us=%.9f\nrelative_spread=%.9f\n",values[2],(values[4]-values[0])/values[2]);
    if(values[2]<=0 || (values[4]-values[0])/values[2]>0.01){fputs("TSC calibration unstable\n",stderr);return 1;}
    return 0;
}
