# EPYC 9175F｜初回検出後の5 msとTSCの42 tick刻み

対象はAMD EPYC 9175Fの論理CPU2。1.5 → 2.8 GHzで最初に1638 tickが出た後、1680 tick付近にとどまる期間を調べる。下降も同じ方法で測る。併せて、42 tickの刻みがTSCの読み出し、命令列、集計のどこで生じるかを切り分ける。

**手順1〜2は周波数設定を変更しない。手順3〜4は全16コアに影響する。** 共有サーバーで全policyの変更とBoost無効化が許可された時間だけ実施する。RT優先度、CPU hotplug、C-state、IRQの変更は不要。

## 1. 使用版と測定前の確認

EPYC 9175Fで一般ユーザーのBashから実行し、各節で同一シェルの変数を引き継ぐ。各コマンドが失敗したら停止する。旧版の手順5で使ったOUTや定常確認は再利用しない。

```bash
cd "$(git rev-parse --show-toplevel)"
git status -sb
git log -1 --oneline
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
POST_OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/epyc9175f-post.XXXXXXXX")
printf 'Run=%s\n' "${POST_OUT##*/}"
(
  set -eu
  test -d "$POST_OUT"
  python3 -I -B cpu_identity.py epyc9175f 2
  test -z "$(git status --porcelain)"
  git rev-parse HEAD > "$POST_OUT/git-commit.txt"
  sha256sum --quiet -c SHA256SUMS
  grep -q -- '--post-5ms' experiment_adapted.sh
  bash run_ftalat.sh --cpu 2 --out "$POST_OUT/pre"
  taskset -pc $$
  cat "$POST_OUT/pre/cpufreq.txt"
  cat /sys/devices/system/clocksource/clocksource0/current_clocksource
  python3 -I - <<'PY'
import os
from pathlib import Path
cpu = Path('/sys/devices/system/cpu')
allowed = os.sched_getaffinity(0)
assert 2 in allowed and allowed - {2}
assert 'AMD EPYC 9175F' in Path('/proc/cpuinfo').read_text()
assert (cpu/'online').read_text().strip() == '0-15'
assert (cpu/'cpu2/topology/thread_siblings_list').read_text().strip() == '2'
assert (cpu/'cpu2/cpufreq').resolve() == cpu/'cpufreq/policy2'
assert (cpu/'cpufreq/policy2/freqdomain_cpus').read_text().strip() == '2'
for i in range(16):
    p = cpu/f'cpufreq/policy{i}'
    for name in ('affected_cpus', 'related_cpus'):
        assert (p/name).read_text().strip() == str(i), (p, name)
    assert (p/'scaling_driver').read_text().strip() == 'acpi-cpufreq'
    assert 'userspace' in (p/'scaling_available_governors').read_text().split()
    for f in ([1500000, 2800000] if i == 2 else [1500000]):
        assert str(f) in (p/'scaling_available_frequencies').read_text().split()
        assert int((p/'scaling_min_freq').read_text()) <= f <= int((p/'scaling_max_freq').read_text())
    assert Path(f'/dev/cpu/{i}/msr').is_char_device()
print('EPYC 9175F topology and frequencies OK')
PY
)
```

## 2. TSCだけを読む対照実験

周波数遷移や加算命令列を使わず、CPU2の通常優先度でRDTSCとRDTSCPを各4,096回読む。読み出し前のNOPの繰り返し数を0〜63で変える。NOPは位相を変えるために用い、厳密な時間基準には使わない。各命令の返した64ビット値を整数のまま保存する。

```bash
(
  set -eu
  python3 -I -B cpu_identity.py epyc9175f 2
  grep -qw rdtscp /proc/cpuinfo
  gcc -O2 -Wall -Wextra -Werror tsc_grid.c -o "$POST_OUT/grid"
  timeout 4 taskset -c 2 "$POST_OUT/grid" > "$POST_OUT/grid.csv"
  python3 -I -B analyze_tsc_grid.py "$POST_OUT/grid.csv"
)
```

- `absolute_mod42` は生の読出し値の剰余別件数。差分が42刻みなら、開始位置に一定のオフセットがあっても剰余は1種類になる。
- `delta_gcd` は隣接差の最大公約数。差が0だった件数と、42で割り切れなかった差の件数も別に確認する。最頻の差は読出し処理の時間に左右される。
- EPYC 9175FのCPU2で実施した初回確認では両命令とも全4,096件の剰余が0で、隣接差の最大公約数は42だった。保存済みの別の確認では、両命令とも隣接差の最大公約数が42でも、最小の正の隣接差は84 tickで42 tickの隣接差は0件だった。最大公約数、最短の隣接差、異なるΔTSC値の間隔を区別する。既存の加算列やCSVからの周波数換算を外しても刻みが残る。

