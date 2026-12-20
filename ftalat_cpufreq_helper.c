/* SPDX-License-Identifier: GPL-3.0-or-later; ftalat adapter, 2026-10-17. */
#define _GNU_SOURCE
#include <ctype.h>
#include <cpuid.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <grp.h>
#include <limits.h>
#include <linux/capability.h>
#include <linux/magic.h>
#include <linux/perf_event.h>
#include <sched.h>
#include <pwd.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

/* No shell, compiler, user-selected root paths, or user-selected root commands. */
#ifdef FTALAT_HOTPLUG
#define VERSION "ftalat-hotplug-1"
#else
#define VERSION "ftalat-privsep-3-background"
#endif
#define MAX_POLICIES 65536
static const char *sys_root = "/sys/devices/system/cpu";
static const char *state_root = "/run";
static volatile sig_atomic_t stop_signal, force_kill;
static unsigned rt_priority;
static unsigned long background_khz;
static struct {
    bool enabled, touched;
    unsigned long original, min_pct, applied_min_pct;
    bool have_applied_min;
    char online[65536];
} turbo;
#define NO_PERF_PCT 101UL
struct boost_policy { unsigned id; unsigned long value; };
static struct {
    bool enabled, touched;
    unsigned long original;
    size_t count;
    char online[65536];
    struct boost_policy *policies;
} boost;
struct policy {
    unsigned id;
    char governor[32];
    unsigned long minimum, maximum, request, baseline;
    bool touched;
};
static void interrupted(int sig) { if (sig == SIGALRM) force_kill = 1; else stop_signal = sig; }
static bool numeric(const char *s, unsigned long *out) {
    if (!s || !*s) return false;
    for (const char *p=s; *p; ++p) if (!isdigit((unsigned char)*p)) return false;
    char *end; errno=0; *out=strtoul(s,&end,10);
    return !errno && !*end;
}
static unsigned long number(const char *s, unsigned long limit) {
    unsigned long n;
    if (!numeric(s,&n) || n>limit) { fprintf(stderr,"Invalid integer: %s\n",s?s:"(null)"); exit(1); }
    return n;
}
static bool safe_word(const char *s) {
    if (!*s) return false;
    for (;*s;s++) if (!isalnum((unsigned char)*s) && *s!='_' && *s!='-') return false;
    return true;
}
static bool contains_cpu(const char *s, unsigned cpu) {
    while (*s) {
        while (*s && (isspace((unsigned char)*s) || *s==',')) s++;
        if (!*s) break;
        char *end; errno=0; unsigned long first=strtoul(s,&end,10), last=first;
        if (errno || end==s || first>1048575) return false;
        s=end;
        if (*s=='-') { s++; last=strtoul(s,&end,10); if(errno || end==s || last<first || last>1048575)return false; s=end; }
        if (*s && !isspace((unsigned char)*s) && *s!=',') return false;
        if (cpu>=first && cpu<=last) return true;
    }
    return false;
}
static int read_text(const char *path, char *out, size_t size) {
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if(fd<0)return -1;
    ssize_t n=read(fd,out,size-1); int saved=errno; close(fd); errno=saved;
    if(n<0 || (size_t)n>=size-1) {if(n>=0)errno=EOVERFLOW; return -1;}
    out[n]=0;
    while(n>0 && isspace((unsigned char)out[n-1]))out[--n]=0;
    return 0;
}
static void attribute(char *path,size_t size,unsigned id,const char *name) {
    if(snprintf(path,size,"%s/cpufreq/policy%u/%s",sys_root,id,name)>=(int)size) {fputs("Path too long\n",stderr);exit(1);}
}
static int read_attr(unsigned id,const char *name,char *text,size_t size) {
    char path[PATH_MAX];attribute(path,sizeof(path),id,name);return read_text(path,text,size);
}
static int read_number(unsigned id,const char *name,unsigned long *n) {
    char text[64];if(read_attr(id,name,text,sizeof(text)) || !numeric(text,n)){errno=EINVAL;return -1;}return 0;
}
static int open_attribute(unsigned id,const char *name) {
    char path[PATH_MAX];attribute(path,sizeof(path),id,name);
    int fd=open(path,O_WRONLY|O_CLOEXEC|O_NOFOLLOW);
    if(fd<0)return -1;
    struct stat st;
    if(fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid!=0 || (st.st_mode&0022)) {
        close(fd);errno=EPERM;return -1;
    }
    return fd;
}
static int write_attr(unsigned id,const char *name,const char *value) {
    int fd=open_attribute(id,name);if(fd<0)return -1;
#ifdef VB_HELPER_TESTING
    if(ftruncate(fd,0)){close(fd);return -1;}
#endif
    size_t n=strlen(value);ssize_t done=write(fd,value,n);int saved=errno;close(fd);errno=saved;
    if(done!=(ssize_t)n){if(done>=0)errno=EIO;return -1;}
    char check[4096];if(read_attr(id,name,check,sizeof(check)) || strcmp(value,check)){errno=EIO;return -1;}return 0;
}
static int write_number(unsigned id,const char *name,unsigned long n) {
    char text[64];snprintf(text,sizeof(text),"%lu",n);return write_attr(id,name,text);
}

