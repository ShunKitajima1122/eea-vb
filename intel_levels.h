/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef FTALAT_INTEL_LEVELS_H
#define FTALAT_INTEL_LEVELS_H
static inline int intel_levels(const char *text,unsigned levels[3]) {
    for(unsigned i=0;i<3;i++) {
        size_t len=strspn(text,"0123456789");
        if(!len || len>7 || *text=='0')return 0;
        levels[i]=(unsigned)strtoul(text,NULL,10);
        if(levels[i]<=100000 || (i && levels[i]<=levels[i-1]+100000))return 0;
        text+=len;
        if(i<2 && *text++!=',')return 0;
    }
    return !*text;
}
#endif
