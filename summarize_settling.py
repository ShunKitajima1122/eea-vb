#!/usr/bin/env python3
"""Validate companion output and describe observations, without approving latency."""
import csv
import math
import statistics
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path


def overlap(a, b):
    return not (int(a['ci_high']) < int(b['ci_low']) or int(a['ci_low']) > int(b['ci_high']))


def validate_calibration(rows, path):
    with Path(path).open(encoding='utf-8-sig') as stream:
        raw = list(csv.DictReader(line for line in stream if not line.startswith('#')))
    if len(raw) != 40000 or any(None in r or len(r) != 5 or any(v is None for v in r.values()) for r in raw):
        raise ValueError('v8 requires exactly 40000 complete calibration samples')
    groups = defaultdict(list)
    for r in raw:
        groups[(r['reference_kind'], int(r['requested_khz']))].append(r)
    if set(groups) != {(kind, khz) for kind in ('reference', 'startup-reference') for khz in (1500000, 2800000)}:
        raise ValueError('missing or unexpected raw calibration groups')
    z = struct.unpack('f', struct.pack('f', 1.96))[0]

    def check(row, values):
        mean, sd = statistics.mean(values), statistics.stdev(values)
        low = max(0, math.floor(mean-z*sd/math.sqrt(len(values))))
        high = max(0, math.ceil(mean+z*sd/math.sqrt(len(values))))
        if (not math.isclose(float(row['mean_ticks']), mean, rel_tol=0, abs_tol=0.00001)
                or not math.isclose(float(row['sd_ticks']), sd, rel_tol=0, abs_tol=0.00005)
                or int(row['ci_low']) != low or int(row['ci_high']) != high
                or int(row['first_ticks']) != values[0]):
            raise ValueError('calibration raw samples disagree with recorded mean/SD/CI/first sample')

    result = {}
    for (kind, khz), group in groups.items():
        group.sort(key=lambda r: int(r['sample_index']))
        if [int(r['sample_index']) for r in group] != list(range(10000)):
            raise ValueError('duplicate or missing calibration sample index')
        values = []
        for i, r in enumerate(group):
            if int(r['block_index']) != (-1 if kind == 'startup-reference' else i//100):
                raise ValueError('raw calibration block index mismatch')
            value = int(r['ticks'])
            if value <= 0:
                raise ValueError('nonpositive calibration sample')
            values.append(value)
        ref = next(r for r in rows if r['kind'] == kind and int(r['requested_khz']) == khz)
        check(ref, values)
        if kind == 'reference':
            for row in rows:
                if row['kind'] == 'calibration-block' and int(row['requested_khz']) == khz:
                    start = int(row['trial'])*100
                    check(row, values[start:start+100])
        ordered = sorted(values)
        q1, q3 = ordered[2500], ordered[7500]
        result[(kind, khz)] = (statistics.median(values), q1, q3, max(values),
                              sum(v > q3+1.5*(q3-q1) for v in values))
    return result


def summarize(path, calibration_path=None):
    with Path(path).open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(line for line in stream if not line.startswith("#")))
    if not rows or any(None in r or len(r) != 24 or any(v is None for v in r.values()) for r in rows):
        raise ValueError("absent or malformed 24-column diagnostic rows")
    v8 = any(r['kind'] in ('startup-reference', 'calibration-block') for r in rows)
    kinds = {"reference", "control", "control-frequency", "baseline", "target-validation",
             "return-validation", "return-checkpoint", "return-frequency", 'startup-reference', 'calibration-block'}
    for row in rows:
        if row["kind"] not in kinds:
            raise ValueError("incomplete detection or unknown row kind")
        for key, value in row.items():
            if key != "kind" and not math.isfinite(float(value)):
                raise ValueError("nonfinite diagnostic value")
        if int(row["ci_overlap"]) not in (-1, 0, 1):
            raise ValueError("invalid CI match marker")
        if row['requested_khz'] not in ('1500000','2800000'):
            raise ValueError('unexpected requested frequency')
    refs = [r for r in rows if r["kind"] == "reference"]
    if len(refs) != 2 or {r["requested_khz"] for r in refs} != {"1500000", "2800000"}:
        raise ValueError("two frequency references required")
    for r in refs:
        if int(r["sample_count"]) != 10000 or not 0 < int(r["ci_low"]) <= int(r["ci_high"]):
            raise ValueError("invalid reference CI")
    a, b = sorted(refs, key=lambda r: int(r["ci_low"]))
    if int(a["ci_high"]) >= int(b["ci_low"]):
        raise ValueError("reference CIs overlap")
    controls = [r for r in rows if r["kind"] == "control"]
    returns = [r for r in rows if r["kind"] == "return-validation"]
    if not controls and not returns:
        raise ValueError("no completed control or settling phase")
    if len(rows) != 2 + (202 if v8 else 0) + (62 if controls else 0) + (90 if returns else 0):
        raise ValueError("incomplete or extra diagnostic rows")
    for r in rows:
        if r["kind"] in {"control", "baseline", "target-validation", "return-validation", "return-checkpoint"}:
            if int(r["sample_count"]) != 100 or int(r["ci_overlap"]) not in (0, 1):
                raise ValueError("invalid validation block")
            ref = next(x for x in refs if x['requested_khz'] == r['requested_khz'])
            if (r['ref_low'], r['ref_high']) != (ref['ci_low'], ref['ci_high']) or int(r['ci_overlap']) != int(overlap(r, ref)):
                raise ValueError('recorded comparison does not match calibration')
    if controls:
        if len(controls) != 60 or Counter(r["requested_khz"] for r in controls) != {"1500000": 30, "2800000": 30}:
            raise ValueError("incomplete fixed-frequency control phase")
        for khz in ("2800000", "1500000"):
            selected = [r for r in controls if r["requested_khz"] == khz]
            if {int(r["trial"]) for r in selected} != set(range(30)):
                raise ValueError("duplicate or missing control blocks")
    if returns:
        if len(returns) != 10 or {int(r["trial"]) for r in returns} != set(range(10)):
            raise ValueError("incomplete or duplicate settling trials")
        for trial in range(10):
            selected = [r for r in rows if int(r["trial"]) == trial]
            for kind in ("baseline", "target-validation", "return-validation", "return-frequency"):
                if sum(r["kind"] == kind for r in selected) != 1:
                    raise ValueError("missing or duplicate settling phase")
            checkpoints = [r for r in selected if r["kind"] == "return-checkpoint"]
            if len(checkpoints) != 5 or {int(r["checkpoint_us"]) for r in checkpoints} != {100, 500, 1000, 5000, 10000}:
                raise ValueError("missing or duplicate return checkpoints")
            for r in checkpoints:
                if int(r["block_start_ns"]) < int(r["detection_ns"]) + int(r["checkpoint_us"]) * 1000:
                    raise ValueError("checkpoint executed too early")
    probes = [r for r in rows if r["kind"].endswith("-frequency")]
    if len(probes) != (2 if controls else 0) + (10 if returns else 0):
        raise ValueError("missing independent 5-ms cycles probe")
    for r in probes:
        if (r["cycles_valid"] != "1" or int(r["cycles"]) <= 0 or int(r["wall_ns"]) < 5000000
                or not 0.90 <= float(r["thread_cpu_fraction"]) <= 1.05):
            raise ValueError("5-ms cycles probe invalid or insufficient CPU time; inspect raw CSV")
    raw_stats = {}
    if v8:
        startup = [r for r in rows if r['kind'] == 'startup-reference']
        if len(startup) != 2 or {r['requested_khz'] for r in startup} != {'1500000','2800000'}:
            raise ValueError('missing or duplicate startup reference')
        if any(int(r['sample_count']) != 10000 for r in startup):
            raise ValueError('invalid startup reference sample count')
        for khz in ('2800000','1500000'):
            blocks = [r for r in rows if r['kind'] == 'calibration-block' and r['requested_khz'] == khz]
            if len(blocks) != 100 or {int(r['trial']) for r in blocks} != set(range(100)):
                raise ValueError('missing or duplicate matched calibration blocks')
            if any(int(r['sample_count']) != 100 or int(r['ci_overlap']) != -1 for r in blocks):
                raise ValueError('invalid matched calibration block')
        if calibration_path is None:
            raise ValueError('v8 requires calibration-samples.csv as second argument')
        raw_stats = validate_calibration(rows, calibration_path)
    elif calibration_path is not None:
        raise ValueError('raw calibration input was provided for a v7 report')
    print(f"diagnostic_only=1 latency_validated=0 version={8 if v8 else 7}")
    print('CI overlap is not proof of equal performance; noisy wide intervals can overlap.')
    for khz in ("2800000", "1500000"):
        selected = [r for r in controls if r["requested_khz"] == khz]
        ref = next(r for r in refs if r['requested_khz'] == khz)
        old = next((r for r in rows if r['kind'] == 'startup-reference' and r['requested_khz'] == khz), ref)
        if v8:
            print(f"REFERENCE khz={khz} startup_mean={old['mean_ticks']} matched_mean={ref['mean_ticks']} matched_ci=[{ref['ci_low']},{ref['ci_high']}]")
        if selected:
            print(f"CONTROL khz={khz} reference_CI_matching={sum(overlap(r, ref) for r in selected)}/30 "
                  f"startup_CI_matching={sum(overlap(r, old) for r in selected)}/30 "
                  f"block_mean_median={statistics.median(float(r['mean_ticks']) for r in selected):.6f} "
                  f"block_sd_median={statistics.median(float(r['sd_ticks']) for r in selected):.6f}")
            match_sds = [float(r['sd_ticks']) for r in selected if overlap(r, ref)]
            if match_sds:
                print(f'CONTROL_MATCH_SD khz={khz} range=[{min(match_sds):.6f},{max(match_sds):.6f}]')
    for (kind, khz), (median, q1, q3, maximum, high_count) in sorted(raw_stats.items()):
        print(f'CALIBRATION_RAW kind={kind} khz={khz} n=10000 median={median:.6f} q1={q1} q3={q3} '
              f'max={maximum} above_q3_plus_1_5iqr={high_count} removed_samples=0')
    if returns:
        for offset in (0, 100, 500, 1000, 5000, 10000):
            selected = returns if offset == 0 else [r for r in rows if r["kind"] == "return-checkpoint" and int(r["checkpoint_us"]) == offset]
            actual = [(int(r["block_start_ns"]) - int(r["detection_ns"])) / 1000 for r in selected]
            baseline_matches = sum(overlap(r, next(b for b in rows if b['kind'] == 'baseline' and b['trial'] == r['trial'])) for r in selected)
            print(f"RETURN earliest_offset_us={offset} reference_CI_matching={sum(int(r['ci_overlap']) for r in selected)}/10 "
                  f"baseline_CI_matching={baseline_matches}/10 "
                  f"block_mean_median={statistics.median(float(r['mean_ticks']) for r in selected):.6f} "
                  f"actual_offset_us=[{min(actual):.3f},{max(actual):.3f}]")
    for kind in ("control-frequency", "return-frequency"):
        for khz in ("2800000", "1500000"):
            selected = [float(r["thread_cpu_khz"]) for r in probes if r["kind"] == kind and r["requested_khz"] == khz]
            if selected:
                print(f"CYCLES kind={kind} requested_khz={khz} estimated_khz=[{min(selected):.0f},{max(selected):.0f}] unscaled_counter=1")
    print("Compare return performance to BOTH calibration and each trial's baseline; no calibration samples are removed.")
    print("No latency result is accepted or unlocked by this report. Normal ftalat is unchanged.")


if __name__ == "__main__":
    try:
        if len(sys.argv) not in (2, 3):
            raise ValueError("Usage: summarize_settling.py probe.csv [calibration-samples.csv]")
        summarize(*sys.argv[1:])
    except (OSError, ValueError, KeyError, OverflowError, statistics.StatisticsError) as exc:
        print(f"DIAGNOSTIC_REPORT_ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