/* Boost scope is global even when the governor/request scope is only one core. */
static int global_control(const char *attr,unsigned long *value,bool write_value,unsigned long max) {
    char path[PATH_MAX],text[32];
    snprintf(path,sizeof(path),"%s/%s",sys_root,attr);
    if(write_value) {
        if(*value>max){errno=EINVAL;return -1;}
        int fd=open(path,O_WRONLY|O_CLOEXEC|O_NOFOLLOW);if(fd<0)return -1;
        struct stat st;
        if(fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid || (st.st_mode&0022)){close(fd);errno=EPERM;return -1;}
#ifdef VB_HELPER_TESTING
        if(ftruncate(fd,0)){close(fd);return -1;}
#endif
        int len=snprintf(text,sizeof(text),"%lu",*value);
        ssize_t done=write(fd,text,(size_t)len);close(fd);
        if(done!=len){errno=EIO;return -1;}
#ifdef VB_HELPER_TESTING
        /* Emulate the kernel's global -> every active policy update. */
        if(!strcmp(attr,"cpufreq/boost"))
            for(size_t i=0;i<boost.count;i++)if(write_number(boost.policies[i].id,"boost",*value))return -1;
#endif
    }
    unsigned long observed;
    if(read_text(path,text,sizeof(text)))return -1;
    if(!numeric(text,&observed) || observed>max){errno=EINVAL;return -1;}
    if(write_value && observed!=*value){errno=EIO;return -1;}
    *value=observed;return 0;
}
static int global_boost(unsigned long *value,bool write_value) {
    if(write_value)fprintf(stderr,"BOOST_GLOBAL_WRITE value=%lu\n",*value);
    return global_control("cpufreq/boost",value,write_value,1);
}
static int boost_online(char *out,size_t size) {
    char path[PATH_MAX];snprintf(path,sizeof(path),"%s/online",sys_root);return read_text(path,out,size);
}
#define NO_TURBO "intel_pstate/no_turbo"
#define MIN_PCT "intel_pstate/min_perf_pct"
static int intel_policies(const struct policy *p,size_t count) {
    for(size_t i=0;i<count;i++) {
        char driver[64],affected[64],related[64];
        unsigned long member;
        if(read_attr(p[i].id,"scaling_driver",driver,sizeof(driver)) || strcmp(driver,"intel_cpufreq") ||
           read_attr(p[i].id,"affected_cpus",affected,sizeof(affected)) || !numeric(affected,&member) ||
           read_attr(p[i].id,"related_cpus",related,sizeof(related)) || strcmp(affected,related) ||
           member>1048575 || !contains_cpu(turbo.online,(unsigned)member)) {
            errno=ENOTSUP;return -1;
        }
    }
    return 0;
}
static int turbo_snapshot(const struct policy *p,size_t count) {
    if(!turbo.enabled)return 0;
    if(boost_online(turbo.online,sizeof(turbo.online)) || intel_policies(p,count) ||
       global_control(NO_TURBO,&turbo.original,false,1))return -1;
    /* With per-CPU limits, the global percentage attribute may be absent. */
    if(global_control(MIN_PCT,&turbo.min_pct,false,100)) {
        if(errno!=ENOENT)return -1;
        turbo.min_pct=NO_PERF_PCT;
    }
    fprintf(stderr,"TURBO_BEFORE no_turbo=%lu\n",turbo.original);
    return 0;
}
static int turbo_disable(struct policy *p,size_t n) {
    if(!turbo.enabled)return 0;
    unsigned long value=1;
    turbo.touched=true;
    /* Changing no_turbo may constrain limits and existing userspace requests. */
    for(size_t i=0;i<n;i++) {
        if(!strcmp(p[i].governor,"userspace"))p[i].touched=true;
    }
    if(global_control(NO_TURBO,&value,!turbo.original,1) || value!=1)return -1;
    if(turbo.min_pct!=NO_PERF_PCT) {
        if(global_control(MIN_PCT,&turbo.applied_min_pct,false,100))return -1;
        turbo.have_applied_min=true;
    }
    fputs("TURBO_DURING no_turbo=1\n",stderr);
    return 0;
}
static int turbo_restore(const struct policy *p,size_t n) {
    if(!turbo.touched)return 0;
    char online[65536];
    unsigned long value;
    if(boost_online(online,sizeof(online)) || strcmp(online,turbo.online) || intel_policies(p,n) ||
       global_control(NO_TURBO,&value,false,1))goto failed;
    if(value!=turbo.original && global_control(NO_TURBO,&turbo.original,true,1))goto failed;
    /* Disabling Turbo can reduce min_perf_pct. Re-enabling it need not undo that. */
    if(!turbo.original && turbo.min_pct!=NO_PERF_PCT) {
        if(global_control(MIN_PCT,&value,false,100))goto failed;
        if(value!=turbo.min_pct && (value>turbo.min_pct ||
           (turbo.have_applied_min && value!=turbo.applied_min_pct) ||
           global_control(MIN_PCT,&turbo.min_pct,true,100)))goto failed;
    }
    fprintf(stderr,"TURBO_RESTORATION errors=0 no_turbo=%lu\n",turbo.original);
    return 0;
failed:
    fputs("TURBO_RESTORATION errors=1 check no_turbo, min_perf_pct and online policies\n",stderr);
    return 1;
}
static int boost_hwcr(const char *phase,bool require_disabled) {
#ifndef VB_HELPER_TESTING
    char pattern[PATH_MAX];snprintf(pattern,sizeof(pattern),"%s/cpu[0-9]*",sys_root);
    glob_t paths={0};int errors=0;
    if(glob(pattern,0,NULL,&paths)){globfree(&paths);return 1;}
    for(size_t i=0;i<paths.gl_pathc;i++) {
        const char *name=strrchr(paths.gl_pathv[i],'/')+4;unsigned long cpu;
        if(!numeric(name,&cpu) || cpu>1048575 || !contains_cpu(boost.online,(unsigned)cpu))continue;
        char path[64];snprintf(path,sizeof(path),"/dev/cpu/%lu/msr",cpu);
        int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);unsigned long long hwcr=0;struct stat st;
        if(fd<0 || fstat(fd,&st) || !S_ISCHR(st.st_mode) || pread(fd,&hwcr,8,0xc0010015)!=8) {
            fprintf(stderr,"BOOST_HWCR phase=%s cpu=%lu unavailable_errno=%d (no module loaded)\n",phase,cpu,errno);
            if(require_disabled)errors++;
        } else {
            unsigned disabled=(unsigned)((hwcr>>25)&1);
            fprintf(stderr,"BOOST_HWCR phase=%s cpu=%lu raw=0x%016llx cpb_dis=%u\n",phase,cpu,hwcr,disabled);
            if(require_disabled && !disabled)errors++;
        }
        if(fd>=0)close(fd);
    }
    globfree(&paths);return errors;
#else
    (void)phase;(void)require_disabled;return 0;
