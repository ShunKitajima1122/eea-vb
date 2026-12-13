#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Plot V-B latency histograms from an existing converted.csv."""

import argparse
import csv
import math
from pathlib import Path


FILTERS = {
    "raw_valid": "raw_valid",
    "author_shift_minus_1": "author_filter",
    "paper_invalid_and_next": "paper_next_filter",
}


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be finite and positive")
    return number


def read_samples(path, filter_name, metric):
    samples = []
    total = 0
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        required = {"trial", "raw_valid", FILTERS[filter_name], metric}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("input must be converted.csv with trial, metric and filter columns")
        for row in reader:
            total += 1
            flag = row[FILTERS[filter_name]]
            if flag not in ("0", "1") or row["raw_valid"] not in ("0", "1"):
                raise ValueError(f"invalid filter flag at row {total}")
            if flag == "1":
                value = float(row[metric])
                if row["raw_valid"] != "1" or not math.isfinite(value) or value <= 0:
                    raise ValueError(f"invalid accepted latency at row {total}")
                samples.append(value)
    if not samples:
        raise ValueError("no accepted samples for selected filter")
    return samples, total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="existing converted.csv")
    parser.add_argument("--out", type=Path, required=True, help="new output directory")
    parser.add_argument("--filter", choices=FILTERS, default="author_shift_minus_1")
    parser.add_argument("--metric", choices=("short_us", "long_us"), default="short_us")
    parser.add_argument("--bin-us", type=positive, default=25.0)
    parser.add_argument("--zoom-max-us", type=positive, help="also plot [0, this value)")
    parser.add_argument("--title", default="Frequency transition delays")
    args = parser.parse_args()
    try:
        samples, total = read_samples(args.input, args.filter, args.metric)
    except (OSError, ValueError, OverflowError) as error:
        parser.error(str(error))
    try:
        import numpy as np
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.ticker import MaxNLocator, AutoMinorLocator
    except ImportError:
        parser.error("Run with uv run --no-project --with matplotlib --with numpy python plot_ftalat.py")
    # Keep sparse bins even when a long tail spans millions of intervals.
    with np.errstate(over='raise'):
        try:
            indices, counts = np.unique(np.floor(np.asarray(samples) / args.bin_us), return_counts=True)
        except FloatingPointError:
            parser.error("latency/bin width exceeds the numeric range")
    bins = dict(zip(map(int, indices), map(int, counts)))
    args.out.mkdir(parents=True, exist_ok=False)
    minimum, maximum = min(samples), max(samples)
    with (args.out / "histogram.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("bin_start_us", "bin_end_us", "count"))
        for index, count in sorted(bins.items()):
            writer.writerow((index * args.bin_us, (index + 1) * args.bin_us, count))
    with (args.out / "plot-summary.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("filter", "metric", "completed_rows", "accepted", "min_us", "mean_us", "max_us", "bin_us"))
        writer.writerow((args.filter, args.metric, total, len(samples), minimum,
                         math.fsum(samples) / len(samples), maximum, args.bin_us))

    def draw(name, limit=None):
        fig, ax = plt.subplots(figsize=(10, 5), layout="constrained")
        # Sparse occupied bins preserve the zero-count gaps without allocating
        # millions of empty bins when long delays occur.
        visible = [(index, count) for index, count in sorted(bins.items())
                   if limit is None or index * args.bin_us < limit]
        ax.bar([index * args.bin_us for index, _ in visible],
               [count for _, count in visible], width=args.bin_us,
               align="edge", color="#3574a5", edgecolor="#235377", linewidth=0.5)
        upper = (max(bins) + 1) * args.bin_us if limit is None else limit
        ax.set_xlim(0, upper)
        ax.set_ylim(bottom=0)
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
        ax.xaxis.set_major_locator(MaxNLocator(nbins=12))
        ax.xaxis.set_minor_locator(AutoMinorLocator(5))
        ax.yaxis.set_minor_locator(AutoMinorLocator(2))
        ax.grid(which="minor", alpha=.12)
        ax.set_xlabel("Transition latency [µs]")
        ax.set_ylabel("Sample count")
        ax.set_title(args.title + (" — full range" if limit is None else " — zoom"))
        ax.grid(axis="y", alpha=0.25)
        if limit is None:
            ax.axvline(minimum, color="#267337", linestyle="--", label=f"Min {minimum:.3f} µs")
            ax.axvline(maximum, color="#a52d32", linestyle=":", label=f"Max {maximum:.3f} µs")
            ax.legend(loc="upper right")
        outside = 0 if limit is None else sum(value >= limit for value in samples)
        fig.supxlabel(f"{args.filter} | {args.metric} | accepted {len(samples)}/{total} | "
                      f"bin {args.bin_us:g} µs | outside view {outside}", fontsize=9)
        for extension in ("png", "svg"):
            fig.savefig(args.out / f"{name}.{extension}", dpi=180)
        plt.close(fig)

    draw("histogram-full")
    if args.zoom_max_us is not None:
        draw("histogram-zoom", args.zoom_max_us)
    print(f"Saved {args.out}; accepted={len(samples)}/{total}; min_us={minimum:.9f}; max_us={maximum:.9f}")


if __name__ == "__main__":
    main()
