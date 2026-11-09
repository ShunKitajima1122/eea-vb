#!/usr/bin/env python3
"""Validate and analyze RDPRU windows; values are window averages, not PLL state."""
import csv
from collections import Counter
import json
import math
from pathlib import Path
import statistics

FIELDS = ('phase,trial,requested_khz,index,request_begin_ns,request_end_ns,a_before_ns,a_after_ns,'
          'b_before_ns,b_after_ns,a_thread_ns,b_thread_ns,a_aperf,b_aperf,a_mperf,b_mperf').split(',')
NOMINAL_KHZ = 4200000


def point(row, prefix):
    return tuple(row[prefix+'_'+name] for name in ('before_ns', 'after_ns', 'thread_ns', 'aperf', 'mperf'))


def estimate(row, window_us):
    a, b = point(row, 'a'), point(row, 'b')
    if not 0 < a[0] <= a[1] < b[0] <= b[1] or b[2] < a[2]:
        raise ValueError('invalid counter read timestamps')
    begin, end = (a[0]+a[1])/2, (b[0]+b[1])/2
    wall = end-begin
    da, dm = b[3]-a[3], b[4]-a[4]
    fraction = (b[2]-a[2])/wall
    frequency = NOMINAL_KHZ*da/dm if da > 0 and dm > 0 else None
    reasons = []
    if frequency is None or frequency > NOMINAL_KHZ*2:
        reasons.append('counter_zero_reset_or_implausible')
    if not .90 <= fraction <= 1.05:
        reasons.append('thread_cpu_fraction')
    if not window_us*1000*.8 <= wall <= window_us*1000*1.5:
        reasons.append('window_width')
    if max(a[1]-a[0], b[1]-b[0]) > wall*.1:
        reasons.append('counter_read_overhead')
    return dict(begin_ns=begin, end_ns=end, wall_ns=wall, aperf_delta=da, mperf_delta=dm,
                thread_cpu_fraction=fraction, effective_khz=frequency, valid=int(not reasons),
                invalid_reason='|'.join(reasons))


def write_csv(path, rows):
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)