#endif
}
static int boost_snapshot(void) {
    if(!boost.enabled)return 0;
#ifndef VB_HELPER_TESTING
    unsigned a,b,c,d;char vendor[13]={0};
    if(!__get_cpuid(0,&a,&b,&c,&d)){errno=ENOTSUP;return -1;}
    memcpy(vendor,&b,4);memcpy(vendor+4,&d,4);memcpy(vendor+8,&c,4);
    if(strcmp(vendor,"AuthenticAMD")){errno=ENOTSUP;return -1;}
#endif
    if(global_boost(&boost.original,false) || boost_online(boost.online,sizeof(boost.online))){errno=ENOTSUP;return -1;}
    char path[PATH_MAX];snprintf(path,sizeof(path),"%s/cpufreq/policy*",sys_root);
    glob_t paths={0};if(glob(path,0,NULL,&paths) || paths.gl_pathc>MAX_POLICIES){globfree(&paths);return -1;}
    boost.policies=calloc(paths.gl_pathc,sizeof(*boost.policies));if(!boost.policies){globfree(&paths);return -1;}
    for(size_t i=0;i<paths.gl_pathc;i++) {
        unsigned id=(unsigned)number(strrchr(paths.gl_pathv[i],'/')+7,1048575);
        char active[65536],driver[64];unsigned long value;
        if(read_attr(id,"affected_cpus",active,sizeof(active)))goto failed;
        if(!*active)continue;
        if(read_attr(id,"scaling_driver",driver,sizeof(driver)) || strcmp(driver,"acpi-cpufreq") ||
           read_number(id,"boost",&value) || value>1 || (!boost.original && value))goto failed;
        boost.policies[boost.count++]=(struct boost_policy){id,value};
        fprintf(stderr,"BOOST_BEFORE policy=%u value=%lu\n",id,value);
    }
    globfree(&paths);
    fprintf(stderr,"BOOST_BEFORE global=%lu online=%s policies=%zu\n",boost.original,boost.online,boost.count);
    if(boost_hwcr("before",false))return -1;
    return boost.count?0:-1;
failed:
    globfree(&paths);errno=ENOTSUP;return -1;
}
static int boost_disable(void) {
    if(!boost.enabled)return 0;
    boost.touched=true;unsigned long zero=0;
    if(global_boost(&zero,true))return -1;
    for(size_t i=0;i<boost.count;i++) {
        unsigned long value;
        if(read_number(boost.policies[i].id,"boost",&value) || value){errno=EIO;return -1;}
        fprintf(stderr,"BOOST_DURING policy=%u value=0\n",boost.policies[i].id);
    }
    fputs("BOOST_DURING global=0\n",stderr);
    if(boost_hwcr("disabled",true)){errno=EIO;return -1;}return 0;
}
static int boost_restore(void) {
    if(!boost.touched)return 0;
    char online[65536];int errors=0;
    if(boost_online(online,sizeof(online)) || strcmp(online,boost.online)) {
        fputs("BOOST_RESTORATION errors=1 topology changed; saved state retained\n",stderr);return 1;
    }
    /* Global-off is restored without a transient enable. Local writes are
       forbidden by CPUFreq while global Boost is off, so verify zeros there. */
    unsigned long value=boost.original;
    if(global_boost(&value,true)){perror("restore global boost");errors++;}
    for(size_t i=0;i<boost.count;i++) {
        unsigned long observed=2;
        int bad=boost.original?write_number(boost.policies[i].id,"boost",boost.policies[i].value):
            (read_number(boost.policies[i].id,"boost",&observed) || observed!=boost.policies[i].value);
        if(bad) {
            fprintf(stderr,"BOOST_RESTORE ERROR policy=%u: %s\n",boost.policies[i].id,strerror(errno));errors++;
        } else fprintf(stderr,"BOOST_AFTER policy=%u value=%lu\n",boost.policies[i].id,boost.policies[i].value);
    }
#ifdef FTALAT_HOTPLUG
    errors+=boost_hwcr("after",!boost.original);
#else
    errors+=boost_hwcr("after",false);
#endif
    fprintf(stderr,"BOOST_AFTER global=%lu\nBOOST_RESTORATION errors=%d\n",value,errors);
    if(!errors)boost.touched=false;
    return errors;
}

