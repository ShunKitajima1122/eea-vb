#!/usr/bin/env python3
"""Developer-only root integration in disposable WSL/Linux, FAKE /tmp sysfs only."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

assert os.geteuid() == 0, 'Developer test requires root in disposable Linux/WSL'
root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='vb-privsep-test.hotplug-') as td:
    base = Path(td);base.chmod(0o755)
    state = base/'state';state.mkdir(mode=0o700)
    results = base/'results';results.mkdir();os.chown(results,65534,65534)
    sysroot = base/'sys';sysroot.mkdir()
    def write(path, text):
        path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text)
    write(sysroot/'online','0-15\n')
    write(sysroot/'cpufreq/boost','1\n')
    write(sysroot/'cpuidle/current_driver','acpi_idle\n')
    for cpu in range(16):
        policy=sysroot/f'cpufreq/policy{cpu}'
        for key,value in {'related_cpus':str(cpu),'affected_cpus':str(cpu),'freqdomain_cpus':str(cpu),
            'scaling_driver':'acpi-cpufreq','scaling_available_governors':'userspace schedutil performance',
            'scaling_available_frequencies':'1500000 2800000 4200000','scaling_min_freq':'1500000',
            'scaling_max_freq':'3000000','scaling_governor':'userspace' if cpu==2 else 'schedutil',
            'scaling_setspeed':'2800000','boost':'1'}.items():write(policy/key,value+'\n')
        write(sysroot/f'cpu{cpu}/online','1\n')
        write(sysroot/f'cpu{cpu}/topology/thread_siblings_list',str(cpu)+'\n')
        (sysroot/f'cpu{cpu}/cpufreq').symlink_to(policy)
        for index, name in enumerate(('POLL','C1','C2','C3')):
            idle=sysroot/f'cpu{cpu}/cpuidle/state{index}'
            for attr,value in {'name':name,'disable':str(int(index==2)),'time':'0','usage':'0'}.items():
                write(idle/attr,value+'\n')
    helper=base/'helper'
    subprocess.run(['gcc','-std=c11','-O2','-Wall','-Wextra','-Werror','-DVB_HELPER_TESTING',
                    str(root/'ftalat_hotplug_helper.c'),'-o',str(helper)],check=True)
    child=base/'child.py'
    child.write_text('''import os,sys,pathlib,time
root=pathlib.Path(sys.argv[1]);out=pathlib.Path(sys.argv[2]);mode=sys.argv[3];config=sys.argv[4]
assert os.getuid()==65534 and os.geteuid()==65534
assert (root/'online').read_text().strip()==('0,2' if config=='offline-background' else '0-15')
assert (root/'cpufreq/boost').read_text().strip()=='0'
for n in range(16):
    assert (root/f'cpu{n}/online').read_text().strip()==('1' if config!='offline-background' or n in (0,2) else '0')
    for index,original in ((1,0),(2,1),(3,0)):
        expected=original
        if config.startswith('idle-') and n not in (0,2) and index!=1:
            expected=int(index==3 or config=='idle-shallow')
        assert (root/f'cpu{n}/cpuidle/state{index}/disable').read_text().strip()==str(expected)
os.write(3,b'1500000');out.write_text(str(os.getpid()))
if mode=='hold':time.sleep(60)
sys.exit(3 if mode=='fail' else 0)
''')
    watcher=None;guardian=None;boost_initial='1'
    def start(mode='normal', config='offline-background'):
        global watcher,guardian
        watcher=subprocess.Popen(['setpriv','--reuid','65534','--regid','65534','--clear-groups','sleep','60'])
        for _ in range(100):
            if Path(f'/proc/{watcher.pid}').stat().st_uid==65534:break
            time.sleep(.01)
        command=[str(helper),'--test-sysfs',str(sysroot),'--test-state',str(state),'--cpu','2',
                 '--from-khz','1500000','--to-khz','2800000','--scope','all','--background-khz','1500000',
                 '--boost-off-all',f'--{config}','--watch-pid',str(watcher.pid),'--',
                 '/usr/bin/python3','-I',str(child),str(sysroot),str(results/'ready'),mode,config]
        guardian=subprocess.Popen(command,env=dict(os.environ,SUDO_UID='65534'),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        return guardian
    def done(proc):
        log=proc.communicate(timeout=15)[0]
        watcher.terminate();watcher.wait(timeout=5)
        return proc.returncode,log
    def ready(proc):
        for _ in range(500):
            if (results/'ready').exists():return
            if proc.poll() is not None:raise AssertionError(proc.communicate()[0])
            time.sleep(.01)
        raise AssertionError('child readiness timeout')
    def restored():
        assert (sysroot/'online').read_text().strip()=='0-15'
        assert (sysroot/'cpufreq/boost').read_text().strip()==boost_initial
        for cpu in range(16):
            policy=sysroot/f'cpufreq/policy{cpu}'
            assert (sysroot/f'cpu{cpu}/online').read_text().strip()=='1'
            assert (policy/'boost').read_text().strip()==boost_initial
            assert (policy/'scaling_min_freq').read_text().strip()=='1500000'
            assert (policy/'scaling_max_freq').read_text().strip()=='3000000'
            assert (policy/'scaling_governor').read_text().strip()==('userspace' if cpu==2 else 'schedutil')
            if cpu==2:assert (policy/'scaling_setspeed').read_text().strip()=='2800000'
            for index in range(4):
                assert (sysroot/f'cpu{cpu}/cpuidle/state{index}/disable').read_text().strip()==str(int(index==2))
        assert not list(state.glob('*.state'))
        (results/'ready').unlink(missing_ok=True)
    try:
        # Unsupported shared topology must be rejected before any writes.
        write(sysroot/'cpufreq/policy3/related_cpus','3,4\n')
        proc=start();code,log=done(proc)
        assert code!=0 and not (results/'ready').exists(),log
        restored();write(sysroot/'cpufreq/policy3/related_cpus','3\n')
        for mode in ('normal','fail'):
            proc=start(mode);code,log=done(proc)
            assert code==(3 if mode=='fail' else 0),log
            assert 'HOTPLUG_RESTORATION errors=0' in log
            restored()
        write(sysroot/'fail-offline-5','1')
        proc=start();code,log=done(proc)
        assert code!=0 and not (results/'ready').exists(),log
        restored();(sysroot/'fail-offline-5').unlink()
        for action in ('term','watcher','kill'):
            proc=start('hold');ready(proc);pid=proc.pid
            if action=='watcher':watcher.terminate();watcher.wait(timeout=5)
            else:proc.send_signal(signal.SIGKILL if action=='kill' else signal.SIGTERM)
            code,log=done(proc);assert code!=0,log
            if action=='kill':
                assert (state/f'vb-cpufreq-{pid}.state').read_text().startswith('VBSTATE3 ')
                recovery_path=state/f'vb-cpufreq-{pid}.state'
                original=recovery_path.read_text()
                recovery_path.write_text(original.replace('HOTPLUG 0-15','HOTPLUG 0,2'))
                malformed=subprocess.run([str(helper),'--test-sysfs',str(sysroot),'--test-state',str(state),'--recover',str(pid)],capture_output=True,text=True)
                assert malformed.returncode!=0 and (sysroot/'online').read_text().strip()=='0,2'
                recovery_path.write_text(original)
                recover=subprocess.run([str(helper),'--test-sysfs',str(sysroot),'--test-state',str(state),'--recover',str(pid)],capture_output=True,text=True)
                assert recover.returncode==0,recover.stderr
            restored()
        # Failed re-online must retain the recovery file and refuse success.
        proc=start('hold');ready(proc);pid=proc.pid
        write(sysroot/'fail-online-5','1');proc.terminate();code,log=done(proc)
        assert code!=0 and (state/f'vb-cpufreq-{pid}.state').exists(),log
        (sysroot/'fail-online-5').unlink()
        recover=subprocess.run([str(helper),'--test-sysfs',str(sysroot),'--test-state',str(state),'--recover',str(pid)],capture_output=True,text=True)
        assert recover.returncode==0,recover.stderr
        restored()
        for config in ('idle-shallow','idle-c2'):
            proc=start(config=config);code,log=done(proc)
            assert code==0 and 'IDLE_RESTORATION errors=0' in log,log
            assert sum('name=C2' in line for line in log.splitlines() if line.startswith('IDLE_DELTA '))==14
            assert sum(line.startswith('IDLE_CPU_INTERVAL ') for line in log.splitlines())==14
            restored()
        proc=start('hold','idle-c2');ready(proc)
        proc.terminate();code,log=done(proc)
        assert code!=0 and 'IDLE_RESTORATION errors=0' in log,log
        restored()
        proc=start('hold','idle-c2');ready(proc);pid=proc.pid
        proc.kill();done(proc)
        assert (state/f'vb-cpufreq-{pid}.state').read_text().startswith('VBSTATE4 ')
        recover=subprocess.run([str(helper),'--test-sysfs',str(sysroot),'--test-state',str(state),'--recover',str(pid)],capture_output=True,text=True)
        assert recover.returncode==0,recover.stderr
        restored()
        boost_initial='0'
        write(sysroot/'cpufreq/boost','0\n')
        for cpu in range(16):write(sysroot/f'cpufreq/policy{cpu}/boost','0\n')
        proc=start();code,log=done(proc)
        assert code==0 and 'BOOST_GLOBAL_WRITE value=1' not in log,log
        restored()
    finally:
        if guardian and guardian.poll() is None:guardian.kill();guardian.wait()
        if watcher and watcher.poll() is None:watcher.terminate();watcher.wait()
print('PASS: fake hotplug and CPUIdle apply/restore, TERM, SIGKILL recovery, and hotplug failure retention')
