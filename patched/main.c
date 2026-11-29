/* Modified 2026-10-24: optional buffered trial diagnostics; acceptance predicates unchanged. */
/*
 * ftalat - Frequency Transition Latency Estimator
 * Copyright (C) 2013 Universite de Versailles
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#define _GNU_SOURCE

#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <stdint.h>
#include <limits.h>
#include <pthread.h>
#include <unistd.h>
#include <sched.h>
#include <time.h>

#include "portability.h"
#include "CoreRelation.h"
#include "FreqGetter.h"
#include "FreqSetter.h"

#include "loop.h"
#include "measure.h"
#include "rdtsc.h"
#include "utils.h"

#ifdef _DUMP
   #include "dumpResults.h"
#endif

#include "ConfInterval.h"

#define NB_BENCH_META_REPET 10000
#define NB_VALIDATION_REPET 100
#ifndef FTALAT_COMPARE_MEDIAN
#define FTALAT_COMPARE_MEDIAN 0
#endif
#ifndef FTALAT_FIXED_CONTROL
#define FTALAT_FIXED_CONTROL 0
#endif
#ifndef FTALAT_FIXED_TIMESTAMPS
#define FTALAT_FIXED_TIMESTAMPS 0
#endif
#ifndef FTALAT_CAL_WARMUP_US
#define FTALAT_CAL_WARMUP_US 0
#endif
#ifndef FTALAT_CAL_SAMPLES
#define FTALAT_CAL_SAMPLES 0
#endif
#define NB_TRY_REPET_LOOP 1000000
#define NB_TRY_REPET 5

const float DIFF_OFFSET_PERCENTAGE = 25.0f;

unsigned long times[NB_BENCH_META_REPET] ;

unsigned long measurements[NB_REPORT_TIMES];
unsigned long measurements_late[NB_REPORT_TIMES];
unsigned long long measurements_timestamps[NB_REPORT_TIMES];

#ifndef FTALAT_TRIAL_DIAGNOSTICS
#define FTALAT_TRIAL_DIAGNOSTICS 0
#endif
#if FTALAT_TRIAL_DIAGNOSTICS || FTALAT_COMPARE_MEDIAN
enum { REJECT_TARGET_LIMIT=1, REJECT_TARGET_CI=2, REJECT_START_CI=4, REJECT_RETURN_LIMIT=8 };
#endif
#if FTALAT_TRIAL_DIAGNOSTICS
/* Diagnostic build only. No per-trial I/O; retain a bounded prefix in memory.
   Decision predicates, frequency requests and detection loops are unchanged. */
#define TRACE_CAP ((NB_REPORT_TIMES)<256?(NB_REPORT_TIMES):256)
struct trial_trace {
   unsigned reason, target_retries, return_retries, target_checked, start_checked;
   unsigned long target_first, start_first, target_low, target_high, start_low, start_high;
   unsigned long long_ticks, short_ticks;
   double target_mean, target_sd, start_mean, start_sd;
};
static struct trial_trace trial_traces[TRACE_CAP];
static unsigned trace_attempted, trace_accepted, trace_reasons[4];
static unsigned long trace_start_low,trace_start_high,trace_target_low,trace_target_high;
static void record_trial(unsigned trial,unsigned reason) {
   trace_attempted++;
   if(!reason)trace_accepted++;
   for(unsigned i=0;i<4;i++)if(reason&(1U<<i))trace_reasons[i]++;
   if(trial<TRACE_CAP)trial_traces[trial].reason=reason;
}
static void report_trial_diagnostics(void) {
   fputs("TRIAL_DIAGNOSTICS,trial,accepted,reason_mask,target_retries,target_first_ticks,target_checked,target_mean_ticks,target_sd_ticks,target_ci_low,target_ci_high,return_retries,start_first_ticks,start_checked,start_mean_ticks,start_sd_ticks,start_ci_low,start_ci_high,long_ticks,short_ticks,cal_target_low,cal_target_high,cal_start_low,cal_start_high\n",stderr);
   for(unsigned i=0;i<trace_attempted && i<TRACE_CAP;i++) {
      const struct trial_trace *t=&trial_traces[i];
      fprintf(stderr,"TRIAL_DIAGNOSTIC,%u,%u,%u,%u,%lu,%u,%.6f,%.6f,%lu,%lu,%u,%lu,%u,%.6f,%.6f,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu\n",
              i,(unsigned)!t->reason,t->reason,t->target_retries,t->target_first,t->target_checked,t->target_mean,t->target_sd,
              t->target_low,t->target_high,t->return_retries,t->start_first,t->start_checked,t->start_mean,t->start_sd,
              t->start_low,t->start_high,t->long_ticks,t->short_ticks,trace_target_low,trace_target_high,trace_start_low,trace_start_high);
   }
   fprintf(stderr,"TRIAL_SUMMARY attempted=%u accepted=%u target_limit=%u target_ci=%u start_ci=%u return_limit=%u trace_rows=%u\n",
           trace_attempted,trace_accepted,trace_reasons[0],trace_reasons[1],trace_reasons[2],trace_reasons[3],
           trace_attempted<TRACE_CAP?trace_attempted:(unsigned)TRACE_CAP);
}
#endif