static bool list_relation(const char *a,const char *b,bool subset) {
    while(*a) {
        while(*a && (isspace((unsigned char)*a) || *a==','))a++;
        if(!*a)break;
        char *end;errno=0;unsigned long first=strtoul(a,&end,10),last=first;
        if(errno || end==a || first>1048575)return false;
        a=end;
        if(*a=='-'){a++;last=strtoul(a,&end,10);if(errno || end==a || last<first || last>1048575)return false;a=end;}
        if(*a && !isspace((unsigned char)*a) && *a!=',')return false;
        for(unsigned long n=first;n<=last;n++) {
            bool found=contains_cpu(b,(unsigned)n);
            if(subset && !found)return false;
            if(!subset && found)return true;
        }
    }
    return subset;
}
/* Frequency table values are kHz, not CPU numbers. */
static bool table_has(unsigned id,unsigned long khz) {
    char table[65536];
    if(read_attr(id,"scaling_available_frequencies",table,sizeof(table)))return errno==ENOENT;
    if(!*table)return true;
    char *save=NULL;
    for(char *v=strtok_r(table," \t\n",&save);v;v=strtok_r(NULL," \t\n",&save)) {
        unsigned long n;if(!numeric(v,&n))return false;if(n==khz)return true;
    }
    return false;
}
static int snapshot(struct policy *p,unsigned id) {
    memset(p,0,sizeof(*p));p->id=id;
    char choices[4096];
    if(read_attr(id,"scaling_available_governors",choices,sizeof(choices)))return -1;
    bool user=false;char *save=NULL;
    for(char *s=strtok_r(choices," \t\n",&save);s;s=strtok_r(NULL," \t\n",&save))if(!strcmp(s,"userspace"))user=true;
    if(!user){fprintf(stderr,"policy%u: userspace governor unavailable\n",id);errno=ENOTSUP;return -1;}
    if(read_attr(id,"scaling_governor",p->governor,sizeof(p->governor)) || !safe_word(p->governor) ||
       read_number(id,"scaling_min_freq",&p->minimum) || read_number(id,"scaling_max_freq",&p->maximum))return -1;
    if(!strcmp(p->governor,"userspace") && read_number(id,"scaling_setspeed",&p->request))return -1;
    p->baseline=p->minimum;
    char table[65536];
    if(!read_attr(id,"scaling_available_frequencies",table,sizeof(table)) && *table) {
        unsigned long best=ULONG_MAX;char *cursor=NULL;
        for(char *v=strtok_r(table," \t\n",&cursor);v;v=strtok_r(NULL," \t\n",&cursor)) {
            unsigned long n;if(!numeric(v,&n))return -1;
            if(n>=p->minimum && n<=p->maximum && n<best)best=n;
        }
        if(best==ULONG_MAX){errno=ERANGE;return -1;}p->baseline=best;
    }
    return 0;
}
#ifdef FTALAT_HOTPLUG
#include "hotplug_support.h"
#include "idle_background.h"
#endif
static int restore(struct policy *p,size_t n) {
    /* Restore Intel limits before comparing bounds or replaying saved requests. */
    int errors=turbo_restore(p,n);
    for(size_t i=0;i<n;i++) {
        if(!p[i].touched)continue;
        char governor[32];unsigned long minimum,maximum;
        if(read_attr(p[i].id,"scaling_governor",governor,sizeof(governor)) ||
           read_number(p[i].id,"scaling_min_freq",&minimum) || read_number(p[i].id,"scaling_max_freq",&maximum))goto failed;
#ifdef FTALAT_HOTPLUG
        if(hotplug_enabled && p[i].id!=0 && p[i].id!=2 && hotplug_restore_limits(&p[i],minimum,maximum))goto failed;
        if(hotplug_enabled && p[i].id!=0 && p[i].id!=2) { minimum=p[i].minimum;maximum=p[i].maximum; }
        /* Re-online may reinitialize a governor; use the saved one below. */
        if(hotplug_enabled && p[i].id!=0 && p[i].id!=2 && strcmp(governor,"userspace") && strcmp(governor,p[i].governor)) {
            if(write_attr(p[i].id,"scaling_governor","userspace"))goto failed;
            strcpy(governor,"userspace");
        }
#endif
        /* Do not overwrite settings changed concurrently by another administrator. */
        if(minimum!=p[i].minimum || maximum!=p[i].maximum ||
           (strcmp(governor,"userspace") && strcmp(governor,p[i].governor))) {errno=EBUSY;goto failed;}
        if(strcmp(governor,p[i].governor) && write_attr(p[i].id,"scaling_governor",p[i].governor))goto failed;
        if(!strcmp(p[i].governor,"userspace") && write_number(p[i].id,"scaling_setspeed",p[i].request))goto failed;
        p[i].touched=false;
        continue;
failed:
        fprintf(stderr,"RESTORE ERROR policy%u: %s\n",p[i].id,strerror(errno));errors++;
    }
    return errors;
}
static int secure_file(int fd) {
    struct stat st;
    if(fstat(fd,&st))return -1;
    if(!S_ISREG(st.st_mode) || st.st_uid!=0 || st.st_nlink!=1 || (st.st_mode&0077)){errno=EPERM;return -1;}
    return 0;
}
static int lock_global(void) {
    char path[PATH_MAX];snprintf(path,sizeof(path),"%s/vb-cpufreq.lock",state_root);
    int fd=open(path,O_CREAT|O_RDWR|O_CLOEXEC|O_NOFOLLOW,0600);
    if(fd<0 || secure_file(fd) || flock(fd,LOCK_EX|LOCK_NB)) {
        if(fd>=0)close(fd);
        fputs("Cannot acquire root-owned global lock; another experiment may be active.\n",stderr);return -1;
    }
    return fd;
}
static int boot_id(char *text,size_t size) {return read_text("/proc/sys/kernel/random/boot_id",text,size);}
static int save_state(const char *path,const struct policy *p,size_t n,uid_t uid) {
    int fd=open(path,O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC|O_NOFOLLOW,0600);if(fd<0)return -1;
    FILE *f=fdopen(fd,"w");if(!f){close(fd);return -1;}
    char boot[64];if(boot_id(boot,sizeof(boot))){fclose(f);return -1;}
#ifdef FTALAT_HOTPLUG
    fprintf(f,"%s %s %ld %lu %zu\n",idle_mode?"VBSTATE4":hotplug_enabled?"VBSTATE3":"VBSTATE2",boot,(long)getpid(),(unsigned long)uid,n);
#else
    fprintf(f,"%s %s %ld %lu %zu\n",turbo.enabled?"VBSTATE5":"VBSTATE2",boot,(long)getpid(),(unsigned long)uid,n);
#endif
    for(size_t i=0;i<n;i++)fprintf(f,"%u %s %lu %lu %lu %lu\n",p[i].id,p[i].governor,p[i].minimum,p[i].maximum,p[i].request,p[i].baseline);
    if(turbo.enabled)fprintf(f,"INTEL_TURBO %lu %lu %s\n",turbo.original,turbo.min_pct,turbo.online);
    else fprintf(f,"BOOST %lu %zu %s\n",boost.original,boost.count,boost.enabled?boost.online:"-");
    for(size_t i=0;i<boost.count;i++)fprintf(f,"%u %lu\n",boost.policies[i].id,boost.policies[i].value);
#ifdef FTALAT_HOTPLUG
    if(hotplug_enabled)fprintf(f,"HOTPLUG 0-15\n");
    if(idle_mode)idle_save(f);
#endif
    bool bad=fflush(f)!=0;
    if(!bad && fsync(fd))bad=true;
    if(fclose(f))bad=true;
    int dir=open(state_root,O_RDONLY|O_DIRECTORY|O_CLOEXEC);if(dir<0)return -1;
    if(fsync(dir))bad=true;
    close(dir);
    return bad?-1:0;
}
static int recover(unsigned long pid) {
    if(pid<=1 || pid>INT_MAX){fputs("Invalid recovery PID\n",stderr);return 1;}
    if(!kill((pid_t)pid,0) || errno!=ESRCH){fputs("Recovery refused: PID is still present.\n",stderr);return 1;}
    char path[PATH_MAX];snprintf(path,sizeof(path),"%s/vb-cpufreq-%lu.state",state_root,pid);
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);if(fd<0 || secure_file(fd)){if(fd>=0)close(fd);perror("recovery state");return 1;}
    FILE *f=fdopen(fd,"r");if(!f){close(fd);return 1;}
    char magic[16],boot[64],current_boot[64];unsigned long recorded_pid,uid;size_t n;
    if(fscanf(f,"%15s %63s %lu %lu %zu",magic,boot,&recorded_pid,&uid,&n)!=5 || (strcmp(magic,"VBSTATE1") && strcmp(magic,"VBSTATE2")
#ifdef FTALAT_HOTPLUG
        && strcmp(magic,"VBSTATE3") && strcmp(magic,"VBSTATE4")
#else
        && strcmp(magic,"VBSTATE5")
#endif
        ) ||
       recorded_pid!=pid || !n || n>MAX_POLICIES || boot_id(current_boot,sizeof(current_boot)) || strcmp(boot,current_boot)) {
        fclose(f);fputs("Invalid/stale recovery state\n",stderr);return 1;
    }
    struct policy *saved=calloc(n,sizeof(*saved));if(!saved){fclose(f);return 1;}
    bool valid=true;
    for(size_t i=0;i<n;i++) {
        struct policy *p=&saved[i];
        if(fscanf(f,"%u %31s %lu %lu %lu %lu",&p->id,p->governor,&p->minimum,&p->maximum,&p->request,&p->baseline)!=6 ||
           p->id>1048575 || !safe_word(p->governor) || !p->minimum || p->minimum>p->maximum ||
           (!strcmp(p->governor,"userspace") && (!p->request || p->request>1000000000))) {valid=false;break;}
        p->touched=true;
    }
    if(valid && !strcmp(magic,"VBSTATE5")) {
        char tag[16];
        valid=fscanf(f,"%15s %lu %lu %65535s",tag,&turbo.original,&turbo.min_pct,turbo.online)==4 &&
              !strcmp(tag,"INTEL_TURBO") && turbo.original<=1 && turbo.min_pct<=NO_PERF_PCT;
        turbo.enabled=turbo.touched=valid;
    }
    if(valid && (!strcmp(magic,"VBSTATE2")
#ifdef FTALAT_HOTPLUG
        || !strcmp(magic,"VBSTATE3") || !strcmp(magic,"VBSTATE4")
#endif
        )) {
        char tag[16];
        if(fscanf(f,"%15s %lu %zu %65535s",tag,&boost.original,&boost.count,boost.online)!=4 ||
           strcmp(tag,"BOOST") || boost.original>1 || boost.count>MAX_POLICIES)valid=false;
        if(valid && boost.count) {
            boost.policies=calloc(boost.count,sizeof(*boost.policies));
            if(!boost.policies)valid=false;
            for(size_t i=0;i<boost.count && valid;i++) {
                if(fscanf(f,"%u %lu",&boost.policies[i].id,&boost.policies[i].value)!=2 ||
                   boost.policies[i].id>1048575 || boost.policies[i].value>1)valid=false;
            }
            boost.enabled=boost.touched=true;
        }
    }
