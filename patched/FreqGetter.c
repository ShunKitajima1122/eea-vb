/* Modified 2026-10-17: delegated cycles FD, selected CPU only, sparse CPU IDs, bounded calibration. */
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

#include "FreqGetter.h"

#include <stdio.h>
#include <stdlib.h>
#include <assert.h>

#include <unistd.h>

#include <linux/perf_event.h>
#include <sys/time.h>   
#include <sys/syscall.h>
#include <string.h>
#include <errno.h>


#include "utils.h"
#include "portability.h"

/**
 * \struct FreqsList
 * Keeps track of all the frequencies available for one core
 */
typedef struct FreqsList
{
   unsigned int nbFreqs;   /*!< number of frequencies available for this core */
   unsigned int* pFreqs;   /*!< the available frequencies */
}FreqsList;

FreqsList* pAvailableFreqsTable = NULL;

unsigned int getCoreNumber()
{
   static unsigned int nbCore = 0;
   
   if ( nbCore == 0 )
   {
      // Ask the system for numbers of cores
      nbCore = (unsigned int)sysconf(_SC_NPROCESSORS_CONF);
       if (nbCore <= ftalat_core_id) nbCore = ftalat_core_id + 1;
      if ( nbCore < 1 )
      {
         fprintf(stderr,"Fail to get the number of CPU\n");
         nbCore = 1;
      }
   }
   
   return nbCore;
}

void initFreqInfo()
{
   unsigned int nbCore = getCoreNumber();
   unsigned int i = 0;
   
   pAvailableFreqsTable = (FreqsList*) calloc(nbCore,sizeof(FreqsList));
   if ( pAvailableFreqsTable == NULL )
   {
      fprintf(stderr,"Fail to allocate memory for frequency table\n");
      return;
   }
   
   // Get all the frequencies available for all cores
   for ( i = ftalat_core_id ; i == ftalat_core_id && i < nbCore ; i++ )
   {
      FILE* pFreqsFile = openCPUFreqFile(i,"scaling_available_frequencies","r");
      if ( pFreqsFile != NULL )
      {
         size_t tabSize = 25;
         pAvailableFreqsTable[i].pFreqs = (unsigned int*) malloc(sizeof(unsigned int) * tabSize); // let's say 25 is enough for an init size
         if ( pAvailableFreqsTable[i].pFreqs != NULL )
         {
            unsigned int freq = 0;
            size_t counter = 0;
            while(fscanf(pFreqsFile,"%u",&freq) == 1 )
            {
               pAvailableFreqsTable[i].pFreqs[counter] = freq;
               counter++;
               if ( counter >= tabSize ) // Not enough space remaining
               {
                  // Double size
                  tabSize *= 2;
                  unsigned int* newFreqsTab = realloc(pAvailableFreqsTable[i].pFreqs,tabSize*sizeof(unsigned int));
                  if ( newFreqsTab != NULL )
                  {
                     pAvailableFreqsTable[i].pFreqs = newFreqsTab;
                  }
                  else
                  {
                     fprintf(stderr,"Fail to allocate more memory for frequency table\n");
                     break;
                  }
               }
            }
            
            pAvailableFreqsTable[i].nbFreqs = counter;
         }
         else
         {
            fprintf(stderr,"Fail to allocated memory for line of frequency table\n");
         }
         
         fclose(pFreqsFile);
      }
      else
      {
         /* Continuous-range drivers need not export a discrete frequency table. */
         if (errno != ENOENT) ftalat_abort("cannot read frequency table");
         pAvailableFreqsTable[i].nbFreqs = 0;
         pAvailableFreqsTable[i].pFreqs = NULL;
      }
   }
}

void freeFreqInfo()
{
   unsigned int nbCore = getCoreNumber();
   unsigned int i = 0;
   
   for ( i = 0 ; i < nbCore ; i++ )
   {
      free(pAvailableFreqsTable[i].pFreqs);
   }
   
   free(pAvailableFreqsTable);
}


unsigned int getCurFreq(unsigned int coreID)
{
   assert(coreID < getCoreNumber());
   
   unsigned int freq = 0;
   
   FILE* pFreqFile = openCPUFreqFile(coreID,"cpuinfo_cur_freq","r");
   if ( pFreqFile != NULL )
   {
      if(fscanf(pFreqFile,"%u",&freq)!=1)freq=0;
      
      fclose(pFreqFile);
   }
   
   return freq;
}