static void report_measurements(unsigned int count)
{
   fprintf(stdout,"time-long\tabs. time\ttime-short\n");
   for (unsigned int i=0;i<count;i++)
      fprintf(stdout,"%lu\t%llu\t%lu\n",measurements[i],measurements_timestamps[i]-measurements_timestamps[0],measurements_late[i]);
   fflush(stdout);
}

void usage()
{
   fprintf(stdout,"./ftalat [-c coreID] startFreq targetFreq\n");
   fprintf(stdout,"\t-c coreID\t:\tto run the test on a precise core (default 0)\n");
}

// from http://stackoverflow.com/questions/1640258/need-a-fast-random-generator-for-c
static unsigned long x=123456789, y=362436069, z=521288629;

unsigned long xorshf96(void) {          //period 2^96-1
unsigned long t;
    x ^= x << 16;
    x ^= x >> 5;
    x ^= x << 1;

   t = x;
   x = y;
   y = z;
   z = t ^ x ^ y;

  return z;
}

inline void wait(unsigned long time_in_us){
#ifdef NB_WAIT_RANDOM
  time_in_us=NB_WAIT_MIN_US + xorshf96()%(time_in_us-NB_WAIT_MIN_US);
#endif
  unsigned long long before_time, after_time;
  before_time=getusec();
  do{
    after_time=getusec();
  } while (after_time-before_time<time_in_us);
}


double measureLoop(unsigned int nbMetaRepet)
{
   unsigned int i = 0;
   double mediumTime = 0;
   
   for ( i = 0 ; i < nbMetaRepet ; i++ )
   {
    	times[i] = loop();
   }
  
   /*printf("Calibration :\n");
   for ( i = 0 ; i < nbMetaRepet ; i++ )
   {
    	printf("%lu ", times[i]);
   }
   printf("\n");*/

   mediumTime = average(nbMetaRepet, times);
   return mediumTime;
}

#if FTALAT_CAL_WARMUP_US > 0
static void warmup_calibration(void)
{
   const unsigned long long start = ftalat_monotonic_us();
   do {
      (void)loop();
   } while (ftalat_monotonic_us() - start < FTALAT_CAL_WARMUP_US);
}
#endif

#if FTALAT_COMPARE_MEDIAN
static uint16_t comparison_blocks[NB_REPORT_TIMES][2][NB_VALIDATION_REPET];
static unsigned long *wide_blocks[NB_REPORT_TIMES][2];
static struct {
   unsigned long long_ticks, short_ticks;
   unsigned reason;
} comparison_trials[NB_REPORT_TIMES];
static unsigned comparison_count;

static void prefault_comparison(void *buffer, size_t length, size_t page_size)
{
   volatile unsigned char *bytes = buffer;
   for (size_t offset = 0; offset < length; offset += page_size)
      bytes[offset] = 0;
   bytes[length - 1] = 0;
}

