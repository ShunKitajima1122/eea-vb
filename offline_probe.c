/* SPDX-License-Identifier: GPL-3.0-or-later
 * Online/offline contrast using the SAME run_pilot in all four conditions.
 */
#define _GNU_SOURCE
#include <stdint.h>
static int fixed_path;
static const char *expected_online;
static void experimental_target(unsigned cpu,unsigned khz);
static uint64_t experimental_return(unsigned khz);
#define FTALAT_TARGET_REQUEST(cpu,khz) experimental_target(cpu,khz)
#define FTALAT_RETURN_REQUEST(khz) experimental_return(khz)
#define FTALAT_ONLINE_EXPECTED expected_online
#define FTALAT_RAW_HEADER "# method=offline_probe_v1 strategy=%s paper_equivalent=0\n"
#define main unused_adapted_main
#include "adapted_ftalat.c"
#undef main

static void experimental_target(unsigned c,unsigned khz) {
    if(!fixed_path)setFreq(c,khz);
}
static uint64_t experimental_return(unsigned khz) {
    return fixed_path?now_ns(CLOCK_MONOTONIC_RAW):request_frequency(khz);
}
int main(int argc,char **argv) {
    if(argc!=8 || (strcmp(argv[1],"fixed-path") && strcmp(argv[1],"transition")) ||
       (strcmp(argv[2],"online") && strcmp(argv[2],"offline")) ||
       (strcmp(argv[3],"iqr-stable") && strcmp(argv[3],"wait-5ms")) || strcmp(argv[7],"offline-probe-v1")) {
        fputs("Usage: offline_probe fixed-path|transition online|offline STRATEGY CALIBRATION_CSV RAW_TXT TRIALS_CSV offline-probe-v1\n",stderr);return 2;
    }
    fixed_path=!strcmp(argv[1],"fixed-path");
    expected_online=!strcmp(argv[2],"offline")?"0,2":"0-15";
    strategy=argv[3];cpu=2;requested=1500000;background_requested=1500000;
    ftalat_port_init(cpu);pinCPU(2);
    if(atexit(output) || atexit(pilot_output) || openFreqSetterFiles())ftalat_abort("offline probe initialization failed");
    calibration_output=fopen(argv[4],"wx");raw_output=fopen(argv[5],"wx");trace_output=fopen(argv[6],"wx");
    if(!calibration_output || !raw_output || !trace_output)ftalat_abort("offline probe output exists/unwritable");
    alarm(120);
    fprintf(stderr,"OFFLINE_PROBE_MODE mode=%s topology=%s strategy=%s trials=100 paper_equivalent=0\n",argv[1],argv[2],strategy);
    verify_environment();
    calibrate(&startup_refs[1],2800000,0);calibrate(&startup_refs[0],1500000,1);
    calibrate_matched(&refs[1],2800000,2);calibrate_matched(&refs[0],1500000,3);
    if(!ftalat_calibration_separated(refs[0].low,refs[0].high,refs[1].low,refs[1].high))ftalat_abort("offline probe calibration overlap");
    control();
    for(unsigned i=0;i<used;i++)if(!strcmp(rows[i].kind,"control-frequency")) {
        struct row *r=&rows[i];uint64_t wall=r->end_ns-r->start_ns;
        double fraction=wall?(double)r->cpu_ns/wall:0;
        double khz=r->cpu_ns?(double)r->cycles*1000000.0/r->cpu_ns:0;
        if(!r->cycles || wall<5000000ULL || fraction<.90 || fraction>1.05 || khz<r->khz*.95 || khz>r->khz*1.05)
            ftalat_abort("offline probe control frequency gate failed");
    }
    if(fixed_path)refs[0]=refs[1];
    /* Only the fixed-path target/return WRITES are suppressed; all sampling,
       detection, validation and waits run through v9's exact shared function.
       run_pilot's initial 2.8GHz request and 20ms preparation still take place. */
    run_pilot();
    verify_environment();closeFreqSetterFiles();pilot_output();output();
    fprintf(stderr,"OFFLINE_PROBE_COMPLETE mode=%s topology=%s trials=100 probe_rows=566\n",argv[1],argv[2]);
    return 0;
}
