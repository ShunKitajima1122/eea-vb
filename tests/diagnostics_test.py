#!/usr/bin/env python3
# Failure-diagnostics smoke test: fake task counter, real read-only sysfs, no frequency writes.
from pathlib import Path
import re
import struct
import subprocess
import tempfile
root=Path(__file__).resolve().parents[1]
code=r'''
#define _GNU_SOURCE
#include <fcntl.h>
#include <sched.h>
#include <unistd.h>
#include "portability.h"
int main(int argc,char **argv){
 if(argc!=2)return 2;
 int fd=open(argv[1],O_RDONLY);if(fd<0)return 3;
 if(dup2(fd,4)<0)return 4;
 if(fd!=4)close(fd);
 ftalat_failure_snapshot("test-fake-counter",(unsigned)sched_getcpu());return 0;
}
'''
with tempfile.TemporaryDirectory(prefix='ftalat-diagnostics-') as td:
 base=Path(td);source=base/'test.c';binary=base/'test';counter=base/'counter'
 source.write_text(code)
 subprocess.run(['gcc','-std=gnu11','-O2','-Wall','-Wextra','-Werror','-I'+str(root/'patched'),str(source),str(root/'patched/portability.c'),'-o',str(binary)],check=True)
 counter.write_bytes(struct.pack('=QQ',0,14000000))
 proc=subprocess.run([str(binary),str(counter)],text=True,capture_output=True,timeout=5)
 assert proc.returncode==0,proc.stderr
 assert 'DIAGNOSTIC_BEGIN' in proc.stderr and 'DIAGNOSTIC_END' in proc.stderr
 assert 'cycles=14000000' in proc.stderr and 'unscaled_counter=1' in proc.stderr
 assert float(re.search(r'window_wall_us=([0-9.]+)',proc.stderr)[1])>=5000
 counter.write_bytes(b'')
 proc=subprocess.run([str(binary),str(counter)],text=True,capture_output=True,timeout=5)
 assert proc.returncode==0 and 'DIAGNOSTIC_CYCLES unavailable' in proc.stderr
 print('PASS: real read-only failure snapshot, bounded probe with fake counter and unavailable-counter handling')