unsigned long long get_cycles(int fd){
  unsigned long long result;
  size_t res=read(fd, &result, sizeof(unsigned long long));
  if (res!=sizeof(unsigned long long))
    ftalat_abort("cannot read inherited hardware cycles counter");
  return result;

}
unsigned long long getusec(){
  /* Only the waiting clock changes; the TSC measurement macros stay unchanged. */
  return ftalat_monotonic_us();
}

void waitCurFreq(unsigned int coreID, unsigned int targetFreq)
{
   assert(coreID < getCoreNumber());
   int nr = 0;
   const int fd=4;
   unsigned long long before_cycles,after_cycles,before_time,after_time;
   double measuredFreq;


      // set up performance counter
   unsigned long long deadline = ftalat_monotonic_us() + 5000000ULL;
   // until target frequency is set
   while (1){
      if (ftalat_monotonic_us() > deadline) {
         fprintf(stderr,"CALIBRATION_TIMEOUT cpu=%u target_khz=%u\n",coreID,targetFreq);
         ftalat_failure_snapshot("frequency-calibration-timeout",coreID);
         ftalat_abort("frequency calibration timed out");
      }
     before_time=getusec();
     before_cycles=get_cycles(fd);
     // measure 50 us
     do{
       after_time=getusec();
     } while ( (after_time-before_time) < 50);
       
     after_cycles=get_cycles(fd);

     /* A descheduled 50-us window can be longer than 50 us. cycles/us * 1000 = kHz. */
     measuredFreq = ftalat_cycles_khz(after_cycles-before_cycles, after_time-before_time);


     // allow 5 % difference  
     if ( ((double)measuredFreq/(double)targetFreq)  > 0.95
           &&
           ((double)measuredFreq/(double)targetFreq) < 1.05
         )
       break;
     else
       if ( ( ++nr % 1000 ) == 900 )
          fprintf(stderr,"Target: %u, measured: %.0f kHz\n" , targetFreq , measuredFreq );

   }
}

unsigned int getMinAvailableFreq(unsigned int coreID)
{
   assert(coreID < getCoreNumber());
   
   if ( pAvailableFreqsTable[coreID].pFreqs )
   {
      return pAvailableFreqsTable[coreID].pFreqs[pAvailableFreqsTable[coreID].nbFreqs-1];
   }
   
   return 0;
}

unsigned int getMaxAvailableFreq(unsigned int coreID)
{
   assert(coreID < getCoreNumber());
   
   if ( pAvailableFreqsTable[coreID].pFreqs )
   {
      return pAvailableFreqsTable[coreID].pFreqs[0];
   }
   
   return 0;
}

int isFreqAvailable(unsigned int coreID, unsigned int freq)
{
   assert(coreID < getCoreNumber());
   
   unsigned int i = 0;
   if (!pAvailableFreqsTable) return 0;
   if (pAvailableFreqsTable[coreID].nbFreqs == 0)
   {
      unsigned int minimum = 0, maximum = 0;
      FILE *lo = openCPUFreqFile(coreID,"scaling_min_freq","r");
      FILE *hi = openCPUFreqFile(coreID,"scaling_max_freq","r");
      int valid = lo && hi && fscanf(lo,"%u",&minimum)==1 && fscanf(hi,"%u",&maximum)==1;
      if (lo) fclose(lo);
      if (hi) fclose(hi);
      /* An admissible request still needs observed-frequency calibration. */
      return valid && minimum > 0 && minimum <= maximum && freq >= minimum && freq <= maximum;
   }
   if ( pAvailableFreqsTable[coreID].pFreqs )
   {
      for ( i = 0 ; i < pAvailableFreqsTable[coreID].nbFreqs ; i++ )
      {
         if ( pAvailableFreqsTable[coreID].pFreqs[i] == freq )
         {
            return 1;
         }
      }
   }
   
   return 0;
}

void displayAvailableFreqs(unsigned int coreID)
{
   assert(coreID < getCoreNumber());
   
   unsigned int i = 0;
   if ( pAvailableFreqsTable[coreID].pFreqs )
   {
      fprintf(stdout,"Frequencies for core %u : ",coreID);
      for ( i = 0 ; i < pAvailableFreqsTable[coreID].nbFreqs ; i++ )
      {
         fprintf(stdout,"%u ",pAvailableFreqsTable[coreID].pFreqs[i]);
      }
      fprintf(stdout,"\n");
   }
}