#ifdef FTALAT_HOTPLUG
    if(valid && !strcmp(magic,"VBSTATE3")) {
        char tag[16],original[32];
        valid=fscanf(f,"%15s %31s",tag,original)==2 && !strcmp(tag,"HOTPLUG") && !strcmp(original,"0-15") && n==16 && boost.count==16 && !strcmp(boost.online,"0-15");
        bool seen[16]={0},seen_boost[16]={0};
        for(size_t i=0;i<n && valid;i++) {
            if(saved[i].id>=16 || seen[saved[i].id] || saved[i].maximum>1000000000UL ||
               saved[i].baseline<saved[i].minimum || saved[i].baseline>saved[i].maximum)valid=false;
            else seen[saved[i].id]=true;
        }
        for(size_t i=0;i<boost.count && valid;i++) {
            unsigned id=boost.policies[i].id;
            if(id>=16 || seen_boost[id])valid=false;
            else seen_boost[id]=true;
        }
        hotplug_enabled=valid;
    }
    if(valid && !strcmp(magic,"VBSTATE4"))
        valid=n==16 && boost.count==16 && !strcmp(boost.online,"0-15") && idle_load(f);
#endif
    int ch;while((ch=fgetc(f))!=EOF)if(!isspace((unsigned char)ch))valid=false;
    fclose(f);
    if(!valid){free(saved);fputs("Malformed recovery entries\n",stderr);return 1;}
    int errors=0;
#ifdef FTALAT_HOTPLUG
    errors=hotplug_restore();
    if(errors){free(saved);free(boost.policies);fprintf(stderr,"RECOVERY restore_errors=%d\n",errors);return 1;}
    errors+=idle_restore();
