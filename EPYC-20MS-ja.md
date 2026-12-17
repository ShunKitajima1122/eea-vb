# EPYC 9175F・7373X・7443Pで周波数要求直後から20 msの応答を記録する

CPU2で高域から低域（forward）、低域から高域（reverse）の順に各10試行を行う。目標周波数の書き込み完了を0 µsとし、要求前5ブロックと要求後20 msの実効周波数・実行時間・ΔTSCを記録する。CPU電源電圧は別のCPUで並行して読み、同じ要求完了時刻に合わせる。最初に機種を選び、3機種で同じ手順1～3を実行する。

| 条件 | EPYC 9175F | EPYC 7373X | EPYC 7443P |
|---|---|---|---|
| オンラインCPU | 0～15 | 0～15 | 0～23（SMT有効の構成は拒否） |
| 方式 | `request_trace_v1` | `epyc7373x_trace_v1` | `epyc7443p_trace_v1` |
| 要求値 | 1.5 ↔ 2.8 GHz | CPU2のACPI表から選択。例 1.5 ↔ 3.05 GHz | CPU2のACPI表から選択。例 1.5 ↔ 2.85 GHz |
| 変更範囲 | 全16 policyをuserspaceに変更。非対象15 CPUに1.5 GHzを要求し、全体のBoostを一時無効化 | policy2だけをuserspaceに変更。他CPUとBoostは現状維持 | policy2だけをuserspaceに変更。他CPUとBoostは現状維持 |
| 手順2の予備確認 | 2.8 → 1.5 → 2.8 GHzで定常状態とMSRを照合 | 本測定と同じ20 ms記録を各方向2試行 | 本測定と同じ20 ms記録を各方向2試行 |
| 実効周波数の図 | `trace-cycles.png` | `trace-frequency.png` | `trace-frequency.png` |

**9175Fの手順2・3は全CPUの変更が許可された専用時間帯に限る。** 7373X・7443PではCPU2の負荷・設定変更が許可された時間帯に実行する。3機種とも一般ユーザー・通常優先度で行い、全体にsudoを付けない。上下限、SMT、オンライン状態、IRQ、カーネル設定は変更しない。要求幅、Boost、他CPUの条件が機種によって異なるため、観測差にはこれらの影響も含まれる。

## 1. 機種の選択と読み取り専用の確認

[取得・更新手順](GIT-SERVER-ja.md)に従い `ShunKitajima1122/eea-vb` のmainを取得する。以下は同じBashで実行し、失敗したら次へ進まない。対象ホストで次のうち**該当する1行だけ**を実行する。

| 機種 | 選択コマンド |
|---|---|
| EPYC 9175F（全CPUへの変更が許可された場合） | `runner=(bash experiment_adapted.sh --epyc9175f --allow-global)` |
| EPYC 7373X（CPU2限定） | `runner=(bash experiment_adapted.sh --epyc7373x)` |
| EPYC 7443P（CPU2限定） | `runner=(bash experiment_adapted.sh --epyc7443p)` |

9175Fの読み取り専用確認だけなら `bash experiment_adapted.sh --epyc9175f --trace-20ms-check` を使える。`--allow-global` は予備確認と本測定に必要。事前確認で設定が変わることはない。

### 電圧センサーの選択

