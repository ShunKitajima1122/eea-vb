#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the axes and counts used to render AMD latency plots."""
from pathlib import Path
import runpy
import tempfile

root = Path(__file__).resolve().parents[1]
sweep = runpy.run_path(str(root/'grid_sweep.py'))
plot = sweep['plot']
plt, np = plot['plot_modules']()
save = plot['save_figure']
charts = {}


def inspect(fig, folder, stem, plt):
    ax = fig.axes[0]
    if stem in ('grid-histogram', 'difference-latency'):
        assert ax.axison and ax.get_xlim()[0] == ax.get_ylim()[0] == 0
        charts[stem] = ax
    save(fig, folder, stem, plt)
    assert ax.get_xlabel() and '(' in ax.get_ylabel()
    assert ax.yaxis.label.get_rotation() == 90
    assert ax.yaxis.label.get_horizontalalignment() == 'center'
    assert ax.yaxis.get_label_position() == 'left'


plot['save_figure'] = inspect
with tempfile.TemporaryDirectory() as directory:
    dest = Path(directory)
    times = [0.001, 24.999, 25, 49.999, 50, 40000]
    edges, peak = sweep['histogram_limits']([times, [25]*5, []], np)
    assert (edges[0], edges[-1], peak) == (0, 40025, 5)
    assert (np.diff(edges) == 25).all()
    trials = [dict(trial=i, accepted=1, arrival_us=t, reason='ok') for i,t in enumerate(times)]
    for shared in (None, (edges, peak)):
        summary = sweep['condition'](dest, 1400000, 2200000, trials, plt, np, latency=True, hist=shared)
        ax = charts['grid-histogram']
        bars = ax.patches
        assert [p.get_height() for p in bars] == [2, 2, 1, 1]
        np.testing.assert_allclose([p.get_width() for p in bars], .025)
        np.testing.assert_allclose([p.get_x() for p in bars], [0, .025, .05, 40])
        assert ax.get_xlim()[1] == 40.025
    assert ax.get_ylim()[1] == 5.5
    sweep['relationship'](dest, [summary, dict(summary, direction='down')], plt, np)
    for stem in ('grid-histogram', 'difference-latency'):
        for ext in ('.svg', '.png'):
            assert (dest/(stem+ext)).stat().st_size > 0
    rejected = [dict(trial=0, accepted=0, arrival_us='', reason='timeout')]
    empty = sweep['condition'](dest, 1400000, 2200000, rejected, plt, np, latency=True)
    sweep['relationship'](dest, [empty], plt, np)
print('PASS: zero origins and fixed 25 us bins including edges, long tails and empty samples')