## 3. ビルドと定常確認

初回の設定変更前に全policyとBoostへの一時的な影響を確認する。各policyでuserspaceを選び、非対象15コアには1.5 GHzを要求し、全体のBoostを無効にする。対象以外に人工的な計算負荷を生成しない。sudoは権限分離ヘルパーとMSR読出しに限定する。

```bash
(
  set -eu
  python3 -I -B cpu_identity.py epyc9175f 2
  test "$(git rev-parse HEAD)" = "$(cat "$POST_OUT/git-commit.txt")"
  bash run_ftalat.sh --self-test
  bash build_adapted_ftalat.sh
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
)
```

不一致なら[既設ヘルパーの確認手順](EPYC9175F-ja.md)に従って停止する。この変更によるヘルパーの更新はない。

次の `--check` は実負荷を伴う。2.8 → 1.5 → 2.8 GHzの各段で1秒待機後に300 ms窓を10個測る。負荷上限25秒。MSR監視20秒。

```bash
(
  set -eu
  python3 -I -B cpu_identity.py epyc9175f 2
  test "$(git rev-parse HEAD)" = "$(cat "$POST_OUT/git-commit.txt")"
  bash experiment_background_low.sh --check "$POST_OUT/check"
  grep -E 'STATIC_STAGE|STATIC_CHECK|RESTORATION' "$POST_OUT/check/helper.log"
  cat "$POST_OUT/check/msr-check.txt"
  diff -u "$POST_OUT/check/before/cpufreq.txt" "$POST_OUT/check/after/cpufreq.txt"
)
```

全段で9/10窓以上、STATIC_CHECKとMSR_STATIC_CHECKがpass=1、復元エラー0、diffの出力なしを確認する。

## 4. 初回検出後の追跡

通常優先度のCPU2で下降、上昇の順に各100試行。子プロセスの制限は各方向120秒。オプションは以下の順で指定する。

```bash
(
  set -eu
  python3 -I -B cpu_identity.py epyc9175f 2
  test "$(git rev-parse HEAD)" = "$(cat "$POST_OUT/git-commit.txt")"
  dest="$POST_OUT/trace"
  rc=0
  bash experiment_adapted.sh --rt-priority 0 --post-5ms --wait-5ms \
    "$POST_OUT/check" "$dest" || rc=$?
  if ((rc != 0 && rc != 2)); then exit "$rc"; fi
  grep -Ex 'state=(complete|no_samples)' "$dest/comparison-status.txt"
  for d in "$dest"/wait-5ms/{forward,reverse}; do
    echo "$d"
    grep -E 'MEASUREMENT|PILOT_SWITCHES|RESTORATION' "$d/helper.log"
    diff -u "$dest/before/cpufreq.txt" "$d/after/cpufreq.txt"
    cat "$d/median-reference.csv" "$d/post-summary.csv"
  done
)
```

- `--post-5ms` は目標到達の初回検出後も目標を保持し、約5 ms間のΔTSCを記録する。中央値比較も有効になる。初回検出値を含む最初の100標本は従来の検証と共有する。以降は100標本ごとに経過時間とカウンタを読み、次のブロックへ進む。データの整列・ファイル出力は100試行の後に行う。
- `--wait-5ms` はその後で開始周波数に戻してからの検証待ち。2つの5 msは異なる。初回検出時間にはどちらも加算しない。以前とは目標周波数の保持時間が変わるため、次の試行の初期状態も確認する。
- `forward` は2.8 → 1.5 GHz、`reverse` は1.5 → 2.8 GHz。両方で `scheduler=0 priority=0`、`BOOST_RESTORATION errors=0`、`HELPER_RESTORATION errors=0 child_status=0` を確認。CIのフィルタ後採用が0件なら終了値2・no_samplesでも時系列解析は残る。失敗状態の部分ファイルを採用しない。
- 中断時はヘルパーの復元完了を待つ。復元不明、差分、エラーがあれば以降を停止する。各 `helper.log` の `Recovery needed` が指すPIDを確認し、当該ヘルパーの終了後、必要時のみ `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` で復元する。`bash run_ftalat.sh --cpu 2 --out "$POST_OUT/recovered"` のcpufreq.txtをbeforeと照合し、差分が残る場合は管理者へ連絡する。

## 5. 何を比較するか

| 出力 | 内容 |
|---|---|
| post.csv | 試行・ブロック、初回検出後の開始と終了（ns）、スレッドCPU時間、サイクル数、100個のΔTSC |
| post-blocks.csv | ブロックの平均・中央値、1638と1680の件数、前ブロックとの隙間、品質と帯内判定 |
| post-trials.csv | 全100試行の初回検出、最初の帯内ブロック、3連続確認、最後の完全なブロックの判定、CI・中央値の採否 |
| post-summary.csv | 指標ごとの観測数、未観測数、観測できた試行の中央値とp95（µs） |

