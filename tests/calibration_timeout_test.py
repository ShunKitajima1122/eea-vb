#!/usr/bin/env python3
# Test actual waitCurFreq timeout routing using a fake clock/cycles; no CPUFreq operations.
from pathlib import Path
import subprocess
import tempfile
root=Path(__file__).resolve().parents[1]
code=r'''
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "FreqGetter.h"
#include "portability.h"
unsigned int ftalat_core_id=0;
FILE *openCPUFreqFile(unsigned int cpu,const char *name,const char *mode){(void)cpu;(void)name;(void)mode;errno=ENOENT;return NULL;}
unsigned long long ftalat_monotonic_us(void){static unsigned long long t;t+=3000000ULL;return t;}
void ftalat_failure_snapshot(const char *phase,unsigned int cpu){assert(cpu==0);assert(!strcmp(phase,"frequency-calibration-timeout"));fputs("SNAPSHOT_BEFORE_ABORT\n",stderr);}
void ftalat_abort(const char *message){assert(!strcmp(message,"frequency calibration timed out"));fputs("EXPECTED_TIMEOUT\n",stderr);exit(42);}
int main(void){
 FILE *counter=tmpfile();assert(counter);
 unsigned long long values[2]={0,15000000000ULL};
 assert(fwrite(values,sizeof(values),1,counter)==1);fflush(counter);rewind(counter);
 assert(dup2(fileno(counter),4)==4);
 waitCurFreq(0,1500000);return 1;
}
'''
with tempfile.TemporaryDirectory(prefix='ftalat-calibration-timeout-') as td:
 source=Path(td)/'test.c';binary=Path(td)/'test';source.write_text(code)
 subprocess.run(['gcc','-std=gnu11','-O2','-Wall','-Wextra','-Werror','-I'+str(root/'patched'),str(source),str(root/'patched/FreqGetter.c'),'-o',str(binary)],check=True)
 proc=subprocess.run([str(binary)],text=True,capture_output=True,timeout=5)
 assert proc.returncode==42,proc.stderr
 assert 'CALIBRATION_TIMEOUT cpu=0 target_khz=1500000' in proc.stderr
 assert proc.stderr.index('SNAPSHOT_BEFORE_ABORT') < proc.stderr.index('EXPECTED_TIMEOUT')
 print('PASS: actual waitCurFreq calibration timeout calls failure snapshot before abort')
