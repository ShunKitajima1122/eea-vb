/* SPDX-License-Identifier: GPL-3.0-or-later; tests for reused upstream code. */
#include <assert.h>
#include <stdio.h>
#include <limits.h>
#include "../patched/portability.h"
#include "../patched/ConfInterval.h"
#include "../patched/loop.h"
int main(void){
 unsigned long samples[100],low,high;
 for(unsigned i=0;i<100;i++)samples[i]=1000;
 double mean=average(100,samples),sigma=sd(100,mean,samples);
 confidenceInterval(100,mean,sigma,&low,&high);
 assert(mean==1000 && sigma==0 && low==1000 && high==1000);
 for(unsigned i=0;i<100;i++)samples[i]=100-i;
 mean=average(100,samples);sigma=sd(100,mean,samples);
 confidenceInterval(100,mean,sigma,&low,&high);
 assert(mean==50.5 && low==44 && high==57);
 interQuartileRange(100,samples,&low,&high);
 assert(low==26 && high==76);
 for(unsigned i=0;i<100;i++)samples[i]=((unsigned long)(100-i)<<32)+i;
 interQuartileRange(100,samples,&low,&high);
 assert(low==((26UL<<32)+74) && high==((76UL<<32)+24));
 /* Reproduce the negative lower bound and overlapping ranges seen on EPYC 9175F.
    Standard deviations here reproduce the reported rounded bounds, not raw samples. */
 unsigned long target_low,target_high;
 confidenceInterval(10000,2711.16,168100.0,&low,&high);
 assert(low==0 && high==6006);
 confidenceInterval(10000,8078.81,291375.0,&target_low,&target_high);
 assert(target_low==2367 && target_high==13790);
 assert(!ftalat_calibration_separated(low,high,target_low,target_high));
 assert(!ftalat_calibration_separated(ULONG_MAX,6006,target_low,target_high));
 assert(ftalat_calibration_separated(900,1100,2900,3100));
 assert(!ftalat_calibration_separated(900,1100,1100,1300));
 assert(!ftalat_calibration_separated(1000,1200,1100,1300));
 confidenceInterval(100,100.0,1000000.0,&low,&high);assert(low==0 && high>=100);
 confidenceInterval(100,(double)ULONG_MAX,0.0,&low,&high);assert(low==ULONG_MAX && high==ULONG_MAX);
 assert(loop()>0);
 puts("PASS: statistics/IQR, original workload, negative CI regression and invalid/overlapping calibration rejection");
 return 0;
}