static void save_validation(unsigned trial, unsigned phase)
{
   unsigned long bits = 0;
   uint16_t *block = comparison_blocks[trial][phase];
   for (unsigned i = 0; i < NB_VALIDATION_REPET; ++i) {
      bits |= times[i];
      block[i] = (uint16_t)times[i];
   }
   /* Preserve all samples if any tick count does not fit the compact block. */
   if (bits > UINT16_MAX) {
      const size_t bytes = NB_VALIDATION_REPET * sizeof(times[0]);
      unsigned long *wide = malloc(bytes);
      if (!wide)
         ftalat_abort("could not save wide validation block");
      memcpy(wide, times, bytes);
      wide_blocks[trial][phase] = wide;
   }
}

static int compare_ticks(const void *left, const void *right)
{
   const unsigned long a = *(const unsigned long *)left;
   const unsigned long b = *(const unsigned long *)right;
   return (a > b) - (a < b);
}

static void report_validation(void)
{
   for (unsigned trial = 0; trial < comparison_count; ++trial) {
      unsigned long middle[2][2];
      for (unsigned phase = 0; phase < 2; ++phase) {
         unsigned long block[NB_VALIDATION_REPET];
         unsigned long *wide = wide_blocks[trial][phase];
         if (wide) {
            memcpy(block, wide, sizeof(block));
            free(wide);
         } else {
            for (unsigned i = 0; i < NB_VALIDATION_REPET; ++i)
               block[i] = comparison_blocks[trial][phase][i];
         }
         qsort(block, NB_VALIDATION_REPET, sizeof(block[0]), compare_ticks);
         middle[phase][0] = block[NB_VALIDATION_REPET / 2 - 1];
         middle[phase][1] = block[NB_VALIDATION_REPET / 2];
      }
      printf("# VALIDATION_TRIAL,%u,%u,%lu,%lu,%lu,%lu,%lu,%lu\n",
             trial, comparison_trials[trial].reason,
             comparison_trials[trial].long_ticks, comparison_trials[trial].short_ticks,
             middle[0][0], middle[0][1], middle[1][0], middle[1][1]);
   }
}
#endif

#if FTALAT_CAL_SAMPLES
struct calibration_samples {
   unsigned khz;
   unsigned long ticks[NB_BENCH_META_REPET];
};
static struct calibration_samples target_calibration, start_calibration;

static void save_calibration(struct calibration_samples *samples, unsigned khz)
{
   memcpy(samples->ticks, times, sizeof(samples->ticks));
   samples->khz = khz;
}

/* Keep sample I/O out of both calibration and the timed trials. */
static void report_calibration(void)
{
   const struct calibration_samples *const samples[] = {
      &target_calibration, &start_calibration
   };
   const char *const phase[] = {"target", "start"};

   for (unsigned k = 0; k < 2; ++k) {
      if (!samples[k]->khz)
         continue;
      for (unsigned i = 0; i < NB_BENCH_META_REPET; ++i)
         printf("# CALIBRATION_SAMPLE,%s,%u,%u,%lu\n",
                phase[k], samples[k]->khz, i, samples[k]->ticks[i]);
   }
}
#endif

#if FTALAT_FIXED_CONTROL
static uint64_t fixed_cycles(void)
{
   uint64_t value;
   if (read(4, &value, sizeof(value)) != (ssize_t)sizeof(value))
      ftalat_abort("could not read fixed-control cycles");
   return value;
}

static uint64_t fixed_thread_ns(void)
{
   struct timespec time;
   if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &time) != 0)
      ftalat_abort("could not read fixed-control thread time");
   return (uint64_t)time.tv_sec * 1000000000 + time.tv_nsec;
}

static void acquire_fixed(unsigned long *samples, unsigned long long *tsc,
                          size_t count)
{
   for (size_t i = 0; i < count; ++i) {
      samples[i] = loop();
      if (FTALAT_FIXED_TIMESTAMPS)
         tsc[i] = __builtin_ia32_rdtsc();
   }
}

static void report_fixed_samples(const char *phase, const unsigned long *samples,
                                 const unsigned long long *tsc, size_t count)
{
   for (size_t i = 0; i < count; ++i) {
      printf("FIXED_SAMPLE,%s,%zu,%lu,", phase, i, samples[i]);
      if (FTALAT_FIXED_TIMESTAMPS)
         printf("%llu", tsc[i]);
      putchar('\n');
   }
}

