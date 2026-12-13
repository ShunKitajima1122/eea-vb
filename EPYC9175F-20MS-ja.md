# EPYC 9175Fで周波数要求直後から20 msの実行性能を記録する

対象はAMD EPYC 9175FのCPU2。通常優先度で2.8 → 1.5 GHz（forward）、1.5 → 2.8 GHz（reverse）の順に各10試行を行う。開始周波数を要求して30 ms負荷をかけ、要求前5ブロックと目標周波数の書き込み完了から20 msを観測する。最初の到達判定や5 ms待機を挟まない。1ブロックは1024回の依存加算を100回測ったもの。

**手順2、3は全16コアの設定に影響する。** 前回の5 ms実験と背景条件を合わせるため全policyをuserspaceに切り替え、非対象CPUに1.5 GHzを要求し、全体のBoostを一時無効化する。これらが許可された専用時間帯だけ実行する。CPUのオフライン化やFIFOは使わない。スクリプト全体にはsudoを付けない。MSR読出しと既設の権限分離ヘルパーだけが管理者権限を使う。

## 1. 版、CPU構成と作図環境を確認する

[更新手順](GIT-SERVER-ja.md)に従ってmainを取得する。GitHubに直接接続できない場合は同資料のbundle転送を使う。以下の各節は同じ一般ユーザーのBashで順に実行し、エラーが出たら停止する。手順1ではCPU設定に書き込まない。uvはPATHか `~/.local/bin/uv` に必要。初回はネットワークに接続して、uvで既設のPython 3用のMatplotlibとNumPyを取得する。測定後の作図はキャッシュを使いオフラインで行う。

```bash
cd ~/eea/v-b/eea-vb
git status -sb
git log -1 --oneline
mkdir -p "$HOME/eea/v-b/results"
OUT=$(mktemp -d "$HOME/eea/v-b/results/epyc9175f-response.XXXXXXXX")
printf 'OUT=%s\n' "$OUT"
(
  set -eu
  test -d "$OUT"
  python3 -I -B cpu_identity.py epyc9175f 2
  test -z "$(git status --porcelain)"
  git rev-parse HEAD > "$OUT/git-commit.txt"
  sha256sum --quiet -c SHA256SUMS
  grep -q -- '--trace-20ms' experiment_adapted.sh
  bash plot_results.sh --check
  bash plot_results.sh --offline --check
  bash run_ftalat.sh --cpu 2 --out "$OUT/pre"
  taskset -pc $$
  cat "$OUT/pre/cpufreq.txt"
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
  bash run_ftalat.sh --self-test
  bash build_adapted_ftalat.sh
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
)
```

## 1a. 既設ヘルパーと一致しない場合

手順1の最後の `cmp` だけが失敗した場合も手順2には進まない。2026-12-13のEPYC 9175Fで、同一ソースでも既設版はGCC `13.3.0-6ubuntu2~24.04.1`、再ビルド版は `13.3.0-6ubuntu2~24.04.2` で、ビルドIDとコンパイラ情報の計21バイトが異なることを確認した。バージョン表示だけで判断せず、完全一致を維持する。

```bash
sha256sum build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
readelf -p .comment build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
```

