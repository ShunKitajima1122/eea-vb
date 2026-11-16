/* SPDX-License-Identifier: GPL-3.0-or-later
 * Only included by the dedicated EPYC helper.
 */
#include <time.h>

#define IDLE_STATES_MAX 16
static const char *idle_mode;
static struct idle_setting {
    unsigned cpu, state;
    unsigned long original, wanted;
    char name[32];
    unsigned long usage, time;
    unsigned long usage_delta, time_delta;
} idle_settings[16 * IDLE_STATES_MAX];
static size_t idle_count;
static bool idle_changed;
static struct timespec idle_sample_start;
static struct timespec idle_cpu_start[16];
static long long idle_cpu_elapsed_us[16];

static bool idle_cpu(unsigned cpu) {
    return cpu < 16 && cpu != 0 && cpu != 2;
}

static int idle_attr(unsigned cpu, unsigned state, const char *attribute, char *out, size_t size) {
    char path[PATH_MAX];
    snprintf(path, sizeof(path), "%s/cpu%u/cpuidle/state%u/%s", sys_root, cpu, state, attribute);
    return read_text(path, out, size);
}

static int idle_number(const struct idle_setting *s, const char *attribute, unsigned long *out) {
    char value[64];
    return idle_attr(s->cpu, s->state, attribute, value, sizeof(value)) || !numeric(value, out) ? -1 : 0;
}

static int idle_driver_online(void) {
    char path[PATH_MAX], value[64];
    snprintf(path, sizeof(path), "%s/cpuidle/current_driver", sys_root);
    if(read_text(path, value, sizeof(value)) || strcmp(value, "acpi_idle")) return -1;
    return boost_online(value, sizeof(value)) || strcmp(value, "0-15") ? -1 : 0;
}

static int idle_discover(void) {
    if(idle_driver_online()) return -1;
    idle_count = 0;
    for(unsigned cpu = 1; cpu < 16; cpu++) {
        if(!idle_cpu(cpu)) continue;
        bool c1 = false, c2 = false;
        for(unsigned state = 0; state <= IDLE_STATES_MAX; state++) {
            struct idle_setting s = {.cpu = cpu, .state = state};
            if(idle_attr(cpu, state, "name", s.name, sizeof(s.name))) {
                if(errno != ENOENT) return -1;
                break;
            }
            if(state == IDLE_STATES_MAX || !safe_word(s.name) ||
               idle_number(&s, "disable", &s.original) || s.original > 1) return -1;
            if(!c2 && !strcmp(s.name, "C1") && !s.original) c1 = true;
            if(!strcmp(s.name, "C2")) {
                if(c2 || !c1) return -1;
                c2 = true;
            }
            if(!c2) continue;
            s.wanted = strcmp(s.name, "C2") || strcmp(idle_mode, "c2");
            idle_settings[idle_count++] = s;
        }
        if(!c2) {
            fprintf(stderr, "CPU%u needs enabled C1 and an ACPI C2 state\n", cpu);
            return -1;
        }
    }
    return 0;
}

static int idle_write(const struct idle_setting *s, unsigned long value) {
    char path[PATH_MAX], name[32];
    unsigned long current;
    if(idle_attr(s->cpu, s->state, "name", name, sizeof(name)) || strcmp(name, s->name) ||
       idle_number(s, "disable", &current)) return -1;
    if(current == value) return 0;
    snprintf(path, sizeof(path), "%s/cpu%u/cpuidle/state%u/disable", sys_root, s->cpu, s->state);
    int fd = open(path, O_WRONLY | O_CLOEXEC | O_NOFOLLOW);
    if(fd < 0) return -1;
    struct stat st;
    char byte = (char)('0' + value);
    int bad = fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid || (st.st_mode & 0022) ||
              write(fd, &byte, 1) != 1;
    close(fd);
    return bad || idle_number(s, "disable", &current) || current != value ? -1 : 0;
}

static int idle_apply(void) {
    if(!idle_mode) return 0;
    idle_changed = true;
    /* Disable deeper states before enabling C2. */
    for(size_t i = idle_count; i > 0; i--) {
        struct idle_setting *s = &idle_settings[i-1];
        if(stop_signal || idle_write(s, s->wanted)) return -1;
    }
    return 0;
}

static long long idle_elapsed_us(struct timespec start, struct timespec end) {
    return ((long long)end.tv_sec - start.tv_sec) * 1000000
           + (end.tv_nsec - start.tv_nsec) / 1000;
}