static void run_fixed_control(unsigned int khz, unsigned int cpu)
{
   const size_t count = NB_REPORT_TIMES * NB_VALIDATION_REPET;
   unsigned long *validation = malloc(count * sizeof(*validation));
   unsigned long long *tsc = FTALAT_FIXED_TIMESTAMPS
      ? malloc((NB_BENCH_META_REPET + count) * sizeof(*tsc)) : NULL;
   if (!validation || (FTALAT_FIXED_TIMESTAMPS && !tsc))
      ftalat_abort("could not allocate fixed-control samples");
   unsigned long long *validation_tsc = tsc ? tsc + NB_BENCH_META_REPET : NULL;

   setFreq(cpu, khz);
   waitCurFreq(cpu, khz);
#if FTALAT_CAL_WARMUP_US > 0
   warmup_calibration();
#endif
   const uint64_t cpu_ns_before = fixed_thread_ns();
   const uint64_t cycles_before = fixed_cycles();
   acquire_fixed(times, tsc, NB_BENCH_META_REPET);
   acquire_fixed(validation, validation_tsc, count);
   const uint64_t cycles = fixed_cycles() - cycles_before;
   const uint64_t cpu_ns = fixed_thread_ns() - cpu_ns_before;
   if (!cycles || !cpu_ns)
      ftalat_abort("invalid fixed-control cycles or thread time");

   const double cal_mean = average(NB_BENCH_META_REPET, times);
   const double cal_sd = sd(NB_BENCH_META_REPET, cal_mean, times);
   unsigned long cal_low, cal_high;
   confidenceInterval(NB_BENCH_META_REPET, cal_mean, cal_sd, &cal_low, &cal_high);
   printf("FIXED_REFERENCE,%u,%.6f,%.6f,%lu,%lu,%llu,%llu,%.3f\n",
          khz, cal_mean, cal_sd, cal_low, cal_high, (unsigned long long)cycles,
          (unsigned long long)cpu_ns, cycles * 1000000.0 / cpu_ns);

   unsigned matches = 0;
   for (unsigned b = 0; b < NB_REPORT_TIMES; ++b) {
      unsigned long *block = validation + b * NB_VALIDATION_REPET;
      const double mean = average(NB_VALIDATION_REPET, block);
      const double stddev = sd(NB_VALIDATION_REPET, mean, block);
      unsigned long low, high;
      confidenceInterval(NB_VALIDATION_REPET, mean, stddev, &low, &high);
      const unsigned overlap = high >= cal_low && low <= cal_high;
      matches += overlap;
      printf("FIXED_BLOCK,%u,%.6f,%.6f,%lu,%lu,%u\n", b, mean, stddev, low, high, overlap);
   }
   report_fixed_samples("calibration", times, tsc, NB_BENCH_META_REPET);
   report_fixed_samples("validation", validation, validation_tsc, count);
   fprintf(stderr, "FIXED_CONTROL requested_khz=%u matching_blocks=%u total_blocks=%u diagnostic_only=1\n",
           khz, matches, (unsigned)NB_REPORT_TIMES);
   free(tsc);
   free(validation);
}
#endif

