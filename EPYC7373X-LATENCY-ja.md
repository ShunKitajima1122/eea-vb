# EPYC 7373Xで遷移遅延を測る

[9175F版](EPYC9175F-LATENCY-ja.md)と同じ `latency_only_v1` を使う。入口は `bash experiment_adapted.sh --epyc7373x`。対象は1ソケット、16コア、SMT無効、オンラインCPU 0～15。測定CPUはCPU2。CPU名、ベンダー、family 25、model 1を照合する。

**共有環境への影響**　予備・本測定とも方向ごとに全16 policyをuserspaceに変更し、非対象15 CPUには低域を要求する。全体のBoostを一時無効にする。全CPUへの変更とCPU2の連続負荷が許可された専用時間帯に限定する。通常優先度の一般ユーザーで実施し、権限が必要な設定変更と復元は既存のヘルパーが担当する。SMT、CPUのオンライン状態、上下限、IRQ、カーネル設定は変更しない。

## 1. 取得・読み取り専用確認

各節は同じBashで実行し、失敗したら次に進まない。ビルド・検証はCPU設定を書き換えない。初回の作図環境準備にはuvとネットワークが必要。

```bash
cd ~/eea/v-b/eea-vb
runner=(bash experiment_adapted.sh --epyc7373x)
(
  set -eu
  test -z "$(git status --porcelain)"
  git pull --ff-only origin main
  git log -1 --oneline
  taskset -pc $$
  cat /sys/devices/system/cpu/cpufreq/policy2/{scaling_driver,scaling_available_frequencies}
  "${runner[@]}" --latency-only-check
  for cpu in {0..15}; do
    test -c "/dev/cpu/$cpu/msr" || { echo "Missing /dev/cpu/$cpu/msr"; exit 1; }
  done
  bash plot_results.sh --check
  bash plot_results.sh --offline --check
  bash run_ftalat.sh --self-test
  bash build_adapted_ftalat.sh --latency-only
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
)
```

