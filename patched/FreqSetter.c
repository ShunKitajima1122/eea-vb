/* Modified 2026-10-17: retain stream request semantics; delegate FD and governor management. */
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
#include "FreqSetter.h"
#include "portability.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
static FILE *control;
char openFreqSetterFiles(void) {
    int flags=fcntl(3,F_GETFL);
    if(flags<0 || (flags&O_ACCMODE)!=O_WRONLY)return -1;
    control=fdopen(3,"w");
    return control?0:-1;
}
void setFreq(unsigned int coreID,unsigned int frequency) {
    if(coreID!=ftalat_core_id || !control)ftalat_abort("invalid target CPU/control stream");
    /* Preserve upstream fprintf+fflush in the measured request path. */
    if(fprintf(control,"%u",frequency)<0 || fflush(control))ftalat_abort("frequency request failed");
}
void closeFreqSetterFiles(void) {if(control){fclose(control);control=NULL;}}
char setCPUGovernor(const char *policy) {(void)policy;errno=EPERM;return -1;}
void setAllFreq(unsigned int frequency) {(void)frequency;ftalat_abort("all-CPU writes belong to the privileged guardian");}
void setMinFreqForAll(void) {ftalat_abort("minimum setup belongs to the privileged guardian");}
