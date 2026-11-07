#!/usr/bin/env python3
# Exercise actual main with fake CPUFreq/guardian/scheduling APIs; no real CPU changes.
from pathlib import Path
import subprocess
import tempfile
root = Path(__file__).resolve().parents[1]
entry = (root / 'patched/main.c').read_text().split('int main(int argc, char** argv)', 1)[1]
entry = 'int measurement_entry(int argc, char** argv)' + entry
stubs = r'''
#define _GNU_SOURCE
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>
#include <errno.h>
static int policy,created,cancelled,joined,runs,cleaned,create_error;
static int test_sched_getscheduler(int pid){(void)pid;return policy;}
static int test_pthread_create(pthread_t *t,const pthread_attr_t *a,void *(*fn)(void*),void *arg){(void)a;(void)fn;(void)arg;*t=(pthread_t)0;created++;return create_error;}
static int test_pthread_cancel(pthread_t t){(void)t;cancelled++;return 0;}
static int test_pthread_join(pthread_t t,void **out){(void)t;(void)out;joined++;return 0;}
#define sched_getscheduler test_sched_getscheduler
#define pthread_create test_pthread_create
#define pthread_cancel test_pthread_cancel
#define pthread_join test_pthread_join
static void usage(void){}
static void ftalat_port_init(unsigned c){assert(c==2);}
static unsigned getCoreNumber(void){return 64;}
static void initFreqInfo(void){}
static int isFreqAvailable(unsigned c,unsigned f){return c==2 && (f==4200000 || f==1500000);}
static void cleanup(void){cleaned++;}
static void pinCPU(int c){assert(c==2);}
static void *thfn(void *p){return p;}
static int openFreqSetterFiles(void){return 0;}
static void runTest(unsigned from,unsigned to,unsigned cpu){assert(from==4200000 && to==1500000 && cpu==2);runs++;}
'''
checks = r'''
int main(void){
 char *args[]={"ftalat","-c","2","4200000","1500000",NULL};
 policy=SCHED_OTHER;
 assert(measurement_entry(5,args)==0);
 assert(created==0 && cancelled==0 && joined==0 && runs==1 && cleaned==1);
 policy=SCHED_FIFO;
 assert(measurement_entry(5,args)==0);
 assert(created==1 && cancelled==1 && joined==1 && runs==2 && cleaned==2);
 create_error=EAGAIN;
 assert(measurement_entry(5,args)==EXIT_FAILURE);
 assert(created==2 && cancelled==1 && joined==1 && runs==2 && cleaned==3);
 puts("PASS: actual main: no BATCH helper in normal mode; FIFO lifecycle; creation failure");
}
'''
with tempfile.TemporaryDirectory(prefix='ftalat-scheduling-test-') as td:
 source=Path(td)/'entry.c';binary=Path(td)/'entry'
 source.write_text(stubs+entry+checks)
 subprocess.run(['gcc','-std=gnu11','-O0','-Wall','-Wextra','-Werror',str(source),'-o',str(binary)],check=True)
 subprocess.run([str(binary)],check=True)