void runTest(unsigned int startFreq, unsigned int targetFreq, unsigned int coreID)
{
#if FTALAT_TRIAL_DIAGNOSTICS
   memset(trial_traces,0,sizeof(trial_traces));
   memset(trace_reasons,0,sizeof(trace_reasons));
   trace_attempted=trace_accepted=0;
#endif
   double startBenchTime=0;
   double targetBenchTime=0;
   unsigned long lowBoundTime=0;
   unsigned long highBoundTime=0;
   unsigned long time =0;
   
   unsigned long startLoopTime = 0;
   unsigned long lateStartLoopTime = 0;
   unsigned long endLoopTime = 0;

   /* Build the confidence interval of the sample mean */    
   double startBenchSD=0;
   double targetBenchSD=0;
   unsigned long startLowBoundTime=0;
   unsigned long startHighBoundTime=0;
   unsigned long targetLowBoundTime=0;
   unsigned long targetHighBoundTime=0;
   unsigned long targetQ1=0;
   unsigned long targetQ3=0;

   setFreq(coreID,targetFreq);
   waitCurFreq(coreID,targetFreq);
#if FTALAT_CAL_WARMUP_US > 0
   warmup_calibration();
#endif
   targetBenchTime = measureLoop(NB_BENCH_META_REPET);
#if FTALAT_CAL_SAMPLES
   save_calibration(&target_calibration, targetFreq);
#endif
   fprintf(stdout,"# Bench %d %.2f\n",targetFreq, targetBenchTime); 
   targetBenchSD = sd(NB_BENCH_META_REPET, targetBenchTime, times);

   // Build the inter-quartile range for the target frequency
   interQuartileRange(NB_BENCH_META_REPET, times, 
		&targetQ1, &targetQ3);
   
   setFreq(coreID,startFreq);
   waitCurFreq(coreID,startFreq);
#if FTALAT_CAL_WARMUP_US > 0
   warmup_calibration();
#endif
   startBenchTime = measureLoop(NB_BENCH_META_REPET);
#if FTALAT_CAL_SAMPLES
   save_calibration(&start_calibration, startFreq);
#endif
   fprintf(stdout,"# Bench %d %.2f\n",startFreq, startBenchTime);
   startBenchSD = sd(NB_BENCH_META_REPET, startBenchTime, times);
   

   // Build the confidence interval for the target frequency
   confidenceInterval(NB_BENCH_META_REPET, targetBenchTime, targetBenchSD,
		&targetLowBoundTime, &targetHighBoundTime);

   fprintf(stdout,"# targetLowbound : %lu ; targetHighbound : %lu\n",
			targetLowBoundTime,targetHighBoundTime);
   fprintf(stdout,"# targetQ1 : %lu ; targetQ3 : %lu\n",
			targetQ1, targetQ3);


   // Build the confidence interval for the start frequency
   confidenceInterval(NB_BENCH_META_REPET, startBenchTime, startBenchSD,
		&startLowBoundTime, &startHighBoundTime);
   fprintf(stdout,"# startLowbound : %lu ; startHighbound : %lu\n",
			startLowBoundTime,startHighBoundTime);

   /* Do not enter the transition loop with invalid or statistically inseparable calibration. */
   fprintf(stderr,"CALIBRATION start_khz=%u target_khz=%u start_mean_ticks=%.2f start_sd_ticks=%.2f target_mean_ticks=%.2f target_sd_ticks=%.2f\n",
           startFreq,targetFreq,startBenchTime,startBenchSD,targetBenchTime,targetBenchSD);
   if (!ftalat_calibration_separated(startLowBoundTime,startHighBoundTime,targetLowBoundTime,targetHighBoundTime)) {
      ftalat_failure_snapshot("invalid-calibration",coreID);
      ftalat_abort("calibration is too noisy or intervals overlap; no transition samples accepted");
   }
   fprintf(stdout,"# Calibration intervals are positive, ordered and disjoint\n");
#if FTALAT_TRIAL_DIAGNOSTICS
   trace_start_low=startLowBoundTime;trace_start_high=startHighBoundTime;
   trace_target_low=targetLowBoundTime;trace_target_high=targetHighBoundTime;
#endif

   //lowBoundTime  = targetLowBoundTime ;
   //highBoundTime = targetHighBoundTime;

   // Now we use the inter-quartile range
   lowBoundTime  = targetQ1;
   highBoundTime = targetQ3;

   sync();
   loop();
   warmup_cpuid();

   {
      unsigned int i = 0;
      unsigned int j = 0;
      (void)j; /* Only printed by the upstream single-trial build. */
      unsigned int it = 0;
      unsigned int niters = 0;
      char validated = 0;
      double validateBenchTime=0;
      double validateBenchSD=0;
      unsigned long validateLowBoundTime=0;
      unsigned long validateHighBoundTime=0;

      for (it=0;it<NB_REPORT_TIMES;it++){
#if FTALAT_TRIAL_DIAGNOSTICS
         struct trial_trace *trace=it<TRACE_CAP?&trial_traces[it]:NULL;
#endif
#if FTALAT_TRIAL_DIAGNOSTICS || FTALAT_COMPARE_MEDIAN
         unsigned reject_reasons=0;
#endif
//      do
//      {
         startLoopTime = 0;
         lateStartLoopTime = 0;
         endLoopTime = 0;
         niters = 0;
         
#ifdef _DUMP
         resetDump();
#endif

         sync_rdtsc1(startLoopTime);
         setFreq(coreID,targetFreq);
         sync_rdtsc1(lateStartLoopTime);
         do
         {
            time = loop();
#ifdef _DUMP
            writeDump(time);
#endif
         } while ( ( time < lowBoundTime || time > highBoundTime ) && ++niters < NB_TRY_REPET_LOOP );

         sync_rdtsc2(endLoopTime);

         // Validation
         /* Never accept a trial that exhausted the target-detection limit. */
         validated = niters < NB_TRY_REPET_LOOP;
         times[0] = time;
         measurements[it]= endLoopTime - startLoopTime;
         measurements_late[it]= endLoopTime - lateStartLoopTime;
         measurements_timestamps[it]= endLoopTime ;
#if FTALAT_TRIAL_DIAGNOSTICS || FTALAT_COMPARE_MEDIAN
         if(!validated)reject_reasons|=REJECT_TARGET_LIMIT;
#endif
#if FTALAT_TRIAL_DIAGNOSTICS
         if(trace) {
            trace->target_retries=niters;trace->target_first=time;
            trace->long_ticks=measurements[it];trace->short_ticks=measurements_late[it];
         }
#endif

         for ( i = 1 ; i < NB_VALIDATION_REPET ; i++ )
         {
            times[i] = loop();
#ifdef _DUMP
            writeDump(times[i]);
#endif            
         }
#if FTALAT_COMPARE_MEDIAN
         save_validation(it, 0);
#endif
         // Build a confidence interval for the new time value
         validateBenchTime = average(NB_VALIDATION_REPET, times); 
         validateBenchSD   = sd(NB_VALIDATION_REPET, validateBenchTime, times);
         confidenceInterval(NB_VALIDATION_REPET, validateBenchTime, validateBenchSD,
                            &validateLowBoundTime, &validateHighBoundTime);
#if FTALAT_TRIAL_DIAGNOSTICS
         if(trace) {
            trace->target_checked=1;trace->target_mean=validateBenchTime;trace->target_sd=validateBenchSD;
            trace->target_low=validateLowBoundTime;trace->target_high=validateHighBoundTime;
         }
#endif

         if ( validateHighBoundTime < targetLowBoundTime  || validateLowBoundTime > targetHighBoundTime )
         {
            validated = 0;
#if FTALAT_TRIAL_DIAGNOSTICS || FTALAT_COMPARE_MEDIAN
            reject_reasons|=REJECT_TARGET_CI;
#endif
         }
         unsigned long long return_started_us = ftalat_monotonic_us();
         setFreq(coreID,startFreq);
         unsigned int return_tries = 0;
         do
         {
            time = loop();
         } while ( ( time < (startLowBoundTime*.95) || time > (startHighBoundTime*1.05) ) && ++return_tries < NB_TRY_REPET_LOOP );
#if FTALAT_TRIAL_DIAGNOSTICS
         if(trace){trace->return_retries=return_tries;trace->start_first=time;}
#endif
         if(return_tries >= NB_TRY_REPET_LOOP) {
#if FTALAT_TRIAL_DIAGNOSTICS
            record_trial(it,reject_reasons|REJECT_RETURN_LIMIT);
#endif
            fprintf(stderr,"RETURN_FAILED trial=%u start_khz=%u last_loop_ticks=%lu expected_ticks=[%.2f,%.2f] return_iterations=%u return_elapsed_us=%llu\n",
                    it,startFreq,time,startLowBoundTime*.95,startHighBoundTime*1.05,return_tries,ftalat_monotonic_us()-return_started_us);
            /* Preserve completed attempts, but the failed return invalidates this trial. */
            measurements[it]=0;measurements_late[it]=0;
            if(it>0)measurements_timestamps[it]=measurements_timestamps[it-1];
            fprintf(stdout,"# INCOMPLETE return_failed_trial=%u attempted_rows=%u planned_rows=%u\n",it,it+1,(unsigned int)NB_REPORT_TIMES);
            report_measurements(it+1);
#if FTALAT_TRIAL_DIAGNOSTICS
            report_trial_diagnostics();
#endif
            ftalat_failure_snapshot("return-failed",coreID);
            ftalat_abort("initial frequency did not settle");
         }
         /* Initial-frequency validation must not retain a target-frequency sample. */
         times[0] = time;
//         waitCurFreq(coreID,startFreq);

         for ( i = 1 ; i < NB_VALIDATION_REPET ; i++ )
         {
            times[i] = loop();
#ifdef _DUMP
            writeDump(times[i]);
#endif            
         }
#if FTALAT_COMPARE_MEDIAN
         save_validation(it, 1);
#endif
         // Build a confidence interval for the new time value
         validateBenchTime = average(NB_VALIDATION_REPET, times); 
         validateBenchSD   = sd(NB_VALIDATION_REPET, validateBenchTime, times);
         confidenceInterval(NB_VALIDATION_REPET, validateBenchTime, validateBenchSD,
                            &validateLowBoundTime, &validateHighBoundTime);

#if FTALAT_TRIAL_DIAGNOSTICS
         if(trace) {
            trace->start_checked=1;trace->start_mean=validateBenchTime;trace->start_sd=validateBenchSD;
            trace->start_low=validateLowBoundTime;trace->start_high=validateHighBoundTime;
         }
#endif

         if ( validateHighBoundTime < startLowBoundTime  || validateLowBoundTime > startHighBoundTime )
         {
            validated = 0;
#if FTALAT_TRIAL_DIAGNOSTICS || FTALAT_COMPARE_MEDIAN
            reject_reasons|=REJECT_START_CI;
#endif
         }



         wait(NB_WAIT_US);

//      }while(!validated );

#if FTALAT_COMPARE_MEDIAN
      comparison_trials[it].long_ticks = measurements[it];
      comparison_trials[it].short_ticks = measurements_late[it];
      comparison_trials[it].reason = reject_reasons;
      comparison_count = it + 1;
#endif
      if ( validated == 0 ){
         measurements[it] =0;
         measurements_late[it]=0;
	if (it>0)
	         measurements_timestamps[it]=measurements_timestamps[it-1];
      }
#if FTALAT_TRIAL_DIAGNOSTICS
      record_trial(it,reject_reasons);
#endif
//fprintf(stderr,".");
#if NB_REPORT_TIMES == 1
      fprintf(stdout,"Number of iterations to solution : %d ;  Number of attempts : %d\n", niters, j+1);
      if ( j >= NB_TRY_REPET || validated == 0 )
         fprintf(stdout,"Warning: The computed change time may not be accurate\n"); 

      fprintf(stdout,"LastTime : %lu ; validateLowbound : %lu ; validateHighbound : %lu\n",
              time, validateLowBoundTime,validateHighBoundTime);
#endif
   }}
   
#if NB_REPORT_TIMES == 1
   fprintf(stdout,"Change time (with write) : %lu\n" ,endLoopTime-startLoopTime);
   fprintf(stdout,"Change time : %lu\n" ,endLoopTime-lateStartLoopTime);
   fprintf(stdout,"Write cost : : %lu\n" ,lateStartLoopTime-startLoopTime);
#else
   report_measurements(NB_REPORT_TIMES);
#endif
#if FTALAT_TRIAL_DIAGNOSTICS
   report_trial_diagnostics();
#endif
}

