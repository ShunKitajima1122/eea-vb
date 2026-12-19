# Intel Xeonの高頻度周波数要求

対象は Xeon E-2136とXeon Gold 6326です。低周波数1.5 GHzと高周波数2.8 GHzを交互に要求し、次の要求までに目標周波数帯へどれだけ追従するかを測ります。周波数設定の書き込みは別の物理コアで行い、対象CPU上ではPMUのコアサイクルを連続観測します。通常はCPU2が対象で、制御側には実行可能な別物理コアを選びます。Xeon E-2136ではCPU0が書き込み側で、CPU8はCPU2のSMT相方です。

## 準備

リポジトリを一般ユーザーで取得し、最新版でビルドします。対象・制御に使う物理コアの利用枠を確保してください。既定では対象の単一CPU policyを変更します。背景要求を指定すると選んだ非対象policyのgovernorと周波数要求も保存・変更・復元します。Boost、サービス、PMUのシステム設定には書き込みません。通常優先度から始めます。

```bash
cd "$(git rev-parse --show-toplevel)"
git pull --ff-only
sha256sum -c --quiet SHA256SUMS
bash run_ftalat.sh --self-test
gcc -std=c11 -O2 -Wall -Wextra -Werror -pthread intel_periodic.c -o build/intel_periodic
python3 -I -B experiment_intel_periodic.py --check --cpu 2
```

既設の監督ヘルパーがこの版と違う場合に限り、権限を持つ利用者が再設置します。実験中のsudoは1回の実行につき監督ヘルパーの起動だけです。測定子プロセスは一般ユーザーで動きます。

```bash
if ! cmp -s build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper; then
  bash run_ftalat.sh --install-helper
fi
sudo -v
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/intel-periodic.XXXXXX")
printf '%s\n' "$OUT"
```

以下を **Bash** で実行します。実験入口は既存の空でない結果を上書きしません。

```bash
periodic() {
  local mode=$1 period=$2 window=$3 name=$4
  shift 4
  python3 -I -B experiment_intel_periodic.py --cpu 2 \
    --mode "$mode" --period-us "$period" --window-us "$window" \
    --rt-priority "${RT_PRIORITY:-0}" --run "$OUT/$name" "$@"
}
```

## 1. 固定周波数対照で観測窓を選ぶ

```bash
periodic fixed-low  200 5 fixed-low-w5 &&
periodic fixed-high 200 5 fixed-high-w5
```

各 `summary.json` の `quality_windows` と `fixed.in_band_windows` を確認します。目安は予定窓の95%以上が有効で、有効窓の95%以上が目標の±5%に入ることです。両周波数で外れる場合は10 µs窓で同じ対照を取り、採用した窓幅を機種・条件間でそろえます。10 µs窓を採用した場合、20 µs未満の要求間隔はこの入口の対象外です。5 µs窓でも10 µs間隔で有効窓がほとんど取れなければ、到達率は評価できません。

### 背景1.5 GHz要求との比較

まず5 µs窓と通常優先度を維持し、CPU2のSMT相方（通常CPU8）だけへの要求を追加します。非対象CPUを1.5 GHzで実行させる負荷は起動しません。--check が出す background_policies を確認してください。

```bash
python3 -I -B experiment_intel_periodic.py --check --cpu 2 --background-khz 1500000 &&
periodic fixed-low  200 5 fixed-low-w5-bg1500-sibling --background-khz 1500000 &&
periodic fixed-high 200 5 fixed-high-w5-bg1500-sibling --background-khz 1500000
```

過去の全非対象CPUへの1.5 GHz要求とそろえる場合は、CPU0を含む全オンラインpolicyへの変更が許可された実験枠で、各コマンドに --background-scope all を加えます。結果名の末尾は -bg1500-all に変えます。固定対照を通過した背景条件を、以降の反復書き込みと交互要求にも同じ引数で指定します。

## 2. 同一周波数を書き続けて送出間隔を確認する

長い間隔から順に、各候補を3回確認します。各 `summary.json` の `delivery` で、少なくとも99%の書き込みが次の予定時刻までに完了し、開始遅れのp99が要求間隔の10%以下であることを目安にします。最初にこの条件を満たさなくなったところで止め、その間隔と不足した指標を記録します。

```bash
W=5
P=200
for r in 1 2 3; do
  periodic repeat-low "$P" "$W" "repeat-low-p${P}-r${r}" || break
done
```

`P` を **100、50、40、25、20、10** の順に変更して同じ手順を繰り返します。必要に応じて `repeat-high` でも確認します。10 µs窓の場合は20 µsまでです。

## 3. 低・高を切り替える

