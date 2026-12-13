import csv, math, sys
from collections import Counter

with open(sys.argv[1]) as stream:
    rows = list(csv.DictReader(stream))
if len(rows) != 8192 or len({r['cpu'] for r in rows}) != 1:
    raise SystemExit('invalid capture')
for name in ('RDTSC', 'RDTSCP'):
    group = [r for r in rows if r['instruction'] == name]
    if [(int(r['index']), int(r['nops'])) for r in group] != [(i, i % 64) for i in range(4096)]:
        raise SystemExit('incomplete instruction sweep')
    values = [int(r['tsc']) for r in group]
    delta = [b-a for a, b in zip(values, values[1:])]
    if min(delta) < 0 or max(delta) == 0:
        raise SystemExit('invalid timestamps')
    print(name, 'n=', len(values), 'absolute_mod42=', dict(Counter(t % 42 for t in values)),
          'delta_gcd=', math.gcd(*delta), 'delta_mod42_nonzero=', sum(d % 42 != 0 for d in delta),
          'min_positive_delta=', min(d for d in delta if d > 0), 'delta_42_count=', delta.count(42),
          'zero_deltas=', delta.count(0), 'most_common=', Counter(delta).most_common(5))