校正時の100個のブロック中央値の下から2番目と上から2番目を両端に使う。各条件の実測境界は `median-reference.csv` のtarget行を参照する。過去の1596〜1638 tickを固定しない。

- `first_detection_us` は要求書き込み完了から初めて目標の四分位範囲に入った1標本を検出するまで。CIで棄却された候補も含む。
- `first_hit_after_us` は初回検出直後を原点とし、最初に中央値が帯内に入った100標本ブロックの終了まで。第1ブロックの最初の標本だけは原点の直前に測った検出値を再利用する。
- `confirmed_after_us` は同じ原点から、中央値が3ブロック連続で帯内になった3個目の終了まで。`confirmed_from_write_us` は各試行で初回検出時間と加算した概算。時計を読み替える微小な隙間を含めて校正していない。3ブロックの長さは周波数によって変わり、5 msの全期間の安定は保証しない。
- 5 msをまたぐ終端ブロックは保存して集計から除く。ブロック間の空白が10 µs超、CPU時間比が0.90〜1.10の範囲外、またはサイクル増分が0なら連続判定を切る。これらは観測上の品質基準。検出できない値は空欄とし、未観測数も報告する。各方向で最大192ブロック/試行を確保し、不足時は停止する。

次の集計で、最初のブロックが1680 tickだった上昇試行が後で目標帯に入るかを見る。

```bash
python3 -I - "$POST_OUT/trace/wait-5ms/reverse" <<'PY'
import csv, pathlib, statistics, sys
p = pathlib.Path(sys.argv[1])
with (p/'post-trials.csv').open() as f:
    rows = list(csv.DictReader(f))
for t in sorted({float(x['first_block_ticks']) for x in rows}):
    g = [x for x in rows if float(x['first_block_ticks']) == t]
    delays = [float(x['confirmed_after_us']) for x in g if x['confirmed_after_us']]
    print(t, 'ticks, n=', len(g), 'confirmed=', len(delays),
          'median extra us=', statistics.median(delays) if delays else 'NA',
          'last hit=', sum(x['last_full_hit']=='1' for x in g),
          'quality flags=', sum(int(x['invalid_full_blocks'])>0 for x in g))
PY
```

初期に1680が多く後から1596・1638が増え、3連続確認と最終ブロックの帯内判定がそろえば、単一標本で早く検出した可能性が高まる。最終まで外れる場合は校正・固定対照とのずれ、測定処理の影響、実際の未到達を分ける。別測定のAPERF/MPERFや、同じ時間幅に集約したサイクル数とCPU時間も比較する。短い窓は読出し負荷の影響を受ける。

## 6. 42 tickの解釈と追加対照

過去の校正値約4,200 tick/µsでは42 tickは約10 ns。1596、1638、1680 tickは380、390、400 nsに相当する。平均読み出しレートと観測できる値の間隔は別々に評価する。100 MHz相当の時間格子と整合するが、内部の基準クロックや実装の由来までは判定できない。

1. 同じCPUで手順2を繰り返し、RDTSCとRDTSCPの絶対値の剰余と差分の最大公約数を比較する。両方が同じ剰余なら加算命令列や引き算を原因から外せる。異なるCPUで比べる際は許可されたCPUだけを使い、コアごとのオフセットを混ぜない。
2. 保存済みの1.5 GHzと2.8 GHzの校正データでΔTSCの剰余を別々に確認する。丸めた周波数、平均値、偶数個の中央値は生のΔTSCと区別する。例えば1596と1638の中点は1617になる。
3. 追加実験では約100 MHzの仮説を検証するため、TSCレートの異なる別機種でも手順2の読出しを行い、差の最大公約数をその機種のTSCレートで割って時間に直す。共通に約10 nsなら共通時間単位の仮説を支持する。異なる実装の可能性を残す。EPYC 9175Fのclocksourceはtscなので、CLOCK_MONOTONIC_RAWとの一致だけでは独立した時間基準による裏付けにならない。
4. 周波数推定への影響は同じ固定周波数で依存ADD列を1倍、2倍、4倍に延ばし、1組の開始・終了読出しで全体を挟んで比較する。各長さで再校正し、相対的な1段の幅が縮むかを見る。複数の短い測定の単純な合計とは分ける。長い命令列は時間分解能が下がる。今回の時系列では元の命令列を維持した。

命令の仕様は [AMD64 Architecture Programmer’s Manual, Vol. 3](https://www.scs.stanford.edu/~zyedidia/docs/x86/amd-manual-v3.pdf) のRDTSC・RDTSCPを参照。42 tickという値は今回のEPYC 9175Fでの観測値である。