送出条件を満たした間隔で実行します。以下は25 µsが通った場合の例です。交互要求では書き込み時間も変わり得るため、同じ送出基準を再確認します。

```bash
P=25
for r in 1 2 3; do
  periodic alternate "$P" "$W" "alternate-p${P}-r${r}" || break
done
```

優先度を変える必要がある場合はサーバーの運用条件を確認し、新しい結果ディレクトリで設定を分け、固定周波数と同一周波数書き込みの対照からやり直します。

## 記録と判定

- `settings.json` はGitコミット・CPU・policy・要求間隔・観測窓・優先度・背景要求とその対象policyを保持します。`helper.log` では `scope`、背景指定時の `BACKGROUND requested_khz=… policies=…`、`HELPER_RESTORATION errors=0 child_status=0` を確認します。復元が確認できるまで後続の条件を実行しません。異常時の復旧は[運用手順](OPERATIONS-ja.md)を参照してください。
- `capture.csv` は同じ単調時計上の予定時刻、設定処理（seekとwrite）の直前・直後、観測窓の両端、サイクル差、スレッドCPU時間、読み出し時間を保存します。100 msの連続取得中はファイルに書き込みません。期限を過ぎた要求はまとめて送らず、欠落として記録します。各実行には子プロセスと起動コマンドの時間上限があります。
- `tracking.csv` と `summary.json` は、要求の欠落、書き込んだが有効窓がなかった要求、有効窓があっても±5%の範囲に入らなかった要求、範囲に入った要求を集計します。到達率には方向に対応する要求値ごとの観測可能数と観測不能数を併記します。低・高の追従を比較する場合、先行する要求に追従していたかも時系列で確認します。
- 書き込み完了後から次の実書き込み開始までに完全に収まる有効窓を使います。窓幅、CPU実行時間、カウンタ読み出し時間、PMUの稼働時間で品質を判定します。コアサイクルを窓の実時間で割った平均から推定し、許可されていればRDPMC、利用できなければ継承したperf FDの読み出しを使います。
- 書き込み完了から最初の適合窓の終了までの時間は、この窓による検出時間です。書き込み中に進んだ遷移や窓より短い応答には時間分解能の限界があります。送出スケジュールの限界とCPUの周波数応答を別々に解釈します。

## 短い命令列で200～25 µsの交互要求を測る

`--observer loop` はCPU2上でFTaLaTの依存ADD命令列を連続実行し、サンプルごとにΔTSCと命令列を囲む `CLOCK_MONOTONIC_RAW` の時刻を保存します。CPU0は同じ送出器で予定時刻に要求します。取得中に到達を待つ処理やCSVへの書き込みは行いません。取得は1回100 msで、既存の子プロセスの時間上限と専用バッファの上限を使用します。`--observer pmu` は従来の方式です。

準備節のビルド、読み取り専用の事前確認、既設ヘルパーの確認を済ませます。以下は全非対象policyに1.5 GHzを要求する条件です。共有サーバーではこの変更範囲が許可された実験枠で行います。既定の対象policyだけを変更する場合は `BG=()` とします。FIFO99で過去と比較するときは、固定対照から交互要求まで同じ `RT_PRIORITY=99` を指定します。

```bash
cd "$(git rev-parse --show-toplevel)"
python3 -I -B cpu_identity.py intel-periodic 2
git rev-parse --short HEAD
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/intel-periodic-loop.XXXXXX")
printf 'Run=%s\n' "${OUT##*/}"

BG=(--background-khz 1500000 --background-scope all)
RT_PRIORITY=0
python3 -I -B experiment_intel_periodic.py --check --cpu 2 --observer loop "${BG[@]}"

run_observer() {
  local observer=$1 mode=$2 period=$3 label=$4
  local window=()
  if [[ $observer == pmu ]]; then window=(--window-us 10); fi
  python3 -I -B experiment_intel_periodic.py --cpu 2 \
    --observer "$observer" --mode "$mode" --period-us "$period" \
    --rt-priority "$RT_PRIORITY" "${BG[@]}" "${window[@]}" --run "$OUT/$label"
}
```

`--check` で対象CPUの機種、CPU2、別物理コアの制御CPU、CPU2のSMT相方、`intel_cpufreq` と背景policyの範囲を確認します。Xeon E-2136で全非対象を指定した場合は通常11 policyです。Xeon Gold 6326では過去の測定時にCPU2のSMT相方がなかったため、`sibling` 指定の前に現在の構成を確認します。取得に失敗したら `helper.log` を確認し、[運用手順](OPERATIONS-ja.md)に沿って復元を確認してから再開します。

### 固定対照と校正

