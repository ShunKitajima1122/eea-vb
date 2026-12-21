/* SPDX-License-Identifier: GPL-3.0-or-later
 * Unprivileged stationary controls. The guardian owns policy changes and
 * delegates CPU2 scaling_setspeed (3) and a pinned cycles event (4). */
#define FTALAT_COMPANION_NO_MAIN
#define FTALAT_INTEL_SCAN
#define FTALAT_TIMED_CYCLES 1
static const char *scan_online;
#define FTALAT_ONLINE_EXPECTED scan_online
#include "settling_probe.c"
#include "amd_calibration.h"
#include "intel_levels.h"

int main(int argc,char **argv) {
    if(argc!=4)return 2;
    intel_plan(argv[3]);
    scan_online=argv[1];
    cpu=2;
    ftalat_port_init(cpu);
    pinCPU(cpu);
    if(sched_getscheduler(0)!=SCHED_OTHER || openFreqSetterFiles())
        ftalat_abort("expected normal scheduling and delegated CPU2");
    verify_environment();
    FILE *fp=fopen(argv[2],"r");
    if(!fp)ftalat_abort("missing frequency candidates");
    puts("khz,window,cycles,thread_ns,wall_ns,pmu_mhz,limit_mhz,match");
    unsigned khz,n=0;
    while(fscanf(fp,"%u",&khz)==1) {
        if(++n>10000000/INTEL_STEP_KHZ-2 || khz<=INTEL_STEP_KHZ || khz>=10000000 || khz%INTEL_STEP_KHZ)
            ftalat_abort("invalid scan candidate");
        request_frequency(khz);
        active_us(40000);
        verify_environment();
        unsigned hits=0;
        for(unsigned j=0;j<3;j++) {
            uint64_t w0=now_ns(CLOCK_MONOTONIC_RAW),c0=cycles_read(),t0=now_ns(CLOCK_THREAD_CPUTIME_ID);
            active_us(5000);
            uint64_t dt=now_ns(CLOCK_THREAD_CPUTIME_ID)-t0,dc=cycles_read()-c0;
            uint64_t wall=now_ns(CLOCK_MONOTONIC_RAW)-w0;
            if(!dt || !dc || dt<.9*wall || dt>wall)ftalat_abort("invalid scan timing or PMU sample");
            double mhz=1000.*dc/dt,limit=pmu_limit_mhz(khz);
            unsigned hit=fabs(mhz-khz/1000.)<=limit;
            hits+=hit;
            printf("%u,%u,%llu,%llu,%llu,%.17g,%.17g,%u\n",khz,j,
                (unsigned long long)dc,(unsigned long long)dt,(unsigned long long)wall,mhz,limit,hit);
        }
        if(fflush(stdout) || ferror(stdout))ftalat_abort("scan output failed");
        if(hits==3) {
            verify_environment();
            closeFreqSetterFiles();
            fclose(fp);
            fprintf(stderr,"SCAN_COMPLETE khz=%u candidates=%u\n",khz,n);
            return 0;
        }
    }
    ftalat_abort("no matching frequency in scan");
    return 1;
}
