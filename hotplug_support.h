/* SPDX-License-Identifier: GPL-3.0-or-later
 * Included only by the dedicated hotplug build, after policy preflight helpers.
 */
static bool hotplug_enabled;

static int cpu_online_read(unsigned cpu,unsigned long *value) {
    if(cpu==0){*value=1;return 0;}
    char path[PATH_MAX],text[32];snprintf(path,sizeof(path),"%s/cpu%u/online",sys_root,cpu);
    return read_text(path,text,sizeof(text)) || !numeric(text,value) || *value>1 ? -1:0;
}
static int cpu_online_write(unsigned cpu,unsigned long value) {
    if(cpu==0 || cpu==2 || cpu>=16 || value>1){errno=EINVAL;return -1;}
    char path[PATH_MAX];snprintf(path,sizeof(path),"%s/cpu%u/online",sys_root,cpu);
#ifdef VB_HELPER_TESTING
    char fail[PATH_MAX];snprintf(fail,sizeof(fail),"%s/fail-%s-%u",sys_root,value?"online":"offline",cpu);
    if(!access(fail,F_OK)){errno=EIO;return -1;}
#endif
    int fd=open(path,O_WRONLY|O_CLOEXEC|O_NOFOLLOW);if(fd<0)return -1;
    struct stat st;
    if(fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid || (st.st_mode&0022)){close(fd);errno=EPERM;return -1;}
#ifdef VB_HELPER_TESTING
    if(ftruncate(fd,0)){close(fd);return -1;}
#endif
    char c=(char)('0'+value);int bad=write(fd,&c,1)!=1;close(fd);
    unsigned long observed;
    if(bad || cpu_online_read(cpu,&observed) || observed!=value){errno=EIO;return -1;}
#ifdef VB_HELPER_TESTING
    /* Fake kernel updates: never compiled into the installed helper. */
    char active[128]="";bool all=true;
    for(unsigned i=0;i<16;i++) {
        unsigned long v;if(cpu_online_read(i,&v))return -1;
        if(!v)all=false;
        if(v){char number_text[16];snprintf(number_text,sizeof(number_text),"%s%u",*active?",":"",i);strcat(active,number_text);}
    }
    if(all)strcpy(active,"0-15");
    snprintf(path,sizeof(path),"%s/online",sys_root);
    FILE *f=fopen(path,"w");if(!f)return -1;fprintf(f,"%s\n",active);if(fclose(f))return -1;
    char number_text[16];snprintf(number_text,sizeof(number_text),"%u",cpu);
    if(write_attr(cpu,"affected_cpus",value?number_text:""))return -1;
    if(value && (write_attr(cpu,"scaling_governor","performance") ||
                 write_number(cpu,"scaling_min_freq",1000000) || write_number(cpu,"scaling_max_freq",4200000)))return -1;
#endif
    fprintf(stderr,"HOTPLUG cpu=%u online=%lu\n",cpu,value);return 0;
}
static int hotplug_preflight(const struct policy *saved,size_t count) {
#ifndef VB_HELPER_TESTING
    char brand[49]={0};unsigned words[4];
    for(unsigned leaf=0;leaf<3;leaf++) {
        if(!__get_cpuid(0x80000002U+leaf,&words[0],&words[1],&words[2],&words[3]))return -1;
        memcpy(brand+leaf*16,words,16);
    }
    if(!strstr(brand,"AMD EPYC 9175F")){errno=ENOTSUP;return -1;}
#endif
    char online[65536];
    if(count!=16 || boost_online(online,sizeof(online)) || !list_relation(online,"0-15",true) || !list_relation("0-15",online,true))return -1;
    cpu_set_t mask;CPU_ZERO(&mask);
    if(sched_getaffinity(0,sizeof(mask),&mask) || !CPU_ISSET(0,&mask) || !CPU_ISSET(2,&mask))return -1;
    bool seen[16]={0};
    for(size_t i=0;i<count;i++) {
        unsigned id=saved[i].id;char expected[16],actual[128],path[PATH_MAX];unsigned long value;
        if(id>=16 || seen[id])return -1;
        seen[id]=true;snprintf(expected,sizeof(expected),"%u",id);
        if(read_attr(id,"related_cpus",actual,sizeof(actual)) || strcmp(actual,expected) ||
           read_attr(id,"affected_cpus",actual,sizeof(actual)) || strcmp(actual,expected) ||
           read_attr(id,"scaling_driver",actual,sizeof(actual)) || strcmp(actual,"acpi-cpufreq"))return -1;
        snprintf(path,sizeof(path),"%s/cpu%u/topology/thread_siblings_list",sys_root,id);
        if(read_text(path,actual,sizeof(actual)) || strcmp(actual,expected) || cpu_online_read(id,&value) || value!=1)return -1;
        if(id!=0 && id!=2) {
            snprintf(path,sizeof(path),"%s/cpu%u/online",sys_root,id);
            int fd=open(path,O_WRONLY|O_CLOEXEC|O_NOFOLLOW);if(fd<0)return -1;
            struct stat st;int bad=fstat(fd,&st) || st.st_uid || (st.st_mode&0022) || !S_ISREG(st.st_mode);close(fd);if(bad)return -1;
        }
    }
    if(hotplug_enabled)fprintf(stderr,"HOTPLUG_PLAN original=0-15 keep=0,2 offline=1,3-15\n");
    return 0;
}
static int hotplug_disable(void) {
    if(!hotplug_enabled)return 0;
    for(unsigned cpu=1;cpu<16;cpu++)if(cpu!=2) {
        if(stop_signal || cpu_online_write(cpu,0))return -1;
    }
    char online[65536];
    if(boost_online(online,sizeof(online)) || strcmp(online,"0,2")){errno=EBUSY;return -1;}
    fprintf(stderr,"HOTPLUG_DURING online=0,2\n");return 0;
}
static int hotplug_restore(void) {
    if(!hotplug_enabled)return 0;
    int errors=0;char online[65536];unsigned long target;
    if(boost_online(online,sizeof(online)) || !list_relation(online,"0-15",true) ||
       !contains_cpu(online,0) || cpu_online_read(2,&target) || target!=1) {
        fputs("HOTPLUG_RESTORATION errors=1 unexpected topology; state retained\n",stderr);return 1;
    }
    for(unsigned cpu=1;cpu<16;cpu++)if(cpu!=2) {
        unsigned long value;
        if(cpu_online_read(cpu,&value) || (!value && cpu_online_write(cpu,1)))errors++;
    }
    if(boost_online(online,sizeof(online)) || !list_relation(online,"0-15",true) || !list_relation("0-15",online,true))errors++;
    fprintf(stderr,"HOTPLUG_RESTORATION errors=%d\n",errors);return errors;
}
static int hotplug_restore_limits(const struct policy *p,unsigned long minimum,unsigned long maximum) {
    if(p->id==0 || p->id==2)return 0; /* These policies never went offline. */
    if(minimum==p->minimum && maximum==p->maximum)return 0;
    /* CPUFreq reinitialization may reset limits. Restore the saved limits only. */
    if(p->maximum<minimum) {
        if(write_number(p->id,"scaling_min_freq",p->minimum) || write_number(p->id,"scaling_max_freq",p->maximum))return -1;
    } else if(write_number(p->id,"scaling_max_freq",p->maximum) || write_number(p->id,"scaling_min_freq",p->minimum))return -1;
    unsigned long lo,hi;
    if(read_number(p->id,"scaling_min_freq",&lo) || read_number(p->id,"scaling_max_freq",&hi) || lo!=p->minimum || hi!=p->maximum)return -1;
    return 0;
}
