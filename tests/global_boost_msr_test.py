#!/usr/bin/env python3
import contextlib
import csv
import importlib.util
import io
from pathlib import Path

path = Path(__file__).resolve().parents[1] / 'check_global_boost_msr.py'
spec = importlib.util.spec_from_file_location('msr_check_test', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def fixture(wrong=False, disabled=True, missing=False, wrong_state=False):
    msr, static = io.StringIO(), io.StringIO()
    writer, steady = csv.writer(msr), csv.writer(static)
    writer.writerow(('monotonic_ns', 'governor', 'requested_khz', 'policy_boost', 'cpb_dis_bit25',
                     'mperf_delta', 'nominal_based_khz', 'pstate_command', 'pstate_status_code'))
    steady.writerow(('stage', 'window', 'requested_khz', 'accepted', 'window_start_ns', 'window_end_ns', 'background_ok'))
    for i, target in enumerate((2800000, 1500000, 2800000)):
        for j in range(10):
            start = i * 4_000_000_000 + 1_000_000_000 + j * 300_000_000
            steady.writerow((i + 1, j, target, 1, start, start + 300_000_000, 1))
    for i in range(201):
        target = 2800000 if i < 40 or i >= 80 else 1500000
        state = 1 if target == 2800000 else 2
        # Same labels after restoration, but low activity and wrong frequency.
        # These must not contaminate the last measured workload stage.
        after = i > 120
        writer.writerow((i * 100_000_000, 'userspace', target, 0, int(disabled),
                         '' if missing else (100000 if after else 420000000),
                         5030000 if wrong else (1800000 if after else target),
                         state, 0 if wrong_state else state))
    return msr.getvalue().splitlines(), static.getvalue().splitlines()


with contextlib.redirect_stdout(io.StringIO()):
    module.check(*fixture())
    bad = [fixture(wrong=True), fixture(disabled=False), fixture(missing=True), fixture(wrong_state=True)]
    msr, static = fixture()
    bad.extend([(msr[:30], static), ([], static), (msr, static[:-1]),
                ([msr[0], msr[1], msr[1], *msr[2:]], static)])
    for inputs in bad:
        try:
            module.check(*inputs)
        except (ValueError, KeyError):
            pass
        else:
            raise AssertionError('Invalid/incomplete data passed')
print('PASS: MSR gate uses workload timestamps; ignores restored idle samples; rejects wrong frequency/P-state, missing counters/stages and duplicate timestamps')