void *thfn(void *arg)
{
   struct sched_param sp;

   (void) arg;

   // cancel me at anytime
   pthread_setcanceltype(PTHREAD_CANCEL_ASYNCHRONOUS, NULL);

   // go batch, min prio
   sched_getparam(0, &sp);
   sp.sched_priority = sched_get_priority_min(SCHED_BATCH);
   if (sched_setscheduler(0, SCHED_BATCH, &sp))
   {
      perror("setscheduler background");
   }

   while(1);

   return NULL;
}


void cleanup()
{
   // Put back a "green" governor
   /* The privileged guardian restores the original settings. */
   
   closeFreqSetterFiles();
   
   /* No process-wide CoreRelations allocation in the FD adapter. */
   freeFreqInfo();
   
#ifdef _DUMP
   closeDump();
#endif
}


int main(int argc, char** argv)
{
   pthread_t bgth;
   int background_started = 0;

   if ( argc != 3 && argc != 5 )
   {
      usage();
      return -1;
   }

   unsigned int coreID = 0;
   unsigned int startFreq = 0;
   unsigned int targetFreq = 0;
   
   unsigned int argcCounter = 1;
   
   // Option for core specification
   if ( strcmp(argv[1],"-c")==0 )
   {
      if ( sscanf(argv[2],"%u",&coreID) != 1 )
      {
         fprintf(stderr,"Fail to get the core ID argument\n");
         return -2;
      }
      argcCounter +=2;
      
      if ( argc != 5 )
      {
         fprintf(stderr,"Missing frequencies arguments\n");
         usage();
         return -1;
      }
   }

   if ( sscanf(argv[argcCounter],"%u",&startFreq) != 1 )
   {
      fprintf(stderr,"Fail to get the start frequency argument\n");
      return -3;
   }

   if ( sscanf(argv[argcCounter+1],"%u",&targetFreq) != 1 )
   {
      fprintf(stderr,"Fail to get the target freq argument\n");
      return -4;
   }
   
   ftalat_port_init(coreID);
   // Additional checks
   if ( coreID >= getCoreNumber() )
   {
      fprintf(stdout,"The core ID that user gave is invalid\n");
      fprintf(stdout,"Core ID is set to 0\n");
      coreID = 0;
   }
   
   initFreqInfo();
   
   if ( isFreqAvailable(coreID,startFreq) == 0 )
   {
      fprintf(stdout,"The starting frequency that you have entered (%d) is not available for the core %d\n",startFreq,coreID);
      fprintf(stdout,"Aborting");
      cleanup();
      return -6;
   }
   
   if ( isFreqAvailable(coreID,targetFreq) == 0 )
   {
      fprintf(stdout,"The target frequency that you have entered (%d) is not available for the core %d\n",targetFreq,coreID);
      fprintf(stdout,"Aborting");
      cleanup();
      return -7;
   }
   
   /* Target policy/SMT relations are validated by the guardian. */
   
   
#ifdef _DUMP
   openDump("./results.dump",NB_TRY_REPET_LOOP*NB_VALIDATION_REPET);
#endif

   // stay on cpu 2
   pinCPU(coreID);

   /* The upstream BATCH helper is safe from CPU contention only while the worker is FIFO.
      With SCHED_OTHER both threads time-share this CPU and contaminate calibration. */
   if (sched_getscheduler(0) == SCHED_FIFO) {
      int error = pthread_create(&bgth, NULL, thfn, NULL);
      if (error) {fprintf(stderr,"pthread_create: %s\n",strerror(error));cleanup();return EXIT_FAILURE;}
      background_started = 1;
   }
   fprintf(stderr,"BACKGROUND_KEEP_AWAKE enabled=%d scheduler=%d\n",background_started,sched_getscheduler(0));
      
   /* Scheduling and governor setup are handled by the guardian. */
   // Set the minimal frequency
   if ( openFreqSetterFiles() != 0 )
   {
      cleanup();
      return -3;
   }

   /* The guardian has already set the selected policies to their minimum. */
#if FTALAT_COMPARE_MEDIAN
   long comparison_page_size = sysconf(_SC_PAGESIZE);
   if (comparison_page_size <= 0)
      ftalat_abort("could not determine page size for validation buffers");
   prefault_comparison(comparison_blocks, sizeof(comparison_blocks), (size_t)comparison_page_size);
   prefault_comparison(wide_blocks, sizeof(wide_blocks), (size_t)comparison_page_size);
   prefault_comparison(comparison_trials, sizeof(comparison_trials), (size_t)comparison_page_size);
   if (atexit(report_validation) != 0)
      ftalat_abort("could not register validation sample output");
#endif
#if FTALAT_CAL_SAMPLES
   if (atexit(report_calibration) != 0)
      ftalat_abort("could not register calibration sample output");
#endif
#if FTALAT_FIXED_CONTROL
   run_fixed_control(targetFreq, coreID);
#else
   runTest(startFreq, targetFreq, coreID);
#endif

   if (background_started) {
      pthread_cancel(bgth);
      pthread_join(bgth,NULL);
   }

   cleanup();
   return 0;
}
