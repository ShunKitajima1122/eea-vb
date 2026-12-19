/* SPDX-License-Identifier: GPL-3.0-or-later
 * Parse the unprivileged runner's generic AMD plan for either measurement.
 * The guardian independently checks the actual tables and policy limits. */
#ifndef FTALAT_AMD_ACPI_H
#define FTALAT_AMD_ACPI_H
/* Named profiles require all cores online, with one or two threads each. */
static inline const char *epyc_online(int cores24,const char *mode) {
    if(!mode)return cores24?"0-23":"0-15";
    if(strcmp(mode,"smt"))return NULL;
    return cores24?"0-47":"0-31";
}

static inline int amd_plan(const char *text,const char *online,unsigned levels[3]) {
    unsigned last;
    char tail;
    if(!online || sscanf(online,"0-%4u%c",&last,&tail)!=1 || last<2 || last>=4096)
        return 0;
    size_t n=0;
    while(*text) {
        size_t len=strspn(text,"0123456789");
        if(n==3 || len<6 || len>7 || *text=='0')return 0;
        unsigned v=(unsigned)strtoul(text,NULL,10);
        if(v<800000 || v%1000 || (n && v<levels[n-1]+200000))return 0;
        levels[n++]=v;
        text+=len;
        if(!*text)break;
        if(*text++!=',' || !*text)return 0;
    }
    return n>=2;
}
#endif
