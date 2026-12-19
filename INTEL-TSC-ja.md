# Intel CPUでΔTSCから周波数遷移を2 ms観測する

依存ADDを1,024回実行する間のΔTSCを連続取得し、周波数要求の途中や直後に同じ性能水準が続くかを調べる。版は `intel-tsc-v1`。入口は [experiment_intel_response.py](experiment_intel_response.py)、[測定部](intel_tsc.c)、[解析部](analyze_intel_tsc.py)。使用コミットは下記で保存する。

**共有サーバーでの影響**　全オンラインpolicyの変更が許可された時間帯に限る。全段階で制御CPU、SMT相方を含む非対象CPUに800 MHzを要求するため、他の利用者の処理も遅くなり得る。実効周波数は保証されない。Boost、上下限、CPUのオンライン状態、カーネル設定は変更しない。通常優先度で実行する。

| 機種 | 測定CPUの例 | 校正（100 MHz刻み、各3試行） | 遷移 |
|---|---|---|---|
| Xeon E-2136 / Gold 6326 | CPU 2 | 1.5～2.8 GHzの14点 | 1.5 ↔ 2.8 GHz |
| Core i5-6200U | CPU 1 | 1.5～2.3 GHzの9点 | 1.5 ↔ 2.3 GHz |

## 1. 準備と読み取り専用の確認

以降は同じBashで各節の成功を確認してから次へ進む。失敗したら手順6を確認する。一般ユーザーでビルド、検証、解析する。sudoは既存の権限分離ヘルパーだけに使用する。

```bash
cd "$(git rev-parse --show-toplevel)"
CPU=2                         # Core i5-6200Uでは1
runner=(python3 -I -B experiment_intel_response.py --cpu "$CPU")
(
  set -eu
  test -z "$(git status --porcelain)"
  git pull --ff-only origin main
  git log -1 --oneline
  sha256sum --quiet -c SHA256SUMS
  taskset -pc $$
  "${runner[@]}" --tsc --check
  "${runner[@]}" --window-us 10 --check
  bash plot_results.sh --check
  bash plot_results.sh --offline --check
  bash run_ftalat.sh --self-test
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
)
```