#endif
    errors+=restore(saved,n);errors+=boost_restore();free(saved);free(boost.policies);
    if(!errors && unlink(path)){perror("unlink state");errors++;}
    fprintf(stderr,"RECOVERY restore_errors=%d\n",errors);return errors?1:0;
}
static int reserve_controller_cpu(const char *siblings) {
    size_t bytes=CPU_ALLOC_SIZE(1048576);
    cpu_set_t *mask=CPU_ALLOC(1048576);if(!mask)return -1;
    CPU_ZERO_S(bytes,mask);
    if(sched_getaffinity(0,bytes,mask)){CPU_FREE(mask);return -1;}
    int selected=-1;
    for(unsigned n=0;n<1048576;n++)if(CPU_ISSET_S(n,bytes,mask) && !contains_cpu(siblings,n)){selected=(int)n;break;}
    if(selected<0){CPU_FREE(mask);if(rt_priority){errno=ENOSPC;return -1;}return 0;}
    CPU_ZERO_S(bytes,mask);CPU_SET_S(selected,bytes,mask);
    int rc=sched_setaffinity(0,bytes,mask);CPU_FREE(mask);
    if(!rc)fprintf(stderr,"CONTROLLER cpu=%d\n",selected);
    return rc;
}
static bool cycles_times,no_cycles;
static int open_cycles(void) {
#ifdef VB_HELPER_TESTING
    return open("/dev/zero",O_RDONLY|O_CLOEXEC);
#else
    struct perf_event_attr attr={0};
    attr.size=sizeof(attr);attr.type=PERF_TYPE_HARDWARE;attr.config=PERF_COUNT_HW_CPU_CYCLES;
    if(cycles_times){attr.pinned=1;attr.read_format=PERF_FORMAT_TOTAL_TIME_ENABLED|PERF_FORMAT_TOTAL_TIME_RUNNING;}
    return (int)syscall(SYS_perf_event_open,&attr,0,-1,-1,PERF_FLAG_FD_CLOEXEC);
#endif
}
static void close_extra_fds(void) {
#ifdef SYS_close_range
    if(!syscall(SYS_close_range,5U,~0U,0U))return;
#endif
    long limit=sysconf(_SC_OPEN_MAX);if(limit<0)limit=1048576;
    for(int fd=5;fd<limit;fd++)close(fd);
}
static void child_exec(int control,pid_t parent,struct passwd *pw,char **command) {
    if(setpgid(0,0))_exit(126);
    int cycles=no_cycles?-1:open_cycles();if(!no_cycles && cycles<0){perror("open child cycles counter");_exit(126);}
    struct sched_param scheduling={.sched_priority=(int)rt_priority};
    if(sched_setscheduler(0,rt_priority?SCHED_FIFO:SCHED_OTHER,&scheduling)){perror("child scheduling");_exit(126);}
    if(initgroups(pw->pw_name,pw->pw_gid) || prctl(PR_SET_KEEPCAPS,0L,0L,0L,0L) ||
       setresgid(pw->pw_gid,pw->pw_gid,pw->pw_gid) || setresuid(pw->pw_uid,pw->pw_uid,pw->pw_uid))_exit(126);
    struct __user_cap_header_struct h={.version=_LINUX_CAPABILITY_VERSION_3,.pid=0};
    struct __user_cap_data_struct caps[2]={{0},{0}};
    if(syscall(SYS_capset,&h,caps) || prctl(PR_SET_NO_NEW_PRIVS,1L,0L,0L,0L) ||
       prctl(PR_SET_PDEATHSIG,(long)SIGKILL,0L,0L,0L) || getppid()!=parent || getuid()==0 || geteuid()==0)_exit(126);
    if(dup2(control,3)<0 || fcntl(3,F_SETFD,0)<0)_exit(126);
    if(no_cycles) {
        if(close(4) && errno!=EBADF)_exit(126);
    } else if(dup2(cycles,4)<0 || fcntl(4,F_SETFD,0)<0)_exit(126);
    close_extra_fds();
    if(clearenv() || setenv("PATH","/usr/bin:/bin",1) || setenv("LC_ALL","C",1) ||
       setenv("HOME",pw->pw_dir,1) || setenv("USER",pw->pw_name,1) || setenv("LOGNAME",pw->pw_name,1))_exit(126);
    struct sigaction reset={0};reset.sa_handler=SIG_DFL;sigemptyset(&reset.sa_mask);
    sigaction(SIGINT,&reset,NULL);sigaction(SIGTERM,&reset,NULL);sigaction(SIGHUP,&reset,NULL);sigaction(SIGALRM,&reset,NULL);sigaction(SIGPIPE,&reset,NULL);
    execv(command[0],command);perror("unprivileged exec");_exit(126);
}
static void usage(void) {
    puts(VERSION "\nUsage: sudo /usr/local/libexec/ftalat-cpufreq-helper --cpu N --from-khz N --to-khz N --scope policy|core|all [--cycles-times|--no-cycles] [--background-khz N (requires scope core or all)] [--rt-priority 0..99] [--boost-off-all] --watch-pid N -- /absolute/program args...\n"
         "Recovery: sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID\n"
         "Only the helper is root. Program runs as SUDO_UID with target frequency FD 3 and task cycles FD 4 unless --no-cycles is set.\n"
         "No CPUFreq bounds are expanded during measurements. No shell commands are executed as root.");
#ifndef FTALAT_HOTPLUG
    puts("--intel-turbo-off-all requires --scope all, intel_cpufreq and per-policy minima.");
#else
    puts("--offline-background keeps CPUs 0 and 2 only. VBSTATE3 recovery requires this helper; re-online resets are restored to saved limits.");
    puts("--idle-c2 / --idle-shallow restrict background CPUIdle states. VBSTATE4 recovery requires this helper.");
#endif
}
int main(int argc,char **argv) {
    if(argc==2 && (!strcmp(argv[1],"--version") || !strcmp(argv[1],"--help"))){usage();return 0;}
    if(argc==2 && !strcmp(argv[1],"--self-test")) {
        unsigned long n;
        if(!contains_cpu("0-2,8 10-11",11) || contains_cpu("0-2,8",3) || !numeric("123",&n) || numeric("-1",&n) || !safe_word("acpi_cpufreq"))return 1;
        puts("PASS: helper argument and CPU-list validators");return 0;
    }
    if(getuid()!=0 || geteuid()!=0){fputs("Use sudo for the installed helper only.\n",stderr);return 1;}
    umask(077);
    signal(SIGPIPE,SIG_IGN); /* A closed user log pipe must not kill the restorer. */
    unsigned cpu=UINT_MAX;unsigned long from=0,to=0,recovery=0,watch_pid=0;bool all=false,policy_only=false;int cmd=0;
    for(int i=1;i<argc;i++) {
        if(!strcmp(argv[i],"--")){cmd=i+1;break;}
#ifdef FTALAT_HOTPLUG
        if(!strcmp(argv[i],"--offline-background")){hotplug_enabled=true;continue;}
        if(!strcmp(argv[i],"--idle-c2") || !strcmp(argv[i],"--idle-shallow")){
            if(idle_mode){usage();return 1;}
            idle_mode=!strcmp(argv[i],"--idle-c2")?"c2":"shallow";
            continue;
        }
#endif
#ifndef FTALAT_HOTPLUG
        if(!strcmp(argv[i],"--intel-turbo-off-all")){turbo.enabled=true;continue;}
#endif
        if(!strcmp(argv[i],"--boost-off-all")){boost.enabled=true;continue;}
        if(!strcmp(argv[i],"--cycles-times")){if(no_cycles)return 1;cycles_times=true;continue;}
        if(!strcmp(argv[i],"--no-cycles")){if(cycles_times)return 1;no_cycles=true;continue;}
        if(i+1>=argc){usage();return 1;}
        const char *key=argv[i],*value=argv[++i];
        if(!strcmp(key,"--cpu"))cpu=(unsigned)number(value,1048575);
        else if(!strcmp(key,"--from-khz"))from=number(value,1000000000);
        else if(!strcmp(key,"--to-khz"))to=number(value,1000000000);
        else if(!strcmp(key,"--background-khz")){background_khz=number(value,1000000000);if(!background_khz){usage();return 1;}}
        else if(!strcmp(key,"--scope")){if(strcmp(value,"policy") && strcmp(value,"core") && strcmp(value,"all")){usage();return 1;}all=!strcmp(value,"all");policy_only=!strcmp(value,"policy");}
        else if(!strcmp(key,"--rt-priority"))rt_priority=(unsigned)number(value,99);
        else if(!strcmp(key,"--watch-pid"))watch_pid=number(value,INT_MAX);
        else if(!strcmp(key,"--recover"))recovery=number(value,INT_MAX);
#ifdef VB_HELPER_TESTING
        else if(!strcmp(key,"--test-sysfs"))sys_root=value;
        else if(!strcmp(key,"--test-state"))state_root=value;
#endif
        else{usage();return 1;}
    }
#ifdef VB_HELPER_TESTING
    if(strncmp(sys_root,"/tmp/vb-privsep-test.",21) || strncmp(state_root,"/tmp/vb-privsep-test.",21)) {
        fputs("Test build requires fake paths under /tmp/vb-privsep-test.*\n",stderr);return 1;
    }
#endif
#ifndef VB_HELPER_TESTING
    struct statfs fs;
    if(statfs(sys_root,&fs) || fs.f_type!=SYSFS_MAGIC){fputs("Expected the real sysfs mount\n",stderr);return 1;}
#endif
    struct stat state_directory;
    if(lstat(state_root,&state_directory) || !S_ISDIR(state_directory.st_mode) || state_directory.st_uid!=0 || (state_directory.st_mode&0022)) {
        fputs("Recovery directory must be a root-owned directory without group/other write access.\n",stderr);return 1;
    }
    if(turbo.enabled && (!all || background_khz || boost.enabled || recovery)){
        fputs("Intel Turbo control requires scope all and per-policy minima\n",stderr);return 1;
    }
    if(background_khz && policy_only){fputs("--background-khz requires --scope core or all\n",stderr);return 1;}
    int lock=lock_global();if(lock<0)return 1;
    if(recovery){int rc=recover(recovery);close(lock);return rc;}
    unsigned long uid_value;
    if(!numeric(getenv("SUDO_UID"),&uid_value) || !uid_value || uid_value>=UINT_MAX){fputs("A non-root sudo caller is required.\n",stderr);close(lock);return 1;}
    struct passwd *pw=getpwuid((uid_t)uid_value);
    if(!pw || !pw->pw_uid || cpu==UINT_MAX || !from || !to || from==to || cmd<=0 || cmd>=argc || argv[cmd][0]!='/'){usage();close(lock);return 1;}
    char watched[64];struct stat watcher_stat;
    snprintf(watched,sizeof(watched),"/proc/%lu",watch_pid);
    if(watch_pid<=1 || stat(watched,&watcher_stat) || watcher_stat.st_uid!=pw->pw_uid) {
        fputs("Watcher must be a live process owned by the sudo caller.\n",stderr);close(lock);return 1;
    }
    int watch_fd=(int)syscall(SYS_pidfd_open,(pid_t)watch_pid,0U);
    if(watch_fd<0){perror("pidfd_open watcher (Linux 5.3+ required)");close(lock);return 1;}
    char path[PATH_MAX],resolved[PATH_MAX],prefix[PATH_MAX],siblings[65536];
    snprintf(path,sizeof(path),"%s/cpu%u/cpufreq",sys_root,cpu);
    snprintf(prefix,sizeof(prefix),"%s/cpufreq/policy",sys_root);
    if(!realpath(path,resolved) || strncmp(resolved,prefix,strlen(prefix))){perror("target policy");close(lock);return 1;}
    unsigned target=(unsigned)number(resolved+strlen(prefix),1048575);
    snprintf(path,sizeof(path),"%s/cpu%u/topology/thread_siblings_list",sys_root,cpu);
    if(read_text(path,siblings,sizeof(siblings)) || !contains_cpu(siblings,cpu)){perror("SMT topology");close(lock);return 1;}
    char related[65536];
    if(read_attr(target,"related_cpus",related,sizeof(related))){perror("related_cpus");close(lock);return 1;}
    if(!list_relation(related,siblings,true)){fputs("Target policy spans physical cores.\n",stderr);close(lock);return 1;}
    char single_cpu[16];
    snprintf(single_cpu,sizeof(single_cpu),"%u",cpu);
    if(policy_only && (strcmp(related,single_cpu) ||
       read_attr(target,"affected_cpus",related,sizeof(related)) || strcmp(related,single_cpu))){
        fputs("Policy-only mode requires one online CPU in the target policy.\n",stderr);close(lock);return 1;
    }
    snprintf(path,sizeof(path),"%s/cpufreq/policy*",sys_root);
    glob_t matches={0};if(glob(path,0,NULL,&matches) || matches.gl_pathc>MAX_POLICIES){fputs("Cannot enumerate policies\n",stderr);close(lock);return 1;}
    struct policy *saved=calloc(matches.gl_pathc,sizeof(*saved));if(!saved){globfree(&matches);close(lock);return 1;}
    size_t count=0;bool found=false,valid=true;
    for(size_t i=0;i<matches.gl_pathc;i++) {
        const char *name=strrchr(matches.gl_pathv[i],'/');unsigned id=(unsigned)number(name+7,1048575);
        char affected[65536];if(read_attr(id,"affected_cpus",affected,sizeof(affected))){valid=false;break;}
        if(!*affected)continue;
        bool include=all || id==target;
        if(!include && !policy_only)include=list_relation(affected,siblings,false);
        if(!include)continue;
        if(background_khz && !all && id!=target &&
           (read_attr(id,"related_cpus",related,sizeof(related)) ||
            !list_relation(related,siblings,true) || !list_relation(affected,siblings,true))){
            fprintf(stderr,"policy%u: sibling background policy spans physical cores (no settings changed)\n",id);
            valid=false;break;
        }
        if(snapshot(&saved[count],id)){perror("snapshot/preflight");valid=false;break;}
        if(id==target) {
            found=true;
            if(from<saved[count].minimum || from>saved[count].maximum || to<saved[count].minimum || to>saved[count].maximum ||
               !table_has(id,from) || !table_has(id,to)){fputs("Requested frequencies exceed current bounds/table; bounds will not be expanded.\n",stderr);valid=false;break;}
        } else if(background_khz) {
            if(background_khz<saved[count].minimum || background_khz>saved[count].maximum || !table_has(id,background_khz)) {
                fprintf(stderr,"policy%u: background frequency exceeds current bounds/table (no settings changed)\n",id);valid=false;break;
            }
            saved[count].baseline=background_khz;
        }
        count++;
    }
    globfree(&matches);
    if(!valid || !found || !count){free(saved);close(lock);return 1;}
    if(background_khz && count<2){
        fputs("No online background policy in the requested scope (no settings changed)\n",stderr);
        free(saved);close(lock);return 1;
    }
    if(background_khz)fprintf(stderr,"BACKGROUND requested_khz=%lu policies=%zu\n",background_khz,count-1);
#ifdef FTALAT_HOTPLUG
    if(idle_mode && (hotplug_enabled || cpu!=2 || !all || !boost.enabled ||
       (background_khz!=1500000 && background_khz!=2800000) || rt_priority ||
       hotplug_preflight(saved,count) || idle_discover())) {
        fputs("CPUIdle preflight failed (no settings changed): requires supported EPYC topology and acpi_idle C1/C2\n",stderr);
        free(saved);close(lock);return 1;
    }
    if(hotplug_enabled && (cpu!=2 || !all || !boost.enabled || background_khz!=1500000 || rt_priority || hotplug_preflight(saved,count))) {
        fputs("Hotplug requires CPU2, scope all, background 1500000, Boost off, RT0, all 16 single-CPU policies online; no settings changed\n",stderr);free(saved);close(lock);return 1;
    }
#endif
    if(turbo_snapshot(saved,count)){perror("Intel Turbo preflight (no settings changed)");free(saved);close(lock);return 1;}
    if(boost_snapshot()){perror("global Boost preflight (no settings changed)");free(saved);free(boost.policies);close(lock);return 1;}
    if(reserve_controller_cpu(siblings)){perror("need an allowed CPU outside the measured physical core for the guardian");free(saved);close(watch_fd);close(lock);return 1;}
    if(!no_cycles){
        int probe=open_cycles();
        if(probe<0){perror("hardware cycles counter unavailable (no CPU settings changed)");free(saved);close(watch_fd);close(lock);return 1;}
        close(probe);
    }
    int control=open_attribute(target,"scaling_setspeed");if(control<0){perror("target descriptor");free(saved);close(lock);return 1;}
    char state[PATH_MAX];snprintf(state,sizeof(state),"%s/vb-cpufreq-%ld.state",state_root,(long)getpid());
    if(save_state(state,saved,count,pw->pw_uid)){perror("save recovery state (no settings changed)");close(control);free(saved);close(lock);return 1;}
    fprintf(stderr,"SCHEDULING requested_rt_priority=%u\n",rt_priority);
    fprintf(stderr,"HELPER pid=%ld caller_uid=%lu scope=%s policies=%zu recovery=%s\n",(long)getpid(),uid_value,all?"all":policy_only?"policy":"core",count,state);
    struct sigaction action={0};action.sa_handler=interrupted;sigemptyset(&action.sa_mask);
    if(sigaction(SIGINT,&action,NULL) || sigaction(SIGTERM,&action,NULL) || sigaction(SIGHUP,&action,NULL) || sigaction(SIGALRM,&action,NULL))valid=false;
    int rc=1;
    if(valid && !stop_signal && turbo_disable(saved,count)){perror("disable Intel Turbo");valid=false;}
    if(valid && !stop_signal && boost_disable()){perror("disable global Boost");valid=false;}
    for(size_t i=0;i<count && valid && !stop_signal;i++) {
        saved[i].touched=true;
        fprintf(stderr,"POLICY id=%u original_governor=%s min=%lu max=%lu original_request=%lu baseline=%lu\n",
            saved[i].id,saved[i].governor,saved[i].minimum,saved[i].maximum,saved[i].request,saved[i].baseline);
        if(write_attr(saved[i].id,"scaling_governor","userspace") || write_number(saved[i].id,"scaling_setspeed",saved[i].baseline)){perror("configure policy");valid=false;}
    }
#ifdef FTALAT_HOTPLUG
    if(valid && !stop_signal && hotplug_disable()){perror("offline background CPUs");valid=false;}
    if(valid && !stop_signal && (idle_apply() || idle_sample(false))){
        fputs("CPUIdle setup or initial snapshot failed\n",stderr);valid=false;
    }
#endif
    if(valid && !stop_signal) {
        pid_t parent=getpid(),child=fork();
        if(child==0)child_exec(control,parent,pw,&argv[cmd]);
        if(child<0)perror("fork");
        else {
            (void)setpgid(child,child);
            bool sent=false;int status=0;pid_t waited;
            sigset_t blocked,original_mask;
            sigemptyset(&original_mask);
            sigemptyset(&blocked);sigaddset(&blocked,SIGINT);sigaddset(&blocked,SIGTERM);
            sigaddset(&blocked,SIGHUP);sigaddset(&blocked,SIGALRM);
            if(sigprocmask(SIG_BLOCK,&blocked,&original_mask)){stop_signal=SIGTERM;kill(-child,SIGKILL);}
            int child_fd=(int)syscall(SYS_pidfd_open,child,0U);
            if(child_fd<0) { stop_signal=SIGTERM; kill(-child,SIGKILL); }
            struct pollfd observed[2]={{.fd=child_fd,.events=POLLIN},{.fd=watch_fd,.events=POLLIN}};
            while(child_fd>=0) {
                if(stop_signal && !sent){kill(-child,SIGTERM);alarm(3);sent=true;}
                if(force_kill)kill(-child,SIGKILL);
                int event=ppoll(observed,2,NULL,&original_mask);
                if(event<0 && errno==EINTR)continue;
                if(event<0){stop_signal=SIGTERM;kill(-child,SIGKILL);break;}
                if(observed[0].revents)break;
                if(observed[1].revents){stop_signal=SIGTERM;observed[1].fd=-1;}
            }
            do {waited=waitpid(child,&status,0);}while(waited<0 && errno==EINTR);
            alarm(0);
            sigprocmask(SIG_SETMASK,&original_mask,NULL);
            if(child_fd>=0)close(child_fd);
            rc=waited<0?1:WIFEXITED(status)?WEXITSTATUS(status):128+WTERMSIG(status);
        }
    }
    close(control);
    /* Once the child is gone, finish restoration even after repeated Ctrl+C. */
    signal(SIGINT,SIG_IGN);signal(SIGTERM,SIG_IGN);signal(SIGHUP,SIG_IGN);signal(SIGALRM,SIG_IGN);
    int errors=0;
#ifdef FTALAT_HOTPLUG
    errors=hotplug_restore();
    if(!errors) {
        if(idle_mode && !rc && !stop_signal && idle_sample(true)){
            fputs("CPUIdle final snapshot failed\n",stderr);rc=1;
        }
        errors+=idle_restore();
        errors+=restore(saved,count);errors+=boost_restore();
    }
#else
    errors=restore(saved,count);errors+=boost_restore();
#endif
    if(!errors && unlink(state)){perror("remove recovery state");errors++;}
    fprintf(stderr,"HELPER_RESTORATION errors=%d child_status=%d\n",errors,rc);
    if(errors) {
#ifdef FTALAT_HOTPLUG
        fprintf(stderr,"Recovery needed: sudo /usr/local/libexec/ftalat-hotplug-helper --recover %ld\n",(long)getpid());
#else
        fprintf(stderr,"Recovery needed: sudo /usr/local/libexec/ftalat-cpufreq-helper --recover %ld\n",(long)getpid());
#endif
    }
    free(saved);free(boost.policies);close(watch_fd);close(lock);
    return errors?1:stop_signal?128+stop_signal:rc;
}
