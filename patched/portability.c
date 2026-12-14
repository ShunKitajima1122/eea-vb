/* SPDX-License-Identifier: GPL-3.0-or-later; package adapter, 2026-10-17. */
#define _GNU_SOURCE
#include "portability.h"
#include <fcntl.h>
#include <errno.h>
#include <string.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <sched.h>
#include <time.h>
#include <unistd.h>
unsigned int ftalat_core_id;
void ftalat_abort(const char *message) {fprintf(stderr,"FTALAT ERROR: %s\n",message);exit(EXIT_FAILURE);}
static void stop(int signal) {
    const char message[]="FTALAT interrupted; guardian will restore CPU settings.\n";
    ssize_t written=write(2,message,sizeof(message)-1);
    (void)written;
    _exit(signal==SIGALRM?124:128+signal);
}
unsigned long long ftalat_monotonic_us(void) {
    struct timespec t;
    if(clock_gettime(CLOCK_MONOTONIC_RAW,&t))ftalat_abort("monotonic clock failed");
    return (unsigned long long)t.tv_sec*1000000ULL+(unsigned long long)t.tv_nsec/1000;
}
void ftalat_port_init(unsigned int cpu) {
    if(!getuid() || !geteuid())ftalat_abort("measurement must not run as root");
#ifdef FTALAT_NO_CYCLES
    if(fcntl(4,F_GETFL)!=-1 || errno!=EBADF || fcntl(3,F_GETFL)<0 ||
       prctl(PR_GET_NO_NEW_PRIVS,0L,0L,0L,0L)!=1)
        ftalat_abort("latency-only requires guardian with FD 3 only and no_new_privs");
#define CYCLES_FD_LABEL "none"
#else
#define CYCLES_FD_LABEL "4"
    if(fcntl(3,F_GETFL)<0 || fcntl(4,F_GETFL)<0 || prctl(PR_GET_NO_NEW_PRIVS,0L,0L,0L,0L)!=1)
        ftalat_abort("use the privilege-separated guardian (FD 3/4 and no_new_privs required)");
#endif
    ftalat_core_id=cpu;
    struct sigaction action={0};action.sa_handler=stop;sigemptyset(&action.sa_mask);
    sigaction(SIGTERM,&action,NULL);sigaction(SIGINT,&action,NULL);sigaction(SIGHUP,&action,NULL);sigaction(SIGALRM,&action,NULL);
    alarm(FTALAT_WALL_SECONDS);
    struct sched_param p;
    if(sched_getparam(0,&p))ftalat_abort("cannot read scheduling parameters");
    fprintf(stderr,"MEASUREMENT uid=%lu euid=%lu cpu=%u scheduler=%d priority=%d fd_frequency=3 fd_cycles=" CYCLES_FD_LABEL "\n",
        (unsigned long)getuid(),(unsigned long)geteuid(),cpu,sched_getscheduler(0),p.sched_priority);
}

/* Read-only, outside the timed transition path, only after a controlled failure. */
static void diagnostic_attribute(const char *label,const char *path) {
    char value[256];
    int fd=open(path,O_RDONLY|O_CLOEXEC);
    if(fd<0){fprintf(stderr,"DIAGNOSTIC %s unavailable_errno=%d\n",label,errno);return;}
    ssize_t n=read(fd,value,sizeof(value)-1);int error=errno;close(fd);
    if(n<0){fprintf(stderr,"DIAGNOSTIC %s read_errno=%d\n",label,error);return;}
    value[n]=0;
    while(n>0 && (value[n-1]=='\n' || value[n-1]=='\r'))value[--n]=0;
    fprintf(stderr,"DIAGNOSTIC %s=%s\n",label,value);
}
static unsigned long long diagnostic_ns(clockid_t id) {
    struct timespec t;
    if(clock_gettime(id,&t))return 0;
    return (unsigned long long)t.tv_sec*1000000000ULL+(unsigned long long)t.tv_nsec;
}
void ftalat_failure_snapshot(const char *phase,unsigned int cpu) {
    fprintf(stderr,"DIAGNOSTIC_BEGIN phase=%s cpu=%u observed_cpu=%d (no frequency requests)\n",phase,cpu,sched_getcpu());
    for(unsigned fd=3;fd<=4;fd++) {
        char link[64],target[512];snprintf(link,sizeof(link),"/proc/self/fd/%u",fd);
        ssize_t n=readlink(link,target,sizeof(target)-1);
        if(n>=0){target[n]=0;fprintf(stderr,"DIAGNOSTIC fd%u_target=%s\n",fd,target);}
        else fprintf(stderr,"DIAGNOSTIC fd%u_target unavailable_errno=%d\n",fd,errno);
    }
    const char *names[]={"scaling_driver","scaling_governor","scaling_setspeed","scaling_min_freq",
                         "scaling_max_freq","scaling_cur_freq","cpuinfo_cur_freq","related_cpus","affected_cpus",
                         "freqdomain_cpus","cpuinfo_transition_latency","boost","cpb"};
    for(size_t i=0;i<sizeof(names)/sizeof(names[0]);i++) {
        char path[256];snprintf(path,sizeof(path),"/sys/devices/system/cpu/cpu%u/cpufreq/%s",cpu,names[i]);
        diagnostic_attribute(names[i],path);
    }
    diagnostic_attribute("global_boost","/sys/devices/system/cpu/cpufreq/boost");
    diagnostic_attribute("amd_pstate_status","/sys/devices/system/cpu/amd_pstate/status");
    unsigned long long c0,c1;
    unsigned long long wall0=diagnostic_ns(CLOCK_MONOTONIC_RAW),cpu0=diagnostic_ns(CLOCK_THREAD_CPUTIME_ID);
    if(wall0 && cpu0 && read(4,&c0,sizeof(c0))==(ssize_t)sizeof(c0)) {
        unsigned long long wall1;
        do {wall1=diagnostic_ns(CLOCK_MONOTONIC_RAW);}while(wall1 && wall1-wall0<5000000ULL);
        ssize_t count=read(4,&c1,sizeof(c1));
        unsigned long long cpu1=diagnostic_ns(CLOCK_THREAD_CPUTIME_ID);
        wall1=diagnostic_ns(CLOCK_MONOTONIC_RAW);
        if(count==(ssize_t)sizeof(c1) && c1>=c0 && cpu1>cpu0 && wall1>wall0) {
            fprintf(stderr,"DIAGNOSTIC_CYCLES window_wall_us=%.3f thread_cpu_us=%.3f thread_cpu_fraction=%.6f cycles=%llu wall_khz=%.0f thread_cpu_khz=%.0f unscaled_counter=1\n",
                    (wall1-wall0)/1000.0,(cpu1-cpu0)/1000.0,(double)(cpu1-cpu0)/(wall1-wall0),c1-c0,
                    (double)(c1-c0)*1000000.0/(wall1-wall0),(double)(c1-c0)*1000000.0/(cpu1-cpu0));
        } else fprintf(stderr,"DIAGNOSTIC_CYCLES unavailable\n");
    } else fprintf(stderr,"DIAGNOSTIC_CYCLES unavailable\n");
    char governor_path[256];
    snprintf(governor_path,sizeof(governor_path),"/sys/devices/system/cpu/cpu%u/cpufreq/scaling_governor",cpu);
    diagnostic_attribute("governor_after_probe",governor_path);
    fprintf(stderr,"DIAGNOSTIC_END phase=%s\n",phase);
}