[既設ヘルパーの確認と更新](EPYC9175F-ja.md#3-ヘルパーの一致確認)に従い、管理者が更新を許可し、利用中の実験と未復元の状態がなく、旧版とハッシュを保管済みの場合だけ以下を実行する。この更新は共有ファイルに残る。必要時は管理者が保管した旧版を戻し、ハッシュを照合する。

```bash
bash run_ftalat.sh --install-helper &&
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
```

一致したら手順2へ進む。更新不可の場合は実測を保留する。保存済みデータの作図にこの更新は不要。

## 2. 定常状態を再確認する

2.8 → 1.5 → 2.8 GHzの3段階を検査する。各段階で1秒待機後に300 ms窓を10個測る。負荷上限25秒、MSR監視20秒。以前のバージョンのcheckは再利用しない。

```bash
(
  set -eu
  python3 -I -B cpu_identity.py epyc9175f 2
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  bash experiment_background_low.sh --check "$OUT/check"
  grep -E 'STATIC_STAGE|STATIC_CHECK|RESTORATION' "$OUT/check/helper.log"
  cat "$OUT/check/msr-check.txt"
  diff -u "$OUT/check/before/cpufreq.txt" "$OUT/check/after/cpufreq.txt"
)
```

各段階9/10窓以上、STATIC_CHECKとMSR_STATIC_CHECKのpass=1、両復元エラー0、差分なしを確認してから進む。

## 3. 両方向の測定と自動作図

各方向の測定子の上限は120秒。試行中は標本をメモリに保存し、方向ごとに10試行の終了後に書き出す。ガーディアンが各方向の設定を復元し、ログと設定の照合後に次へ進む。作図は測定終了後にuv経由で行う。

```bash
(
  set -eu
  python3 -I -B cpu_identity.py epyc9175f 2
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  bash experiment_adapted.sh --trace-20ms "$OUT/check" "$OUT/response"
  grep -qx 'state=complete' "$OUT/response/comparison-status.txt"
  for d in "$OUT"/response/trace-20ms/{forward,reverse}; do
    grep -E 'MEASUREMENT|TRACE_COMPLETE|RESTORATION' "$d/helper.log"
    diff -u "$OUT/response/before/cpufreq.txt" "$d/after/cpufreq.txt"
    test -s "$d/trace-20ms.svg"
    test -s "$d/trace-20ms.png"
    echo "$d/trace-20ms.svg"
    cat "$d/trace-trials.csv"
  done
  diff -u "$OUT/response/before/cpufreq.txt" "$OUT/response/after/cpufreq.txt"
)
```

中断、タイムアウト、エラー時にはヘルパーの終了と復元を待つ。各方向でscheduler=0、priority=0、BOOST_RESTORATIONとHELPER_RESTORATIONのerrors=0、child_status=0、設定差分なしを確認する。復元失敗か不明なら以降の測定を止める。該当するhelper.logの `Recovery needed` と保存ファイルを確認し、当該ヘルパーが終了済みの場合に限り表示されたPIDで `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。`bash run_ftalat.sh --cpu 2 --out "$OUT/recovered"` のcpufreq.txtと該当実験のbefore/cpufreq.txtを比較し、差が残れば管理者に連絡する。

## 4. 図とCSVを読む

各方向の `trace-20ms.svg` または `trace-20ms.png` を開く。横軸の主目盛は1 ms、副目盛は0.25 ms。通常の遷移幅では、別図 trace-cycles を100 MHz、trace-ticks を42 tickの副目盛で読む。表示範囲が大きく異なる場合は自動調整する。横軸の0はCPUFreqの目標値書き込み完了直後のCLOCK_MONOTONIC_RAW。負の時刻は要求前で、図は−0.5 msから表示する。書き込み中は観測できない。各点はブロックの中点。灰色は全試行、橙は試行0、青は100 µs区間に5試行以上ある場合の中央値。

- trace-20ms は1024回の依存加算1組当たりの推定実行時間。各ブロックの100標本の平均ΔTSCを4.2 tick/nsで割る。TSCの増加率を4.2 GHzとし、周波数要求にかかわらず同じ係数を使う。例として1680 tickは400 ns、1638 tickは390 ns。短いほど高速。計時命令等の影響も含む。実測のTSC増加率が4200 tick/µsの±0.5%を外れると測定を開始しない。
- trace-cycles はコアサイクル数をスレッドCPU時間（µs）で割った実効MHzの近似。読出し時刻のずれを含む。trace-ticks は1命令列当たりのΔTSCの中央値。42 tick刻みが残る場合は、平均やtrace-cyclesにも同時に変化が出るか確認する。
- 単一試行で変化が始まる時刻と、終盤で目標性能を維持するかを分けて読む。試行間の時刻差は青い点の変化を緩やかに見せ得る。物理的なPLLの切替時間や厳密な到達時刻は確定できない。

| ファイル | 内容 |
|---|---|
| probe.csv | 要求開始・完了、各ブロックの開始・終了（絶対ns）、スレッドCPU時間差、cycles、100個の生ΔTSC。block −5〜−1は要求前、0以降は要求後 |
| trace-blocks.csv | 要求完了からの相対µs、隙間、平均実行時間 execution_ns と中央実行時間 median_execution_ns、実効MHz、ΔTSC平均・中央値、1638/1680の出現数とvalid |
| trace-trials.csv | 各試行の書き込み時間、最初の観測までの時間、最終時刻、最大の隙間、有効時間の割合、開始時・終盤の実効MHz中央値 |
| trace-100us.csv | [0,100), …, [19900,20000) µsの200区間。中点で分類し、各試行内の中央値を取ってから試行間の中央値を計算。欠測は空欄 |

validはスレッドCPU時間/壁時計時間が0.90〜1.05、cyclesが正、ブロック長200 µs以下、終了が20 ms以内の条件。20 msをまたぐ最終ブロックは生データに残し、集約から除く。時刻の隙間は補間しない。start_okは要求前の有効3ブロック以上、tail_okは18〜20 ms内の有効10ブロック以上で、各中央値が対応する要求値の±5%内なら1。これらは診断用の目安であり、集計から試行を削除する条件には使わない。state=completeは取得・復元・形式検査の完了を表す。遷移の成否は各試行の有効時間、隙間、開始・終盤の値と図で確認する。

独立した固定対照から推定した周波数の図も必要な場合は[20 msの校正あり測定](EPYC9175F-GRID-ja.md)か[40 msの周波数差の実験](EPYC9175F-SWEEP-ja.md)を使う。

## 5. 測定済みデータから再作図する

```bash
bash plot_results.sh "$OUT/response"
```

同じ引数にV-B遅延実験の出力先や方向別ディレクトリを渡すと、`latency.svg` と `latency.png` を再生成できる。旧版の20 ms記録もprobe.csvから再集計できる。元の生データは変更せず、図と20 ms用の派生CSVを更新する。作図だけが失敗した場合はuvと保存先を確認して再作図する。測定のやり直しは不要。
