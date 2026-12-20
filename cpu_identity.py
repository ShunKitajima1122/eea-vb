#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Match the selected logical CPU against recorded CPU signatures on Linux."""
import argparse
import json
import re
from pathlib import Path

MODELS = {
    'epyc7373x': ('AuthenticAMD', 25, 1, r'AMD EPYC 7373X'),
    'epyc7443p': ('AuthenticAMD', 25, 1, r'AMD EPYC 7443P'),
    'epyc9124': ('AuthenticAMD', 25, 17, r'AMD EPYC 9124'),
    'epyc9175f': ('AuthenticAMD', 26, 2, r'AMD EPYC 9175F'),
    'e2136': ('GenuineIntel', 6, 158, r'Intel\(R\) Xeon\(R\) E-2136'),
    'i56200u': ('GenuineIntel', 6, 78, r'Intel\(R\) Core\(TM\) i5-6200U'),
    'gold6326': ('GenuineIntel', 6, 106, r'Intel\(R\) Xeon\(R\) Gold 6326'),
}
PROFILES = {'intel-response': ('e2136', 'gold6326', 'i56200u'),
            'intel-periodic': ('e2136', 'gold6326'), **{k: (k,) for k in MODELS}}


def identify(cpu, profile, text=None):
    if text is None:
        text = Path('/proc/cpuinfo').read_text()
    rows = []
    for block in re.split(r'\n\s*\n', text.strip()):
        fields = {k.strip(): v.strip() for k, sep, v in
                  (line.partition(':') for line in block.splitlines()) if sep}
        if fields.get('processor') == str(cpu):
            rows.append(fields)
    if len(rows) != 1:
        raise ValueError(f'CPU{cpu}: missing or duplicate processor record')
    fields = rows[0]
    name = ' '.join(fields.get('model name', '').split())
    vendor = fields.get('vendor_id')
    signature = (vendor, int(fields.get('cpu family', '-1')), int(fields.get('model', '-1')))
    if not name or vendor not in ('AuthenticAMD', 'GenuineIntel') or min(signature[1:]) < 0:
        raise ValueError(f'CPU{cpu}: missing/unsupported CPU signature')
    # Choose by brand first so a known EPYC with a conflicting signature
    # cannot silently switch to the generic calibration.
    auto = profile == 'amd-auto'
    if auto:
        profile = next((key for key, spec in MODELS.items()
                        if spec[0] == 'AuthenticAMD' and re.match(spec[3]+r'(?:\s|$)', name)),
                       'amd-acpi')
    # The portable V-B runner also supports unlisted x86 models.
    if profile == 'amd-acpi':
        flags = set(fields.get('flags', '').split())
        if vendor != 'AuthenticAMD' or not {'lm', 'constant_tsc', 'nonstop_tsc', 'rdtscp', 'msr'} <= flags:
            raise ValueError('AMD x86-64 with invariant TSC, RDTSCP and MSR required')
    elif profile != 'x86' and not any(signature == MODELS[key][:3] and
            re.match(MODELS[key][3]+r'(?:\s|$)', name) for key in PROFILES[profile]):
        raise ValueError(f'CPU{cpu}: {signature} {name} does not match {profile}')
    info = dict(vendor=vendor, family=signature[1], model=signature[2],
                stepping=fields.get('stepping'), brand=name)
    if auto:
        info['profile'] = profile
    return info


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', choices=['x86', 'amd-auto', 'amd-acpi', *PROFILES])
    parser.add_argument('cpu', type=int)
    parser.add_argument('--slug', action='store_true')
    args = parser.parse_args()
    try:
        info = identify(args.cpu, args.profile)
        if args.profile == 'amd-auto' and (not args.slug or info['profile'] != 'amd-acpi'):
            print(info['profile'])
        elif args.slug:
            brand = re.sub(r'\s+(?:\d+-Core Processor|with Radeon.*)$', '', info['brand'])
            slug = re.sub('[^a-z0-9]', '', re.sub('^AMD ', '', brand).lower())
            print(slug[:48] or f"amd{info['family']}m{info['model']}")
        else:
            print(json.dumps(info, sort_keys=True))
    except (ValueError, OSError) as error:
        parser.error(str(error))