static int idle_sample_cpu(size_t first, size_t end, bool after) {
    unsigned cpu = idle_settings[first].cpu;
#ifndef VB_HELPER_TESTING
    /* Execute on this CPU before reading its counters. This wakes it, so the
       preceding idle interval is accounted before either boundary sample. */
    cpu_set_t target;
    CPU_ZERO(&target);
    CPU_SET(cpu, &target);
    if(sched_setaffinity(0, sizeof(target), &target) || sched_getcpu() != (int)cpu) return -1;
#endif
    struct timespec now;
    for(size_t i = first; i < end; i++) {
        struct idle_setting *s = &idle_settings[i];
        unsigned long disable, usage, time;
        if(idle_number(s, "disable", &disable) || disable != s->wanted ||
           idle_number(s, "usage", &usage) || idle_number(s, "time", &time)) return -1;
        /* C2 is the first tracked state for each CPU. Timestamp its time read. */
        if(i == first && clock_gettime(CLOCK_MONOTONIC, &now)) return -1;
        if(after) {
            if(usage < s->usage || time < s->time) return -1;
            s->usage_delta = usage - s->usage;
            s->time_delta = time - s->time;
        } else {
            s->usage = usage;
            s->time = time;
        }
    }
    if(after) {
        idle_cpu_elapsed_us[cpu] = idle_elapsed_us(idle_cpu_start[cpu], now);
        if(idle_cpu_elapsed_us[cpu] <= 0) return -1;
    } else {
        idle_cpu_start[cpu] = now;
    }
    return 0;
}

static int idle_sample(bool after) {
    if(!idle_mode) return 0;
    if(idle_driver_online()) return -1;
    cpu_set_t original;
    if(sched_getaffinity(0, sizeof(original), &original)) return -1;
    struct timespec now;
    if(clock_gettime(CLOCK_MONOTONIC, &now)) return -1;
    if(!after) idle_sample_start = now;

    int result = 0;
    for(size_t first = 0; first < idle_count;) {
        size_t end = first + 1;
        while(end < idle_count && idle_settings[end].cpu == idle_settings[first].cpu) end++;
        if(idle_sample_cpu(first, end, after)) {
            fprintf(stderr, "CPUIdle %s boundary failed on CPU%u\n",
                    after ? "end" : "start", idle_settings[first].cpu);
            result = -1;
            break;
        }
        first = end;
    }
    if(sched_setaffinity(0, sizeof(original), &original)) {
        perror("restore CPUIdle snapshot affinity");
        return -1;
    }
    if(result) return result;
    if(after) {
        fprintf(stderr, "IDLE_INTERVAL elapsed_us=%lld\n", idle_elapsed_us(idle_sample_start, now));
        for(size_t i = 0; i < idle_count; i++) {
            const struct idle_setting *s = &idle_settings[i];
            if(!strcmp(s->name, "C2"))
                fprintf(stderr, "IDLE_CPU_INTERVAL cpu=%u elapsed_us=%lld\n", s->cpu, idle_cpu_elapsed_us[s->cpu]);
            fprintf(stderr, "IDLE_DELTA cpu=%u state=%u name=%s disable=%lu usage=%lu time_us=%lu\n",
                    s->cpu, s->state, s->name, s->wanted, s->usage_delta, s->time_delta);
        }
    }
    return 0;
}

static int idle_restore(void) {
    if(!idle_changed) return 0;
    int errors = idle_driver_online() != 0;
    if(!errors) {
        for(size_t i = 0; i < idle_count; i++)
            if(idle_write(&idle_settings[i], idle_settings[i].original)) errors++;
    }
    fprintf(stderr, "IDLE_RESTORATION errors=%d\n", errors);
    return errors;
}

static void idle_save(FILE *f) {
    fprintf(f, "IDLE %s %zu\n", idle_mode, idle_count);
    for(size_t i = 0; i < idle_count; i++) {
        struct idle_setting *s = &idle_settings[i];
        fprintf(f, "%u %u %s %lu\n", s->cpu, s->state, s->name, s->original);
    }
}

static bool idle_load(FILE *f) {
    char tag[16], mode[16];
    size_t count;
    if(fscanf(f, "%15s %15s %zu", tag, mode, &count) != 3 || strcmp(tag, "IDLE") ||
       (strcmp(mode, "c2") && strcmp(mode, "shallow"))) return false;
    idle_mode = !strcmp(mode, "c2") ? "c2" : "shallow";
    if(idle_discover() || count != idle_count) return false;
    for(size_t i = 0; i < count; i++) {
        unsigned cpu, state;
        char name[32];
        unsigned long original;
        struct idle_setting *s = &idle_settings[i];
        if(fscanf(f, "%u %u %31s %lu", &cpu, &state, name, &original) != 4 ||
           cpu != s->cpu || state != s->state || strcmp(name, s->name) || original > 1) return false;
        s->original = original;
    }
    idle_changed = true;
    return true;
}
