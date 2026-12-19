# EPYC 9175Fで周波数差と遷移遅延を測る

CPU2で次の6条件を比較する。1試行は開始側の要求、目標側の要求、書き込み完了から40 msの観測で構成する。本測定は各方向100試行、計600試行とし、棄却分の補充はしない。従来の20 msのデータと予備測定は本測定に混ぜない。

| 要求の組（両方向） | 絶対差 | 100 MHz刻みの場合の段数 | 予備 | 本測定 |
|---|---:|---:|---:|---:|
| 1.5 ↔ 2.8 GHz | 1,300 MHz | 13 | 各10 | 各100 |
| 2.8 ↔ 4.2 GHz | 1,400 MHz | 14 | 各10 | 各100 |
| 1.5 ↔ 4.2 GHz | 2,700 MHz | 27 | 各10 | 各100 |

## 1. 準備と影響範囲

**全16 policyをuserspaceに変更し、非対象CPUに1.5 GHzを要求し、全体のBoostを無効化する。** 以前と同じ背景条件を保つため、これらの変更とCPU2の連続負荷が許可された専用時間帯でのみ実行する。測定子は通常優先度の一般ユーザー。CPUのオフライン化、IRQ変更、周波数上限の拡張は行わない。

1. [20 msの共通手順1](EPYC-20MS-ja.md)で9175Fを選択し、対象版を取得し、同じ一般ユーザーのBashで `OUT` を用意して、コミット記録、自己テスト、ヘルパーの完全一致まで確認する。電圧を使わないため `export EPYC_VOLTAGE=auto` としてよい。ここではCPU設定を変えない。既設版と相違があれば同資料の1aを参照する。
2. 以下で全CPUのpolicy共有範囲、SMT、CPU2の4.2 GHzを含む許可範囲と空き容量を確認する。生CSVの保存先には、目安として2 GiB以上の空きとクォータを確保する。CPU2のほかに制御用CPUが必要。全体にsudoを付けない。

```bash
(
  set -eu
  python3 -I -B cpu_identity.py epyc9175f 2
  python3 -I -B grid_sweep.py preflight /sys/devices/system/cpu
  taskset -pc $$
  cat /sys/devices/system/cpu/online
  df -h "$OUT"
  python3 -I -B grid_sweep.py plan grid-sweep
)
```

3. 許可された時間帯に下記の定常確認を実施する。2.8 → 1.5 → 2.8 GHzのMSR確認と両復元、設定差分なしが必要。4.2 GHzはこの確認には含まれず、以下の独立した固定要求と予備測定で検査する。以降は20 msの手順2・3に進まず、次節を実行する。

```bash
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  bash experiment_background_low.sh --check "$OUT/check"
  grep -E 'STATIC_STAGE|STATIC_CHECK|RESTORATION' "$OUT/check/helper.log"
  cat "$OUT/check/msr-check.txt"
  diff -u "$OUT/check/"{before,after}/cpufreq.txt
)
```

## 2. 予備測定

```bash
(
  set -eu
  test "$(cat "$OUT/git-commit.txt")" = "$(git rev-parse HEAD)"
  test -z "$(git status --porcelain)"
  sha256sum --quiet -c SHA256SUMS
  bash experiment_adapted.sh --grid-sweep-pilot "$OUT/check" "$OUT/sweep-pilot"
  python3 -I -B grid_sweep.py pilot "$OUT/sweep-pilot"
  cat "$OUT/sweep-pilot/difference-summary.csv"
  diff -u "$OUT/sweep-pilot/"{before,after}/cpufreq.txt
)
```

各方向で10試行中8件以上を採用できることを本測定の開始条件とした。各方向の `batch-0/grid-reference.csv` と `trace-frequency.png`、`trace-execution.png` を確認する。4.2 GHzで校正不能、q不一致、終盤の未到達が目立つ場合は本測定を保留する。

## 3. 本測定

```bash
(
  set -eu
  test "$(cat "$OUT/git-commit.txt")" = "$(git rev-parse HEAD)"
  test -z "$(git status --porcelain)"
  sha256sum --quiet -c SHA256SUMS
  dest="$OUT/sweep"
  bash experiment_adapted.sh --grid-sweep "$OUT/check" "$dest" "$OUT/sweep-pilot"
  grep -qx 'state=complete' "$dest/comparison-status.txt"
  diff -u "$dest/"{before,after}/cpufreq.txt
  cat "$dest/difference-summary.csv" "$dest/difference-fit.csv"
  test -s "$dest/difference-latency.png"
  for d in "$dest"/*-to-*/batch-*; do
    grep -qx 'BOOST_RESTORATION errors=0' "$d/helper.log"
    grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$d/helper.log"
    diff -u "$dest/before/cpufreq.txt" "$d/after/cpufreq.txt"
  done
)
```

