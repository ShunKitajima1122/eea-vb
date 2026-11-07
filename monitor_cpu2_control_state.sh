#!/usr/bin/env bash
# Diagnostic only: CPU2 register reads; no frequency requests and no module loading.
set -euo pipefail
export LC_ALL=C
seconds=${1:-30}
[[ $# -le 1 && $seconds =~ ^[0-9]{1,3}$ ]] || { echo 'Usage: bash monitor_cpu2_control_state.sh [5..180 seconds]' >&2;exit 2; }
seconds=$((10#$seconds))
((seconds>=5 && seconds<=180)) || { echo 'Duration must be 5..180 seconds' >&2;exit 2; }
((EUID!=0)) || { echo 'Run as the experiment user; root is used only for register reads.' >&2;exit 2; }
[[ -c /dev/cpu/2/msr ]] || { echo 'CPU2 MSR device unavailable; no module was loaded.' >&2;exit 1; }
# First run sudo -v in this terminal. -n keeps a background monitor from prompting.
exec sudo -n -- /usr/bin/python3 -I -B - "$seconds" <<'PY'
import os,stat,sys,time
from pathlib import Path
seconds=int(sys.argv[1])
if not 5<=seconds<=180:
    sys.exit('Invalid duration')
cpu={}
for block in Path('/proc/cpuinfo').read_text().split('\n\n'):
    fields={k.strip():v.strip() for k,v in (line.split(':',1) for line in block.splitlines() if ':' in line)}
    if fields.get('processor')=='2':
        cpu=fields;break
if (cpu.get('vendor_id')!='AuthenticAMD' or cpu.get('cpu family')!='26'
        or cpu.get('model')!='2' or 'EPYC 9175F' not in cpu.get('model name','')):
    sys.exit('This monitor is scoped to AMD EPYC 9175F Family 1Ah Model 02h CPU2')
for path in ('/sys/devices/system/cpu/cpu2/topology/thread_siblings_list',
             '/sys/devices/system/cpu/cpufreq/policy2/related_cpus',
             '/sys/devices/system/cpu/cpufreq/policy2/affected_cpus',
             '/sys/devices/system/cpu/cpufreq/policy2/freqdomain_cpus'):
    if Path(path).read_text().strip()!='2':
        sys.exit('CPU2-only topology changed; review scope before monitoring')
controllers=os.sched_getaffinity(0)-{2}
if not controllers:
    sys.exit('No allowed controller CPU outside CPU2')
controller=min(controllers)
os.sched_setaffinity(0,{controller})
try:
    fd=os.open('/dev/cpu/2/msr',os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
except OSError as e:
    sys.exit(f'MSR open failed errno={e.errno}; no settings were changed')
regs=(('hwcr',0xc0010015),('pstate_control',0xc0010062),('pstate_status',0xc0010063),
      ('cppc_enable',0xc00102b1),('aperf',0xe8),('mperf',0xe7))
previous=None
def attribute(name):
    try:
        return Path('/sys/devices/system/cpu/cpufreq/policy2/'+name).read_text().strip().replace(',',';').replace('\n',' ')
    except OSError as e:
        return f'UNAVAILABLE_errno_{e.errno}'
try:
    if not stat.S_ISCHR(os.fstat(fd).st_mode):
        sys.exit('Not an MSR character device')
    print(f'# diagnostic_only=1 target_cpu=2 controller_cpu={controller} duration_seconds={seconds} interval_seconds=0.1')
    print('# APERF/MPERF frequency estimate assumes 4200000 kHz nominal reference; raw deltas retained')
    print('# Register reads are sequential and may interrupt CPU2; do not use this run for latency statistics')
    print('monotonic_ns,governor,requested_khz,policy_boost,hwcr_raw,cpb_dis_bit25,pstate_control_raw,pstate_command,pstate_status_raw,pstate_status_code,cppc_enable_raw,cppc_enable_bit0,aperf_delta,mperf_delta,aperf_mperf_ratio,nominal_based_khz',flush=True)
    ready=False
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        values={}
        for name,reg in regs:
            data=os.pread(fd,8,reg)
            if len(data)!=8:
                raise OSError(f'Short read at register 0x{reg:08x}')
            values[name]=int.from_bytes(data,'little')
        now=time.monotonic_ns()
        ad=md=ratio=estimate=''
        if previous is not None:
            ad=(values['aperf']-previous['aperf'])&((1<<64)-1)
            md=(values['mperf']-previous['mperf'])&((1<<64)-1)
            if md:
                ratio=f'{ad/md:.9f}'
                estimate=f'{4200000*ad/md:.0f}'
        previous=values
        print(','.join(map(str,(now,attribute('scaling_governor'),attribute('scaling_setspeed'),attribute('boost'),f'0x{values["hwcr"]:016x}',(values['hwcr']>>25)&1,
              f'0x{values["pstate_control"]:016x}',values['pstate_control']&7,
              f'0x{values["pstate_status"]:016x}',values['pstate_status']&7,
              f'0x{values["cppc_enable"]:016x}',values['cppc_enable']&1,ad,md,ratio,estimate))),flush=True)
        if not ready:
            print(f'READ_ONLY_MONITOR_READY cpu=2 controller_cpu={controller} duration_seconds={seconds}',file=sys.stderr,flush=True)
            ready=True
        remaining=deadline-time.monotonic()
        if remaining>0:
            time.sleep(min(0.1,remaining))
except (OSError,KeyboardInterrupt) as e:
    print(f'MSR_MONITOR_STOPPED {e}; reads only, no settings changed',file=sys.stderr,flush=True)
    sys.exit(1)
finally:
    os.close(fd)
print('READ_ONLY_MONITOR_FINISHED',file=sys.stderr,flush=True)
PY