def analyze(folder, start, target, window_us, trial_count, post_ms, tolerance_pct, hold_us):
    folder = Path(folder)
    (folder/'analysis-status.txt').write_text('state=failed\nmethod=frequency_response_v1\n')
    if (start not in (1500000, 2800000) or target not in (1500000, 2800000) or
            not 25 <= window_us <= 1000 or not 1 <= trial_count <= 50 or not 10 <= post_ms <= 200 or
            not .5 <= tolerance_pct <= 5 or not 1000 <= hold_us <= 10000):
        raise ValueError('unsupported response analysis parameters')
    pre_n = math.ceil(5000/window_us);post_n = math.ceil(post_ms*1000/window_us)
    with (folder/'windows.csv').open() as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != FIELDS:
            raise ValueError('unexpected RDPRU CSV schema')
        raw = list(reader)
    if len(raw) != 60+trial_count*(pre_n+post_n):
        raise ValueError('incomplete or extra RDPRU rows')
    rows = []
    for row in raw:
        if None in row or None in row.values():
            raise ValueError('incomplete RDPRU CSV row')
        rows.append({k: v if k == 'phase' else int(v) for k, v in row.items()})
        if any(v < 0 or v > 2**64-1 for k, v in rows[-1].items() if k not in ('phase', 'trial')):
            raise ValueError('negative/out-of-range unsigned record value')
    cursor = 0;previous = 0;wave = []
    def group(phase, trial, khz, count, us):
        nonlocal cursor, previous
        result = []
        last_point = None
        for index in range(count):
            r = rows[cursor];cursor += 1
            if (r['phase'], r['trial'], r['requested_khz'], r['index']) != (phase, trial, khz, index):
                raise ValueError('missing, duplicated or reordered phase/window')
            if r['a_before_ns'] <= previous:
                # Adjacent windows reuse exactly the same endpoint.
                if index == 0 or r['a_before_ns'] != previous:
                    raise ValueError('nonmonotonic acquisition')
            if last_point is not None and point(r, 'a') != last_point:
                raise ValueError('discontinuous window endpoints')
            previous = r['b_before_ns'];last_point = point(r, 'b')
            e = estimate(r, us)
            result.append((r, e))
            wave.append(dict(phase=phase, trial=trial, requested_khz=khz, index=index,
                             request_begin_ns=r['request_begin_ns'], request_end_ns=r['request_end_ns'], **e))
        return result
    references = {}
    calibration_report = {}
    for khz in (1500000, 2800000):
        cal = group('calibration', -1, khz, 30, 1000)
        if any(r['request_begin_ns'] or r['request_end_ns'] for r, _ in cal):
            raise ValueError('invalid calibration request timestamps')
        values = [e['effective_khz'] for _, e in cal if e['valid'] and abs(e['effective_khz']/khz-1) <= .05]
        if len(values) < 27:
            raise ValueError(f'fixed-frequency gate failed at {khz}: {len(values)}/30')
        # Out-of-band values remain in windows/waveform. This median reference
        # uses valid windows within the declared nominal +/-5% gate only.
        references[khz] = statistics.median(values)
        calibration_report[khz] = dict(accepted=len(values), median_khz=references[khz],
                                       min_khz=min(values), max_khz=max(values))
    def in_band(e, khz):
        return bool(e['valid'] and abs(e['effective_khz']/references[khz]-1) <= tolerance_pct/100)
    trials = []
    for trial in range(trial_count):
        baseline = group('baseline', trial, start, pre_n, window_us)
        post = group('post', trial, target, post_n, window_us)
        request_begin, request_end = post[0][0]['request_begin_ns'], post[0][0]['request_end_ns']
        if not 0 < request_begin <= request_end:
            raise ValueError('invalid request timestamps')
        for r, e in baseline+post:
            if (r['request_begin_ns'], r['request_end_ns']) != (request_begin, request_end):
                raise ValueError('inconsistent request timestamps')
        if baseline[-1][0]['b_after_ns'] > request_begin or post[0][0]['a_before_ns'] < request_end:
            raise ValueError('request overlaps baseline or post window')
        pre_matches = [in_band(e, start) for _, e in baseline]
        baseline_ok = sum(pre_matches) >= math.ceil(pre_n*.9) and all(pre_matches[-math.ceil(1000/window_us):])
        first = None;stable = None;run_begin = None
        for _, e in post:
            if in_band(e, target):
                if first is None:
                    first = e
                if run_begin is None:
                    run_begin = e['begin_ns']
                if stable is None and e['end_ns']-run_begin >= hold_us*1000:
                    stable = (run_begin, e['end_ns'])
            else:
                run_begin = None
        tail = [e for _, e in post if e['end_ns'] >= post[-1][1]['end_ns']-5000000]
        post_valid = sum(e['valid'] for _, e in post)
        trials.append(dict(trial=trial, baseline_ok=int(baseline_ok), post_quality_ok=int(post_valid >= math.ceil(post_n*.9)), baseline_matching=sum(pre_matches),
                           baseline_windows=pre_n, request_duration_us=(request_end-request_begin)/1000,
                           first_window_begin_us=(first['begin_ns']-request_end)/1000 if first else '',
                           first_window_end_us=(first['end_ns']-request_end)/1000 if first else '',
                           first_window_end_from_request_begin_us=(first['end_ns']-request_begin)/1000 if first else '',
                           sustained_run_begin_us=(stable[0]-request_end)/1000 if stable else '',
                           sustained_confirmation_us=(stable[1]-request_end)/1000 if stable else '',
                           observed_post_end_us=(post[-1][1]['end_ns']-request_end)/1000,
                           post_valid=post_valid, post_windows=post_n,
                           post_matching=sum(in_band(e, target) for _, e in post),
                           final_5ms_matching=sum(in_band(e, target) for e in tail), final_5ms_windows=len(tail)))
    write_csv(folder/'waveform.csv', wave)
    write_csv(folder/'response-trials.csv', trials)
    summary = []
    for field in ('first_window_end_us', 'sustained_confirmation_us'):
        values = [r[field] for r in trials if r['baseline_ok'] and r['post_quality_ok'] and r[field] != '']
        usable = sum(bool(r['baseline_ok'] and r['post_quality_ok']) for r in trials)
        summary.append(dict(metric=field, completed_trials=trial_count, baseline_usable=sum(r['baseline_ok'] for r in trials), usable_trials=usable,
                            observed=len(values), not_observed_in_window=usable-len(values),
                            baseline_unusable=sum(not r['baseline_ok'] for r in trials),
                            post_quality_unusable=sum(not r['post_quality_ok'] for r in trials),
                            min_us=min(values) if values else '',
                            median_us=statistics.median(values) if values else '', mean_us=statistics.mean(values) if values else '',
                            max_us=max(values) if values else ''))
    write_csv(folder/'response-summary.csv', summary)
    (folder/'calibration.json').write_text(json.dumps(calibration_report, indent=2)+'\n')
    quality = dict(total_windows=len(wave), invalid_windows=sum(not e['valid'] for e in wave),
                   invalid_reason_counts=dict(Counter(reason for e in wave for reason in e['invalid_reason'].split('|') if reason)))
    for key, values in [('read_pair_ns', [r[p+'_after_ns']-r[p+'_before_ns'] for r in rows for p in ('a', 'b')]),
                        ('post_window_ns', [e['wall_ns'] for e in wave if e['phase'] == 'post'])]:
        quality[key] = dict(min=min(values), median=statistics.median(values), max=max(values))
    (folder/'quality.json').write_text(json.dumps(quality, indent=2)+'\n')
    (folder/'analysis-status.txt').write_text('state=complete\nmethod=frequency_response_v1\npaper_equivalent=0\nphysical_pll_latency_validated=0\n')
    return summary