- 同じソース、起動、設定の定常確認と予備結果を使用する。6方向の順序を固定シードでシャッフルし、1巡する。順序は `plan.txt` に記録する。1方向100試行を1バッチとし、その都度復元する。生標本のファイル出力は各バッチの取得後にまとめる。各測定子は120秒上限、開始から30分以降は新しいバッチを開始しない。待機・観測だけで計48秒以上かかり、校正・復帰待ち・解析・作図が加わる。
- **異常時** は後続を停止する。中断・タイムアウト・権限期限切れ時もヘルパーの終了を待ち、該当バッチの `helper.log` と設定差分を確認する。復元エラーまたは復元不明時は再実行しない。`Recovery needed` があれば保存ファイルと当該プロセスの終了を確認して、表示されたPIDだけに `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を使う。`bash run_ftalat.sh --cpu 2 --out "$OUT/recovered"` で再取得し、実験前のcpufreq.txtと比較する。相違が残れば管理者に連絡する。生データを残し、再測定には別の新規出力先を指定する。

## 4. q と到達判定

- [AMDの製品仕様](https://www.amd.com/en/products/processors/server/epyc/9005-series/amd-epyc-9175f.html)のベースクロックは4.2 GHz。TSCの増加率が4,200 tick/µsの±0.5%内か実験開始時に照合する。**TSCを10 ns単位で観測できる**という仮説なら、予測値は q = 4,200 MHz / 100 MHz = 42 tick。**コア周波数が100 MHz刻みで変わる**という仮説は周波数の差を述べており、時間の分解能を決めない。両者を独立に扱う。
- バッチごとに両端を別々に固定要求する。各200 msの負荷後に100ブロック、各100標本を測る。生の整数ΔTSCの最大公約数と、異なる観測値を昇順に並べたときの最小の正の間隔を周波数別に計算し、双方が42か検査する。時系列でも各試行の全生標本の最大公約数を照合する。不一致時は自動で帯を変更せず停止する。例えば84と210だけでは最大公約数は42でも観測間隔は126になる。単一値への集中や外れ値も最大公約数に影響する。平均や偶数標本の中央値からはqを計算しない。
- 各ブロックについて、ΔTSCの帯とサイクル数の条件を両方満たすかを判定する。帯は第5節の D(f) = a + b/f から作り、ブロック内100標本から割り込み標本を除いた**平均**ΔTSC（後述）に適用する。中心は D(f)。下限は D(f) と D(f+100 MHz) の中点、上限は D(f) と D(f−100 MHz) の中点とする。中心から下限までを半幅 w₋、上限までを w₊ と呼ぶ。D は f に対して下に凸なので w₋ < w₊ になる。w は帯の半幅で、TSCの観測刻み q とは別の量である。両端の固定校正で、有効ブロックの平均の80%以上が帯に入らなければ停止する。帯は `tick-band.csv` に保存する。本測定の値は、1.5 GHzで w₋ ≈ 95、w₊ ≈ 109、2.8 GHzで約28と30、4.2 GHzで約12.5と13.2 tickだった。
- ブロック中央値は q（42 tick）刻みの値しか取らない。4.2 GHzでは w が q/2 より小さいため、中央値では4.1 GHzと区別できない。fe77f9c までの解析は、固定時の中央値の中央値 M ± 42 tick をブロック中央値に適用していた（[従来の到達判定](EPYC9175F-GRID-ja.md)）。この方法では、目標が4.2 GHzの方向と4.2 → 2.8 GHzで、TSCの帯だけによる到達時刻が最大約3 ms早かった。
- さらに、両端で二点補正したサイクル数／スレッドCPU時間が目標から50 MHz未満であることを要求する。帯とは別の測定量なので、独立した確認として残す。
- 帯は「推定周波数 f̂ が、隣接段との中点の内側にある」こととほぼ同じであり、到達判定は a + b/f のモデルに依存する。本測定（CIOiuggQ）の遷移中のブロックを f̂ に換算すると、1600〜4100 MHzの各段は100 MHzの倍数から −8〜+18 MHz（中央値）の位置に並んだ。
- 単純な平均は、1標本の割り込みで大きく動く。本測定では、1.5 → 4.2 GHzの試行25の要求前2ブロックに約6〜10 µs（24,822と40,362 tick）の標本が1つずつあった。平均は約3040から3412 tickへ動いたが、中央値は3024 tickのままだった。そこで、ブロック中央値の2倍を超える標本を割り込みとして平均から除く。隣接する100 MHz段のΔTSCの差は10%未満なので、2倍の基準で段の標本を除くことはない。除いた標本が10を超えるブロックは、帯に入らないものとする。同じ平均を、校正の D₁, D₂、固定校正の80%判定、f̂ にも使う。固定校正では、除外の結果で平均を持たないブロックも帯の外として数える。
- 開始側の安定を待って40 msと0〜999 µsの追加負荷をかける。追加時間は方向間で共通の疑似乱数列を使う。要求前4/5、書き込み完了を0とした後の3連続の先頭ブロック終了を到達時刻、3番目の終了を確認時刻、続く4/5と末尾38〜40 msの有効10以上かつ80%以上で検証する。40 msをまたぐブロックは集計しない。棄却を遅延0に置換しない。バッチ内で採用0なら停止する。

### 保存済みの記録による照合

従来の1.5 ↔ 2.8 GHzの20 ms実験では、両方向の各端点（計4条件、各10,000標本）で最大公約数と異なる値間の最小間隔がともに42 tick。時系列を含む全678,800標本が42の倍数で、TSC実測値4,199.985137497 tick/µsを100で割った41.99985とも整合した。短い100標本だけでは、同値が続いて最大公約数が1,680になる例があった。[直接読み出し](EPYC9175F-POST-ja.md)でも隣接差の最大公約数は42だが、最小の正の隣接差は84だった。これらは観測された格子の証拠に限られ、周波数の設定幅との因果関係は分からない。

## 5. 推定式と出力

各校正周波数 f₁ < f₂（MHz）で、割り込み標本を除いた100標本の平均ΔTSCをブロックごとに計算し、有効ブロック間の中央値 D₁, D₂（tick）を取る。係数は b = (D₁ − D₂)/(1/f₁ − 1/f₂)、a = D₁ − b/f₁。観測ブロックの同じ平均を D として f̂ = b/(D − a) を計算し、D ≤ a と除外標本が10を超えるブロックは欠測とする。実行時間は1024依存ADDの1組当たり、割り込み標本を含む全標本の平均ΔTSC/4.2 ns。計時処理と割り込みの影響も含む。両図は同じΔTSCから得た値で、互いに独立した検証には使えない。f̂ そのものは到達判定に使わないが、第4節の帯は同じ a, b から作るため、到達判定はこのモデルに依存する。

- `1500-to-2800/batch-0/` の `grid-control.csv`、`probe.csv` が生データ。`grid-reference.csv` にqの照合結果、`tick-model.csv` に係数、`tick-band.csv` に両端の帯（中心、w₋、w₊、下限、上限、固定校正で帯に入ったブロック数）、`grid-trials.csv` に採否・到達・確認・検証時刻と帯だけによる最初の該当時刻 `band_only_end_us`、`trial-bins.csv` に各試行の100 µs区間中央値を保存する。各方向のtrial番号は0〜99。
- 各方向の `trace-frequency`、`trace-execution`、`trace-cycles`、`trace-ticks` は1図ずつPNGとSVGで出力する。有効ブロックの中点を100 µs幅で区切り、各試行内の中央値を求める。棄却試行も含め、半数以上の試行がある区間について試行間の中央値とP10〜P90を描く。欠測は補間しない。集計値と標本数は `trace-100us.csv`。遅延は `grid-latency` が試行順、`grid-histogram` が分布。
- `difference-summary.csv` は各方向の採用数、最小・P5・中央値・P95・P99・最大、棄却理由ごとの件数（重複あり）。`difference-latency.png` とSVGに中央値とP5〜P95を表示する。`difference-fit.csv` に上昇・下降別に、3条件の中央値を等重みで段数に対して直線回帰した傾き（ms/100 MHz）、切片、最大絶対残差を保存する。傾きが約1なら1段約1 msの仮説と整合する。3点だけで線形性を確定できず、始点・終点の違い、棄却率、40 msでの打ち切りも確認する。P5〜P95は試行の分布で、回帰の信頼区間ではない。
- 作図のみの再実行は `bash plot_results.sh --offline "$OUT/sweep"`。各バッチの集計CSVを使う。生データから再集計する場合、該当する完了済みバッチに `python3 -I -B grid_sweep.py batch "$d"` を実行してから再作図する。`tick-band.csv` のないバッチ（fe77f9c までの解析）は作図を拒否するので、全バッチを再集計してから作図する。元の出力を残す場合は、出力先をコピーしてから再集計する。
