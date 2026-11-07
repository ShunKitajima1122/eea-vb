/* SPDX-License-Identifier: GPL-3.0-or-later; fake sysfs and frequency-unit tests. */
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../patched/FreqGetter.h"
#include "../patched/portability.h"
unsigned int ftalat_core_id;
static const char *table;
FILE *openCPUFreqFile(unsigned int cpu,const char *name,const char *mode) {
    assert(cpu==0 && !strcmp(mode,"r"));
    const char *s=NULL;
    if(!strcmp(name,"scaling_available_frequencies"))s=table;
    else if(!strcmp(name,"scaling_min_freq"))s="1000000";
    else if(!strcmp(name,"scaling_max_freq"))s="4200000";
    if(!s){errno=ENOENT;return NULL;}
    FILE *f=tmpfile();assert(f);fputs(s,f);rewind(f);return f;
}
void ftalat_abort(const char *s){fprintf(stderr,"%s\n",s);exit(1);}
unsigned long long ftalat_monotonic_us(void){return 1;}
void ftalat_failure_snapshot(const char *phase,unsigned int cpu){(void)phase;(void)cpu;}
int main(void) {
    table="4200000 2200000 1000000";
    initFreqInfo();assert(isFreqAvailable(0,2200000));assert(!isFreqAvailable(0,2100000));freeFreqInfo();
    table=NULL;
    initFreqInfo();assert(isFreqAvailable(0,2100000));assert(isFreqAvailable(0,1000000));
    assert(isFreqAvailable(0,4200000));assert(!isFreqAvailable(0,999999));assert(!isFreqAvailable(0,4200001));freeFreqInfo();
    table="";initFreqInfo();assert(isFreqAvailable(0,2100000));freeFreqInfo();
    assert(ftalat_cycles_khz(210000,50)==4200000.0);
    assert(ftalat_cycles_khz(420000,100)==4200000.0);
    assert(ftalat_cycles_khz(1,0)==0.0);
    puts("PASS: table, absent/empty table, bounds, actual elapsed-time kHz conversion");
}