下の手順では `export EPYC_VOLTAGE=required` で電圧を必須にする。一般ユーザーが読める[Linux hwmonの電圧入力](https://docs.kernel.org/hwmon/sysfs-interface.html)（`inN_input`、mV）を使う。自動選択ではチップ名とラベルからCPUコア電源の候補を絞り、候補が1個で0 mV超、2,000 mV以下の場合に使う。事前確認で表示される `chip`、`label`、`path` が対象機のCPU電源に対応することを確認する。電圧の設定変更やドライバの追加は行わない。

- 候補が複数ある場合などは、配線や機器資料でCPU電源と確認した入力に限り、下の設定を例のように `export EPYC_VOLTAGE=/sys/class/hwmon/hwmon3/in0_input` に置き換える。番号は起動ごとに変わり得る。センサーを特定できない場合はここで止める。
- 従来どおり電圧が取得できない機器で周波数測定を続ける場合は `export EPYC_VOLTAGE=auto`（変数未設定時の既定）を使う。取得不能なら理由を保存し、電圧は欠測にする。周波数や要求VIDからの推定値は使わない。
- **1 msは読み取りの目標間隔。** センサーの更新周期は別に確認する。`update_interval_ms` または `update_interval_us` が20 ms以上、あるいは不明な場合は警告する。CPU電源が複数コアで共有されている場合、値には他コアの動作も反映される。センサーが返す値からCPU2単独の電圧や電圧遷移時刻は確定できない。

```bash
export EPYC_VOLTAGE=required
cd ~/eea/v-b/eea-vb
mkdir -p "$HOME/eea/v-b/results"
OUT=$(mktemp -d "$HOME/eea/v-b/results/epyc-20ms.XXXXXXXX")
printf 'OUT=%s\n' "$OUT"
(
  set -eu
  test -d "$OUT"
  test -z "$(git status --porcelain)"
  git log -1 --oneline
  git rev-parse HEAD > "$OUT/git-commit.txt"
  hostname
  taskset -pc $$
  "${runner[@]}" --trace-20ms-check
  bash production_cpu_preflight.sh --cpu 2 --out "$OUT/pre"
  cat "$OUT/pre/cpufreq.txt"
  cat /sys/devices/system/clocksource/clocksource0/current_clocksource
  bash plot_results.sh --check
  bash plot_results.sh --offline --check
  bash run_ftalat.sh --self-test
  bash build_adapted_ftalat.sh
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
)
```

`--trace-20ms-check` は読み取り専用。CPU2の機種名・ベンダー・family・model、表のオンラインCPU範囲、CPU2と制御用CPUのaffinity、単独policy、SMT相方、`acpi-cpufreq`、userspace、周波数表、上下限、チェックサムを確認する。後続の準備でもCPU設定は変更しない。初回作図にはuvとネットワークが必要。

- **9175F** では全16 policyを検査し、各CPUの `/dev/cpu/N/msr` を確認する。20 ms測定で4.2 GHzの要求は行わない。
- **7373X・7443P** では1ソケット、SMT無効、7373Xは16コア、[7443P](https://www.amd.com/en/products/processors/server/epyc/7003-series/amd-epyc-7443p.html)は24コアを想定し、CPU2のpolicyを検査する。ACPI表の1,000 MHzから機種ごとの上限（7373Xは3,050 MHz、7443Pは2,850 MHz）までの整数MHzから最低・最高を選ぶ。低域は2,000 MHz以下、高域は2,800 MHz以上が必要。実際に使う2点を `endpoints_khz` で確認する。

### 1a. 既設ヘルパーと一致しない場合

`cmp` の不一致や未設置時は測定を止める。コンパイラ更新によって同一ソースでもバイナリが異なる場合がある。次のコマンドと[ヘルパーの確認・更新手順](EPYC9175F-ja.md#3-ヘルパーの一致確認)を参照する。管理者が更新を許可し、使用中の実験や未復元の状態がなく、旧版を保管した場合だけ更新する。完全一致を確認するまで測定しない。

```bash
sha256sum build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
readelf -p .comment build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
```

## 2. 機種別の予備確認

3機種とも手順1の `runner` を使う。`$OUT/check` と手順3の `$OUT/response` はプログラムが新規作成する。事前に作成しない。

```bash
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  "${runner[@]}" --trace-20ms-pilot "$OUT/check"
  diff -u "$OUT/check/"{before,after}/cpufreq.txt
  if [[ -f "$OUT/check/msr-check.txt" ]]; then
    grep -E 'STATIC_STAGE|STATIC_CHECK|RESTORATION' "$OUT/check/helper.log"
    cat "$OUT/check/msr-check.txt"
  else
    grep -qx 'state=complete' "$OUT/check/comparison-status.txt"
    for d in "$OUT"/check/trace-20ms-pilot/{forward,reverse}; do
      cat "$d/trace-trials.csv" "$d/voltage-status.json"
      if [[ -f "$d/voltage-trials.csv" ]]; then cat "$d/voltage-trials.csv"; fi
      echo "$d/trace-frequency.png"
    done
  fi
)
```

- **9175F** では `experiment_background_low.sh --check` を実行する。各段階で1秒待機後、300 ms窓を10回測る。負荷上限25秒、MSR監視20秒。各段階9/10窓以上、STATIC_CHECKとMSR_STATIC_CHECKのpass=1、Boost・policyの復元エラー0を確認する。
- **7373X・7443P** では電圧の読み取り件数、欠測、最大間隔を確認する。さらに要求前・終盤に十分な有効ブロックがあり、実効MHzの変化を観測できるか確認する。大きな欠測や説明できない開始値・終盤値があれば本測定を保留する。

全機種で復元に失敗した場合や設定差分が残る場合は手順5を参照する。[9175Fの校正あり測定](EPYC9175F-GRID-ja.md)や[周波数差の測定](EPYC9175F-SWEEP-ja.md)を行う場合はここで元の手順書に戻る。

## 3. 本測定と作図

```bash
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  D="$OUT/response"
  "${runner[@]}" --trace-20ms "$OUT/check" "$D"
  grep -qx 'state=complete' "$D/comparison-status.txt"
  diff -u "$D/"{before,after}/cpufreq.txt
  for d in "$D"/trace-20ms/{forward,reverse}; do
    grep -E '^(CONTROLLER|MEASUREMENT|TRACE_COMPLETE|BOOST_RESTORATION|HELPER_RESTORATION)' "$d/helper.log"
    diff -u "$D/before/cpufreq.txt" "$d/after/cpufreq.txt"
    cat "$d/trace-trials.csv" "$d/voltage-status.json"
    if [[ -f "$d/voltage-trials.csv" ]]; then cat "$d/voltage-trials.csv"; fi
    ls "$d"/trace-*.png
  done
)
```

1. 予備確認の版・起動ID・設定・復元結果を照合する。7373X・7443Pでは両方向の予備記録と電圧入力の一致も再検査する。CPU2でTSC増加率を約200 msずつ5回測る。最大と最小の差が中央値の1%以内、中央値が9175Fで4,200 tick/µsの±0.5%、7373Xで3,050、7443Pで2,850 tick/µsの各±2%以内であることを確認する。
2. 電圧を記録する場合、一般ユーザーの別プロセスをaffinity内のCPU2以外のCPUに固定し、センサー読み取りの前後をCLOCK_MONOTONIC_RAWで記録する。方向ごとに権限分離ヘルパーがCPU2以外の使用可能なCPUで監督する。対象policyのガバナー・上下限・元がuserspaceの場合の要求値を保存し、9175FではBoostも保存する。表の条件を適用し、CPU2をuserspaceにして許容される最低値を要求する。一般ユーザーの測定子がCPU2に固定され、FD 3で周波数を要求し、FD 4で自身のコアサイクル数を読む。
3. 1試行ごとに開始側を要求する。9175Fでは実測が開始値の±5%内に入るまで最長5秒待つ。7373X・7443PではBoostによる超過も含めて開始状態を記録するため、この待機を行わない。続いて3機種とも30 ms負荷をかけ、要求前5ブロックを記録する。
4. 目標の書き込み開始・完了をCLOCK_MONOTONIC_RAWで記録する。**書き込み完了を0 µs**とし、直後から終了が20 ms以上になる最初のブロックまで測る。書き込み中は観測できない。1ブロックは依存ADD 1,024回のΔTSCを100標本。初回到達の検出、到達後の待機、試行の採否判定や補充は行わない。
5. 方向ごとに全試行終了後に生データを書き出し、ヘルパーが設定を復元する。終了状態・復元ログ・設定差分・試行数・記録範囲の検査に失敗すると次の方向は実行しない。電圧必須時は読み取りエラーまたは要求後の有効な電圧が0件の試行があれば、復元を確認して停止する。各測定子の上限は120秒。電圧の読み取り開始は方向ごとに最大125秒・125,000回。共通入口では30分経過後に次の方向を開始しない。両方向の復元確認後、uvでオフライン作図する。

## 4. 図とCSVを読む

方向別の `forward`、`reverse` に各図のPNG・SVGを保存する。周波数・実行時間・ΔTSCの図の横軸は要求完了からの時間で、主目盛1 ms、副目盛0.25 ms。負の時刻は要求前。灰色は有効ブロックの中点、橙は試行0、青は100 µs区間の中央値（本測定5試行以上、7373X・7443Pの予備2試行）。欠測を補間しない。

| ファイル | 内容 |
|---|---|
| `trace-cycles`（9175F）／`trace-frequency`（7373X・7443P） | コアサイクル増分÷スレッドCPU時間（µs）で求めた実効MHz。破線は開始・目標の要求値 |
| `trace-20ms` | ADD列の平均実行時間（ns）。平均ΔTSCを9175Fでは4.2 tick/ns、7373X・7443Pでは実測のTSC増加率で割る |
| `trace-ticks` | ADD列のΔTSC中央値。9175Fで観測した42 tick刻みは7373X・7443Pで仮定しない |
| `probe.csv` | 要求開始・完了、ブロック開始・終了の絶対ns、スレッドCPU時間差、サイクル数、生ΔTSC各100個。ブロック−5～−1は要求前 |
| `trace-blocks.csv` | 相対µs、隙間、実効MHz（`cycles_per_thread_us`）、実行時間、ΔTSC、valid。9175Fには1638・1680 tickの出現数も含む |
| `trace-trials.csv` | 書き込み時間、最初の観測時刻、最終時刻、最大の隙間、有効時間割合、開始・終盤の実効MHz中央値 |
| `trace-100us.csv` | 0～20 msの200区間。中点で分類し、各試行内の中央値から試行間中央値を求める。欠測は空欄 |

### 電圧の記録

- `voltage-source.json` に入力パス、センサー名、ラベル、更新周期の申告値と選択状態を保存する。`voltage-raw.csv` は方向全体の読み取り開始・終了の絶対ns、電圧（mV）、エラーを保持する。
- `trace-voltage.csv` は試行番号、要求完了時刻、相対開始・終了・中点（µs）、電圧（mV）を含む。読み取り全体が要求完了の5 ms前から書き込み開始まで、または完了から20 ms後までに収まるものだけを用いる。書き込みや境界をまたぐ読み取りは除外する。`trace-voltage.png` とSVGの点は読み取り中点に置く。センサー内部の変換時刻は不明。補間しない。
- `voltage-trials.csv` で要求後の件数、異なるmV値の数、初回・最終中点、両端を含む最大間隔（µs）を確認する。`voltage-status.json` の `recorded` は全試行で要求後に1件以上かつ読み取りエラーなし、`partial` はエラーまたは欠測試行あり、`unavailable` は入力なしを表す。全点同値でもセンサーの更新を確認できなければ電圧一定とは判断できない。入力がなければ電圧CSVと図は生成しない。

### 周波数ブロックの扱い

`valid=1` はスレッドCPU時間と壁時計時間の比が0.90～1.05、サイクル数が正、長さ200 µs以下、終了が20 ms以内。境界をまたぐ最終ブロックも生データには残す。7373X・7443PではPMUイベントを固定し、ブロック中の有効時間と実行時間の増分が異なると停止する。

要求前に有効3ブロック以上、18～20 msに有効10ブロック以上あり、各中央値が対応する要求値の±5%内なら、それぞれ `start_ok`、`tail_ok` が1になる。診断用で試行の除外には使わない。`state=complete` は取得・復元・形式検査の完了を示す。実効MHzは読出し境界のずれを含む区間平均で、PLLの切替時刻は確定できない。

作図だけが失敗した場合や旧版の20 ms記録を再集計する場合は `bash plot_results.sh --offline "$OUT/response"` を実行する。生データを保持し、派生CSVと図を更新する。

## 5. 中断・異常時

エラー・中断・タイムアウト時もヘルパーの復元終了を待つ。直近の `helper.log`、`before/cpufreq.txt`、該当段階または方向の `after/cpufreq.txt` を確認する。9175FはBoostの復元も確認する。`Recovery needed` が出た場合に限り、当該ヘルパーの終了と保存状態を確認し、表示されたPIDで `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。差が残る場合は再開せず管理者に連絡する。

```bash
D="$OUT/check"  # 本測定時は "$OUT/response"
bash production_cpu_preflight.sh --cpu 2 --out "$OUT/recovered"
diff -u "$D/before/cpufreq.txt" "$OUT/recovered/cpufreq.txt"
```

## 旧コマンドとの対応

旧版の9175F用 `bash experiment_background_low.sh --check "$OUT/check"` と `bash experiment_adapted.sh --trace-20ms "$OUT/check" "$OUT/response"` は引き続き使用できる。旧版の7373X用 `bash experiment_adapted.sh --epyc7373x --trace-20ms "$OUT/response"` は予備結果を指定しない形式で、予備結果の自動照合を行わない。新規取得では手順1～3を推奨する。