1.5 GHzと2.8 GHzを換算式の基準にし、2.2 GHzは独立した検証点にします。各周波数でPMUの10 µs窓と短い命令列を別々に測定します。

```bash
if sudo -v; then
  for point in low mid high; do
    run_observer pmu "fixed-$point" 200 "pmu-$point" &&
    run_observer loop "fixed-$point" 200 "loop-$point" || break
  done
fi

python3 -B analyze_intel_periodic_loop.py calibrate \
  --low "$OUT/loop-low" --mid "$OUT/loop-mid" --high "$OUT/loop-high" \
  --pmu-low "$OUT/pmu-low" --pmu-mid "$OUT/pmu-mid" --pmu-high "$OUT/pmu-high" \
  --out "$OUT/calibration.json"
```

各固定対照では、有効なPMU窓が予定窓の95%以上、その有効窓の95%以上が要求周波数の±5%に入ることを確認します。低・高のPMU中央値と、短い命令列の1 msブロック中央値を使って `ΔTSC = a + b / f` を当てはめます。2.2 GHzの命令列から求めた換算値が実測PMU中央値の±5%を外れた場合は校正を中止します。3点の中央値、換算誤差、取得元を `calibration.json` に保存します。

### Xeon Gold 6326の予備測定

Xeon Gold 6326でも固定対照・校正は同じです。共有サーバーでは対象policyのみ（`BG=()`）と通常優先度（`RT_PRIORITY=0`）で始めます。固定対照を通過したら、下記ループの要求間隔を最初は `2000 1000` にして両方向の追従を確認します。次に `750 500 400 250` で追従が崩れる付近を調べます。その後、比較する場合は `200 100 75 50 25` を追加します。同じ出力ディレクトリで追加測定を行う場合は新しい要求間隔だけを実行し、再解析には別の出力先を指定します。Xeon E-2136と背景要求や優先度をそろえる場合は、許可された範囲で条件を設定し、新しい出力先で固定対照から取り直します。

### 交互要求と作図

200 µsと100 µsは過去のPMU測定との比較、75 µsは上昇方向の確認が難しくなる領域、50 µsと25 µsは前の要求への追従が終わる前に次の要求が来る条件の診断に使います。同じ方向の要求が来る間隔は指定値の2倍です。

```bash
if [[ -s "$OUT/calibration.json" ]] && sudo -v; then
  for P in 200 100 75 50 25; do
    for r in 1 2 3; do
      run_observer loop alternate "$P" "alternate-p${P}-r${r}" || break 2
    done
  done
fi

python3 -B analyze_intel_periodic_loop.py analyze \
  --calibration "$OUT/calibration.json" --trace-slot 20 \
  --out "$OUT/analysis" "$OUT"/alternate-p*-r*
```

`analysis/comparison.csv` と `comparison.svg` は要求間隔・方向別の件数と割合を示します。各取得の出力には `samples.csv`（ΔTSC・換算値・品質）、`tracking.csv`（要求前の性能と到達）、`summary.json`（送出・検出時間の分布）、`trace.svg`（指定した要求と次の要求の時系列）が含まれます。SVGはブラウザーで開けます。選択した要求が欠落した場合は、その取得の時系列を省略します。

各取得の送出を比較する目安は、次の予定枠までの書き込み完了率99%以上、開始遅れのp99が要求間隔の10%以下です。集計では書き込み完了から次の実書き込み開始までに完全に収まるサンプルを使います。要求直前5 µs以内に終了した直近の有効サンプルが前回の書き込み完了より後に始まっていれば、その性能を開始状態とします。反対帯域から目標帯域を確認、要求前から目標帯域、開始状態が不明な到達、帯域内未確認、観測不能、未送出を記録します。

ΔTSCが0のサンプル、実時間が固定対照の最大中央値の3倍を超えたサンプル、換算値が1.425 GHz未満のサンプルは周波数帯の判定から外します。正のΔTSCには短さによる足切りを設けません。換算式の分母が0以下の場合は、時刻とΔTSCを保存し、換算不能（unmappable）と記録します。

2.940 GHzを超える換算値は外挿値として保存します。各目標の±5%で到達を判定するため、上回った値は帯域外として扱います。summary.jsonのabove_high_band_samplesに件数を記録し、trace.svgでは2.940 GHzの位置に紫色の印を表示します。実際の換算値はsamples.csvに残ります。

## 校正データの対応付け

CPUのベンダー、ファミリー、モデル番号、型番、ステッピングと起動IDを測定条件に記録する。CPU2以外を指定した場合も選択したCPUで判定する。固定対照と本測定は同じ起動中に取得する。識別情報のない旧形式は新しい校正には混在させず、再解析には取得当時の版を使う。
