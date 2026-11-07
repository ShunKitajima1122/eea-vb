#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/capability.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <unistd.h>
#define CHECK(c) do { if(!(c)){fprintf(stderr,"CHECK FAILED line %d: %s (errno=%d)\n",__LINE__,#c,errno);return 90;} } while(0)
int main(int argc,char **argv) {
    CHECK(argc==4);
    const char *mode=argv[3];
    if(!strncmp(mode,"background-",11)) {
        char path[4096],value[32];
        for(int i=1;i<3;i++) {
            snprintf(path,sizeof(path),"%s/cpufreq/policy%d/scaling_governor",argv[2],i);
            FILE *f=fopen(path,"r");CHECK(f && fgets(value,sizeof(value),f) && !strncmp(value,"userspace",9));fclose(f);
            snprintf(path,sizeof(path),"%s/cpufreq/policy%d/scaling_setspeed",argv[2],i);
            f=fopen(path,"r");CHECK(f && fgets(value,sizeof(value),f) && atoi(value)==2000000);fclose(f);
        }
        mode+=11;
    }
    if(!strncmp(mode,"boost-",6)) {
        char path[4096],value[16];
        snprintf(path,sizeof(path),"%s/cpufreq/boost",argv[2]);
        FILE *f=fopen(path,"r");CHECK(f && fgets(value,sizeof(value),f) && atoi(value)==0);fclose(f);
        for(int i=0;i<3;i++) {
            snprintf(path,sizeof(path),"%s/cpufreq/policy%d/boost",argv[2],i);
            f=fopen(path,"r");CHECK(f && fgets(value,sizeof(value),f) && atoi(value)==0);fclose(f);
        }
        mode+=6;
    }
    uid_t r,e,s;gid_t gr,ge,gs;
    CHECK(!getresuid(&r,&e,&s) && !getresgid(&gr,&ge,&gs));
    CHECK(r==65534 && e==65534 && s==65534 && gr==65534 && ge==65534 && gs==65534);
    CHECK(setuid(0)<0 && errno==EPERM);
    CHECK(prctl(PR_GET_NO_NEW_PRIVS,0L,0L,0L,0L)==1);
    int death=0;CHECK(!prctl(PR_GET_PDEATHSIG,&death) && death==SIGKILL);
    struct __user_cap_header_struct h={.version=_LINUX_CAPABILITY_VERSION_3,.pid=0};
    struct __user_cap_data_struct caps[2]={{0},{0}};
    CHECK(!syscall(SYS_capget,&h,caps));
    CHECK(!(caps[0].effective|caps[0].permitted|caps[0].inheritable|caps[1].effective|caps[1].permitted|caps[1].inheritable));
    CHECK((fcntl(3,F_GETFL)&O_ACCMODE)==O_WRONLY);
    char file[4096];snprintf(file,sizeof(file),"%s/cpufreq/policy0/scaling_governor",argv[2]);
    int forbidden=open(file,O_WRONLY);CHECK(forbidden<0 && errno==EACCES);
    unsigned long long counter;CHECK(read(4,&counter,sizeof(counter))==sizeof(counter));
    DIR *d=opendir("/proc/self/fd");CHECK(d!=NULL);
    struct dirent *ent;
    while((ent=readdir(d))) {
        if(ent->d_name[0]=='.')continue;
        int fd=atoi(ent->d_name);CHECK(fd<=4 || fd==dirfd(d));
    }
    closedir(d);
    CHECK(lseek(3,0,SEEK_SET)==0 && write(3,"2000000",7)==7);
    if(!strcmp(mode,"ignore-term"))signal(SIGTERM,SIG_IGN);
    FILE *report=fopen(argv[1],"wx");CHECK(report!=NULL);
    fprintf(report,"uid=%lu\neuid=%lu\npid=%ld\n",(unsigned long)r,(unsigned long)e,(long)getpid());
    CHECK(!fclose(report));
    if(!strcmp(mode,"failure"))return 42;
    if(!strcmp(mode,"kill-self"))raise(SIGKILL);
    if(!strcmp(mode,"hold") || !strcmp(mode,"ignore-term"))for(;;)pause();
    return 0;
}
