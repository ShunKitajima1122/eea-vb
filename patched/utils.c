/* Modified 2026-10-17: read-only sysfs access and dynamic CPU affinity masks. */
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

#include "utils.h"

#include <stdlib.h>
#include <stdio.h>

#include <sys/types.h>
#include <unistd.h>
#include <sched.h>
#include <string.h>
#include <errno.h>

FILE* openCPUFreqFile(unsigned int coreID, const char* fileName, const char* mode)
{
   char filePathBuffer[BUFFER_PATH_SIZE]= {'\0'};
   snprintf(filePathBuffer,BUFFER_PATH_SIZE,CPU_PATH_FORMAT,coreID,fileName);
   
   if (strcmp(mode,"r")) { errno=EACCES; return NULL; }
   FILE* pFile = fopen(filePathBuffer,mode);
   if ( pFile == NULL )
   {
      int saved_errno = errno;
      if (!(saved_errno == ENOENT && !strcmp(fileName,"scaling_available_frequencies")))
         fprintf(stderr,"Fail to open %s\n",filePathBuffer);
      errno = saved_errno;
   }
   
   return pFile;
}

void pinCPU(int cpu)
{
   size_t size=CPU_ALLOC_SIZE((size_t)cpu+1);
   cpu_set_t *cpuset=CPU_ALLOC((size_t)cpu+1);
   if(!cpuset){perror("CPU_ALLOC");exit(EXIT_FAILURE);}
   CPU_ZERO_S(size,cpuset);
   CPU_SET_S(cpu,size,cpuset);
   if(sched_setaffinity(0,size,cpuset)){perror("sched_setaffinity");CPU_FREE(cpuset);exit(EXIT_FAILURE);}
   CPU_FREE(cpuset);
}