- [AMDのLinux向けガイド §2.7](https://docs.amd.com/api/khub/documents/d23Sx8i6ybfmpSsrOKZvYg/content#page=19) の例では1.50、2.40、3.05 GHz。実際の要求値は `levels_khz` に表示される。全policy共通のACPI周波数表で1,000～3,050 MHzの整数MHzの候補から最低・最高と、両者の中点に最も近い中間値を使う。低域は2,000 MHz以下、高域は2,800 MHz以上、隣接差は200 MHz以上を要する。表示された3点と非対象への要求値を実験前に確認する。
- CPU2と制御用CPUのaffinity、物理パッケージ、コアID、各CPUのSMT相方、単独policy、`acpi-cpufreq`、userspace、上下限、Boost属性を検査する。別のドライバ、周波数表の不足、共有policyなどは停止する。設定や権限を自動で変更して通過させる処理はない。
- MSRデバイスはヘルパーが各CPUのBoost無効化を確認するために使う。デバイスがない場合は管理者に確認する。`cmp` の不一致・未設置時は[ヘルパーの一致確認と更新](EPYC9175F-ja.md#3-ヘルパーの一致確認)を参照する。今回ヘルパーに変更はない。

## 2. 予備測定（各方向10回、計60回）

```bash
mkdir -p "$HOME/eea/v-b/results"
OUT=$(mktemp -d "$HOME/eea/v-b/results/epyc7373x-latency.XXXXXXXX")
printf 'OUT=%s\n' "$OUT"
(
  set -eu
  test -d "$OUT"
  test -z "$(git status --porcelain)"
  git rev-parse HEAD > "$OUT/git-commit.txt"
  "${runner[@]}" --latency-only-pilot "$OUT/pilot"
  python3 -I -B grid_sweep.py pilot "$OUT/pilot" latency_only_v1
  diff -u "$OUT/pilot/"{before,after}/cpufreq.txt
  cat "$OUT/pilot/"{settings.txt,tsc.txt,difference-summary.csv}
  grep -hE '^LATENCY_(CONTROL|TSC)' "$OUT/pilot/"*-to-*/batch-0/helper.log
)
```

方向ごとに8/10件以上採用、設定差分なし、復元成功を確認する。校正不安定や他の負荷が疑われる場合は本測定を保留する。別機種や別の周波数設定の予備結果は流用できない。

## 3. 本測定（各方向1,000回、計6,000回）

```bash
(
  set -eu
  test "$(cat "$OUT/git-commit.txt")" = "$(git rev-parse HEAD)"
  test -z "$(git status --porcelain)"
  dest="$OUT/main"
  "${runner[@]}" --latency-only "$OUT/pilot" "$dest"
  grep -qx 'state=complete' "$dest/comparison-status.txt"
  grep -qx 'trials_per_condition=1000' "$dest/settings.txt"
  diff -u "$dest/"{before,after}/cpufreq.txt
  for d in "$dest"/*-to-*/batch-0; do
    grep -qx 'BOOST_RESTORATION errors=0' "$d/helper.log"
    grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$d/helper.log"
    diff -u "$dest/before/cpufreq.txt" "$d/after/cpufreq.txt"
  done
  cat "$dest/difference-summary.csv" "$dest/difference-fit.csv"
  test -s "$dest/difference-latency.png"
)
```

## 4. プログラムの操作と判定

1. CPU2で約200 msずつ5回TSC増加率を実測する。中央値が3,050 tick/µsの±2%以内、最大と最小の差が中央値の1%以内であることを検査する。±2%は実機確認前の許容幅。計時には CLOCK_MONOTONIC_RAW を使う。
2. 周波数3点から上昇3方向、下降3方向を作り、固定シードで順序を決める。1方向1バッチ。バッチごとにヘルパーがCPU2以外の使用可能なCPUで監督し、元のガバナー・上下限・userspace要求値・Boost設定を保存する。Boostを無効化して確認し、非対象に低域を要求する。CPU2に固定された測定プロセスがFD 3で自身の周波数を要求する。PMU、スレッドCPU時間を取得しない。
3. バッチ両端を各200 ms負荷付きで安定待ちし、各100ブロック校正する。1ブロックは依存ADD 1,024回のΔTSCを100標本。200 µs超のブロックは無効。中央値の2倍超の標本を除き90標本以上で平均する。7373Xでは校正時のΔTSCの最大公約数を記録する。9175Fの42 tick制約は適用しない。
4. 各端点で90ブロック以上が有効、ブロック平均の中央値が「1,080 × 実測TSCのMHz / 要求MHz」の±5%以内であることを検査する。1,080は依存ADD 1,024回と計時などに要するコアサイクル数の目安で、9175Fの実測を基に暫定採用した。校正の妥当性確認にのみ使い、7373Xでの適否は予備測定で確認する。両端から `D(f)=a+b/f` を求め、`D(f)` と `D(f±100)` の各中点を上下限とする。100 MHzは比較のための判定幅の基準で、内部の周波数刻みは未確認。各端点で80ブロック以上の一致と帯の非重複を要求する。
5. 1試行ごとに開始側を要求し40 ms＋0～999 µs待つ。直後の5ブロック中4以上が開始側の帯に入れば目標を要求する。**目標の書き込み完了が0 µs**。40 ms以内に目標帯に3ブロック連続で入ったとき、その先頭ブロック終了を到達候補時刻とする。次の5ブロック中4以上の一致で採用を決める。100 µs超のブロック間隔は連続判定を切り、検証中なら棄却する。再探索や棄却分の補充は行わない。
6. 各バッチ後に全policyとBoostを復元し、実行前の設定と照合する。測定プロセスの上限は120秒、全体で30分経過後は次バッチを開始しない。採用0件や復元不明時も後続を停止する。
7. `latency.csv` は採否、到達遅延、棄却理由、開始・検証一致数を保存する。生ΔTSCと時系列は保存しない。全方向の復元確認後、uv上のNumPy・Matplotlibで各方向の試行順とヒストグラム、周波数差と遅延の関係を出力する。`difference-summary.csv` の `steps` は差を100 MHzで割った値で、650 MHzは6.5となる。再作図は `bash plot_results.sh --offline "$OUT/main"`。

## 5. 中断・異常時

ヘルパーの終了を待ち、最後の `batch-0/helper.log` と `before/cpufreq.txt`、当該バッチの `after/cpufreq.txt` を確認する。復元失敗や不明のまま次へ進まない。`Recovery needed` が表示された場合に限り、該当プロセスの終了と保存状態を確認して表示されたPIDで `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。その後は次のように設定を再確認する。差が残る場合は管理者に連絡する。

```bash
D="$OUT/pilot"  # 本測定時は "$OUT/main"
bash production_cpu_preflight.sh --cpu 2 --out "$OUT/recovered"
diff -u "$D/before/cpufreq.txt" "$OUT/recovered/cpufreq.txt"
```