- CPU識別情報、対象の単独policy、`siblings`、別物理コアの `controller_cpu`、affinityと使用許可を照合する。`background_scope` は `all`、`background_requested_khz` は `800000`。対象の要求値と全非対象policyの上下限、周波数表（存在時）、userspaceの利用可否を検査する。TSC版の `window_us=0` は固定窓なしを表す。
- ヘルパーの変更はない。未設置・不一致なら停止し、[ヘルパー更新条件](EPYC9175F-ja.md#3-ヘルパーの一致確認)を参照する。作図にはuv、NumPy、Matplotlibを使用する。空き容量とクォータは1 GiB以上を推奨する。

## 2. PMUによる事前確認

[従来のPMU版](INTEL-RESPONSE-ja.md)を10 µs窓で1回だけ実行する。1.5、2.0、2.1 GHzと高域の固定対照各3試行、上下各10試行で、要求値への追従を別の指標で確認する。この段階だけサイクルカウンタとスレッドCPU時間を使う。以前の5 µs版や他の版の結果は流用できない。

```bash
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/intel-tsc.XXXXXXXX")
printf 'Run=%s\n' "${OUT##*/}"
(
  set -eu
  test -d "$OUT"
  test -z "$(git status --porcelain)"
  git rev-parse HEAD > "$OUT/git-commit.txt"
  sudo -v
  "${runner[@]}" --window-us 10 --allow-all-policies --pilot "$OUT/pmu"
  grep -Fx 'HELPER_RESTORATION errors=0 child_status=0' "$OUT/pmu/helper.log"
  cat "$OUT/pmu/status.json" "$OUT/pmu/summary.json"
)
```

`restored`、`complete`、`ready`、`controls_100mhz_resolved` がすべて真のときだけ進む。TSC版の実行前に起動ID、CPU、設定、ビルド、復元、データハッシュと合否を照合する。各100 MHz点の独立したPMU検証までは行わない。

## 3. ΔTSC予備測定

校正を3巡し、上昇・下降を交互に各10試行測る。全段階で同じ作業ツリーと同じ設定を使う。

```bash
tsc=("${runner[@]}" --tsc --pmu-pilot "$OUT/pmu" --allow-all-policies)
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  sudo -v
  "${tsc[@]}" --pilot "$OUT/pilot"
  grep -Fx 'HELPER_RESTORATION errors=0 child_status=0' "$OUT/pilot/helper.log"
  cat "$OUT/pilot/status.json" "$OUT/pilot/summary.json"
)
```

### 実際に行う操作

1. ヘルパーは全policyのガバナー、上下限と元がuserspaceなら要求値を保存する。userspaceに切り替え、非対象に800 MHzを要求する。対象の書き込み用FD 3だけを渡し、一般ユーザーで測定する。`--no-cycles` でPMUを開かない。
2. 測定スレッドを対象CPU、制御スレッドを別物理コアに固定する。測定前後に両CPUで約30 msの CLOCK_MONOTONIC_RAW に対するTSC増加率を求め、初回の測定CPUとの差が100 ppm未満か検査する。128往復の時刻交換で制御側のTSCを測定側の送受信時刻で挟み、差の許容区間の共通部分が空、または±500 nsに収まらない場合は停止する。時刻差の補正はしない。
3. 制御CPUは開始周波数を要求し、約20 msに0～999 µsのずれを加えて待つ。測定CPUは予定の約201 µs前から依存ADD 1,024回の前後でRDTSCPとLFENCEを使い、開始・終了TSCをメモリに記録する。固定窓、標本ごとの壁時計、スレッドCPU時間、サイクルカウンタの取得はない。
4. 制御CPUは要求処理の直前と直後のTSCを記録する。固定対照は同じ値を再要求する。**要求処理完了を0 µs** とし、2 msを覆うまで記録する。要求処理には文字列整形と書き込み位置の設定も含む。予定から完了まで1 ms超、1試行20,000標本の容量超過などで停止する。
5. 全試行後に一括出力する。ヘルパーは全policyを復元し、測定前後の設定とログを照合する。測定子プロセスは40秒、ヘルパー呼び出しは50秒で終了要求を送る。異常終了時には未出力の記録を失うことがある。復元確認後にuvで集計・作図する。

### 予備測定の判定

- 固定対照の0～2 msに完全に含まれる標本を周波数ごとにまとめる。各中央値に等しい重みを与え、`ΔTSC = a + b/f` を最小二乗で当てはめる。fの単位はMHz。標本ごとに `f = b/(ΔTSC − a)` を計算する。丸めや移動平均は使わない。分母が非正または傾きが非正の場合は推定不能とする。
- 校正には正の傾きb、周波数の上昇に対して厳密に減少する中央値、各試行中央値と各点を1つずつ除外した交差検証の誤差がそれぞれ±25 MHz以内、全隣接点のΔTSCのP5～P95が重ならないことを要求する。±25 MHzは100 MHz間隔の1/4として選んだ暫定基準。要求値に対する整合性を示す。
- 要求処理開始前150 µsを覆い、区間内の標本が50個以上で推定中央値が開始値±5%以内、完了後2 msを覆い区間内に500個以上、全記録中の最大標本長と標本間の最大空白が各10 µs以下を品質条件とする。10 µsの基準は長い観測欠落を検出する目安で、短い割り込みは識別できない。
- 固定全試行と各方向80%以上が品質条件に合格し、校正と分離に成功すれば `ready=true`。採否は観測後に決め、到達の有無で選別しない。自動的な到達時刻の判定は行わない。復元、合否、図を確認してから進む。

## 4. 本測定

同じPMU確認と合格した予備測定を照合し、改めて校正3巡と上昇・下降各100試行を実施する。

```bash
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  sudo -v
  "${tsc[@]}" --run "$OUT/pilot" "$OUT/main"
  grep -Fx 'HELPER_RESTORATION errors=0 child_status=0' "$OUT/main/helper.log"
  cat "$OUT/main/status.json" "$OUT/main/summary.json"
)
```

## 5. 出力と解釈

- `capture.csv` のT行はTSC増加率（tick/µs）、R行は試行ID、開始・目標kHz、初回要求完了、予定、要求処理開始・完了の各TSC、標本数。続く標本行は開始・終了TSC。実行時間はΔTSCを実測増加率で割る。時系列の横軸には各標本の中点を使う。
- `samples.csv` に全標本の相対時刻、ΔTSC、計測区間の時間、推定MHz、`trials.csv` に要求所要時間と品質、`summary.json` に係数、校正と交差検証、方向別合格数を保存する。`calibration.png` は校正曲線。
- 方向別フォルダに周波数、ΔTSC、計測区間の時間をそれぞれ全体・拡大の別画像で出力する。初回は各方向の最初の試行。橙色は要求処理中。`histogram.png` は方向別の全試行（品質不合格も含む）を対象とし、0～2 msに完全に含まれる標本を5 MHz幅で数える。上昇と下降の軸範囲は共通。高速側ほど標本数が多くなり、標本数は滞在時間に比例しない。
- 推定値はADD区間の性能を反映する。区間途中の切替でも中間値が生じる。ΔTSCと推定周波数は同じ情報から得た量で、複数試行の連続した中間段や固定対照と比較しても内部倍率の決定的な証拠にはならない。
- 別の試行を追加描画する例（0始まり、予備測定は0～9、本測定は0～99）。CPU設定の変更はない。

```bash
python3 -I -B experiment_intel_response.py --plot "$OUT/main" --trial 9
```

## 6. エラー・中断・タイムアウト

後続を止める。ヘルパーは子の終了を待ち、変更した全policyの元のガバナーとuserspace要求を復元する。設定差分や復元未確認の間は再実行しない。

```bash
D="$OUT/pilot"   # 失敗した段階に合わせて pmu / pilot / main を選択
cat "$D/helper.log" "$D/status.json"
cat "$D/settings.json" "$D/after.json"
"${runner[@]}" --tsc --check
```

`HELPER_RESTORATION errors=0 child_status=0` と `restored=true` を確認する。異常時はファイルが揃わない場合がある。`Recovery needed` と表示された場合だけ、該当プロセスの終了と保存状態を確認し、表示されたPIDで `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。再度 `--check` の全policiesと `settings.json` のenvironment内のpoliciesを比較する。差分が残る、または復元記録が不明なら管理者に連絡する。
