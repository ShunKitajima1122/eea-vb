# AMD CPUで周波数要求直後から20 msの応答を記録する

CPU2で[遅延測定](EPYC-LATENCY-ja.md)と同じ周波数を使い、3点なら6方向、汎用で2点なら往復2方向の応答を記録する。目標周波数の**書き込み完了を0 µs**とし、要求前5ブロックと要求後20 msの実効周波数・実行時間・ΔTSCを保存する。CPU電源電圧は別コアで並行して読み、同じ時刻に合わせる。全機種で方式は `epyc_trace_v2`、予備は各方向2試行（計12または4試行）、本測定は各方向10試行（計60または20試行）。方向の順序は遅延測定と同じ固定シードで決め、各測定の `plan.txt` に保存する。

**予備・本測定は全CPUの設定変更とCPU2への連続負荷が許可された専用時間帯に限る。** 方向ごとに全policyをuserspaceにし、全体のBoostを一時無効化する。CPU2以外の全論理CPUには共通表から選択した最低値を要求する。一般ユーザー・通常優先度で実行し、全体にsudoを付けない。上下限、SMT、オンライン状態、IRQ、カーネル設定は変更しない。

### 型番を指定しない場合の条件

`--amd-acpi` は AMD x86-64 のCPU2を使い、型番やソケット数を固定しない。下表の4機種もこの入口を使える。機種別オプションとは校正条件が異なるため、予備から本測定まで同じ入口を使う。

- オンラインCPUが0からの連番（CPU2を含む、最大4,096論理CPU）で、各論理CPUに独立した `acpi-cpufreq` policyと `userspace` が必要。SMTは1コア1～2スレッド。相方の番号は実機から読み、周波数ドメインに他のオンラインコアが含まれる場合は停止する。CPU2と別の物理コアをaffinity内に確保する。
- 全policyの表と現在の上下限の共通部分から800 MHz以上の整数MHzを使う。`base_frequency` があれば上限に加え、`scaling_boost_frequencies` の値と、最高値が次点より1 MHzだけ高い場合の最高値を除く。両端から200 MHz以上離れた中間候補のうち中点に最も近い値を選ぶ。同距離なら低い方を選ぶ。中間がなければ両端の往復のみ。両端の差も200 MHz未満なら停止する。
- `constant_tsc`、`nonstop_tsc`、`rdtscp`、`msr`、全体と各policyのBoost制御、各CPUのMSRデバイス、固定PMUイベントを使用する。TSC増加率は実測し、5回の最大差が中央値の1%を超える場合は停止する。読み取り専用チェックでは権限が必要なMSR読み出しやPMUの実動作までは確認できない。
- `amd-pstate`、共有policy、非連続のオンラインCPUなどは対象外。ドライバやCPU構成の自動変更は行わない。複数ソケットでも**全ソケット**に作用する。手順1で対象ホスト、CPU2、相方、制御側の実行範囲、全policy変更の許可、`levels_khz` と方向数を確認する。

### 機種別オプションを使う場合

| 機種 | SMT無効時のCPU範囲とpolicy数 | SMT有効時のCPU範囲とpolicy数 | CPU2の要求周波数（GHz） |
|---|---|---|---|
| EPYC 9175F | 0～15、16 policy | 0～31、32 policy | 共通ACPI表から選択。例 1.50・2.80・4.20 |
| EPYC 7373X | 0～15、16 policy | 0～31、32 policy | 共通ACPI表から選択。例 1.50・2.40・3.05 |
| EPYC 7443P | 0～23、24 policy | 0～47、48 policy | 共通ACPI表から選択。例 1.50・2.20・2.85 |
| EPYC 9124 | 0～15、16 policy | 0～31、32 policy | 共通ACPI表から選択。例 1.50・2.20・3.00 |

- 機種別では1ソケットで全コアが一律に1スレッドまたは2スレッドの構成を使う。各論理CPUに独立した `acpi-cpufreq` policyが必要。周波数ドメインに別の物理コアのオンラインCPUが含まれる場合は停止する。
- 汎用・機種別とも `thread_siblings_list` からCPU2のSMT相方を自動検出する。手順1で `CPU2_sibling` を確認する。相方にも最低値を要求し、制御と電圧読み取りにはCPU2と別の物理コアを使う。相方で動く他の処理は計測に影響し得る。
- `identity.txt` と `settings.txt` に `online_cpus`、`smt`、`cpu2_sibling`（オンラインの相方なしは `-1`）を保存する。予備測定からコア構成や相方の割り当てが変わったら、本測定を停止する。新しい構成で予備測定からやり直す。
- 遅延測定の後に行う場合は、全方向で復元エラー0、測定前後の `cpufreq.txt` の差分なしを確認する。版と結果の場所を控え、新しい `OUT` を用意する。手順1の `levels_khz`、`background_khz`、SMT構成を遅延測定の記録と照合する。
- 20 ms観測では各100標本の前後でPMUとスレッドCPU時間を読み、その外側で壁時計を読む。開始条件は記録後に検査する。目標に到達しても観測を続ける。測定処理と判定方法に違いがあるため、遅延測定の到達時刻と直接同一視しない。

## 1. 機種の選択・事前確認とヘルパーの準備

[取得・更新手順](GIT-SERVER-ja.md)に従い、このリポジトリの `epyc_trace_v2` 対応版を用意する。以下は同じBashで実行し、失敗したら次へ進まない。対象ホストで次のうち**該当する1行だけ**を実行する。

実行前に端末上で対象ホストと利用許可を確認する。リポジトリ内で開始し、結果の保存先を変更する場合は `RESULTS_DIR` にリポジトリ外の絶対パスを指定する。共有するログから端末プロンプト、アカウント名、パス、識別子を除く。

**手順1の最後に共有ヘルパーを照合し、必要なら自動でインストールする。** 更新が許可され、他の測定や未復元状態がないときに実行する。一致時はメッセージを表示してsudoを使わず終了する。不一致時は旧版とSHA256SUMSを `build/helper-backup.XXXXXXXX/` に退避し、未設置時も含めてヘルパーだけをsudoで導入する。更新後の再照合に失敗したら先へ進まない。更新は実験後も残る。[退避と復旧](OPERATIONS-ja.md#epycの共有ヘルパー更新)を参照。

| 機種 | 選択コマンド |
|---|---|
| AMD汎用 | `runner=(bash experiment_adapted.sh --amd-acpi)` |
| EPYC 9175F | `runner=(bash experiment_adapted.sh --epyc9175f)` |
| EPYC 7373X | `runner=(bash experiment_adapted.sh --epyc7373x)` |
| EPYC 7443P | `runner=(bash experiment_adapted.sh --epyc7443p)` |
| EPYC 9124 | `runner=(bash experiment_adapted.sh --epyc9124)` |

読み取り専用の事前確認には `--allow-global` は不要。全機種で手順2・3の実行時にだけ明示する。

### 電圧センサーの選択

下の手順では `export EPYC_VOLTAGE=required` で電圧を必須にする。一般ユーザーが読める[Linux hwmonの電圧入力](https://docs.kernel.org/hwmon/sysfs-interface.html)（`inN_input`、mV）を使う。自動選択ではチップ名とラベルからCPUコア電源の候補を絞り、候補が1個で0 mV超、2,000 mV以下の場合に使う。電圧入力の有無はマザーボードやドライバにも依存する。事前確認で表示される `chip`、`label`、`path` が対象機のCPU電源に対応することを確認する。電圧の設定変更やドライバの追加は行わない。

- 候補が複数ある場合などは、配線や機器資料でCPU電源と確認した入力に限り、下の設定を例のように `export EPYC_VOLTAGE=/sys/class/hwmon/hwmon3/in0_input` に置き換える。番号は起動ごとに変わり得る。複数ソケットではCPU2が属するソケットの入力を指定する。センサーを特定できない場合はここで止める。
- 従来どおり電圧が取得できない機器で周波数測定を続ける場合は `export EPYC_VOLTAGE=auto`（変数未設定時の既定）を使う。取得不能なら理由を保存し、電圧は欠測にする。周波数や要求VIDからの推定値は使わない。
- **1 msは読み取りの目標間隔。** センサーの更新周期は別に確認する。`update_interval_ms` または `update_interval_us` が20 ms以上、あるいは不明な場合は警告する。CPU電源が複数コアで共有されている場合、値には他コアの動作も反映される。センサーが返す値からCPU2単独の電圧や電圧遷移時刻は確定できない。

```bash
export EPYC_VOLTAGE=required
cd "$(git rev-parse --show-toplevel)"
# 汎用ではCPU名を読み、機種別では指定した型番を使う。例 epyc9175f-20ms.XXXXXXXX
cpu_tag=${runner[2]#--}
if [[ $cpu_tag == amd-acpi ]]; then
  cpu_tag=$(python3 -I -B cpu_identity.py amd-acpi 2 --slug)
fi
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/${cpu_tag:?CPU名の取得に失敗}-20ms.XXXXXXXX")
printf 'Run=%s\n' "${OUT##*/}"
(
  set -eu
  test -d "$OUT"
  test -z "$(git status --porcelain)"
  git log -1 --oneline
  git rev-parse HEAD > "$OUT/git-commit.txt"
  taskset -pc $$
  "${runner[@]}" --trace-20ms-check
  bash production_cpu_preflight.sh --cpu 2 --out "$OUT/pre"
  cat "$OUT/pre/cpufreq.txt"
  cat /sys/devices/system/clocksource/clocksource0/current_clocksource
  bash plot_results.sh --check
  bash plot_results.sh --offline --check
  bash build_adapted_ftalat.sh
  bash run_ftalat.sh --self-test --install-helper
)
```

`--trace-20ms-check` は読み取り専用。CPU2の機種名・ベンダー・family・model、表のオンラインCPU範囲、CPU2と制御用CPUのaffinity、単独policy、SMT相方、`acpi-cpufreq`、userspace、周波数表、上下限、チェックサムを確認する。CPU設定の変更は手順2から。手順1で共有ファイルを変更するのはヘルパーの導入時だけ。初回作図にはuvとネットワークが必要。

機種別指定では1ソケットと全policy、各CPUの `/dev/cpu/N/msr` を確認する。全4機種で全policyの `scaling_available_frequencies` の共通部分から、1,000 MHz以上かつ機種上限（9175Fは4,200 MHz、7373Xは3,050 MHz、7443Pは2,850 MHz、9124は3,000 MHz）以下の整数MHzを抽出する。最低・最高とその中点に最も近い内側の1点を選ぶ。同距離なら低い方を使う。最低は2,000 MHz以下、最高は2,800 MHz以上、隣接差は200 MHz以上が必要。3点を選べない場合や要求がpolicyの上下限を外れる場合は停止する。

## 2. 各方向の予備測定

全モードで手順1の `runner` を使う。`$OUT/check` と手順3の `$OUT/response` はプログラムが新規作成する。事前に作成しない。

```bash
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  "${runner[@]}" --allow-global --trace-20ms-pilot "$OUT/check"
  diff -u "$OUT/check/"{before,after}/cpufreq.txt
  grep -qx 'state=complete' "$OUT/check/comparison-status.txt"
  cat "$OUT/check/plan.txt"
  for d in "$OUT"/check/trace-20ms-pilot/*; do
    grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$d/helper.log"
    grep -qx 'BOOST_RESTORATION errors=0' "$d/helper.log"
    diff -u "$OUT/check/before/cpufreq.txt" "$d/after/cpufreq.txt"
    cat "$d/trace-trials.csv" "$d/voltage-status.json"
    if [[ -f "$d/voltage-trials.csv" ]]; then cat "$d/voltage-trials.csv"; fi
    echo "${d##*/}/trace-frequency.png"
  done
)
```

電圧の読み取り件数、欠測、最大間隔を確認する。大きな欠測や説明できない開始値・終盤値があれば本測定を保留する。復元に失敗した場合や設定差分が残る場合は手順5を参照する。

### 予備測定の合格条件

各方向の復元後にその方向の2試行を検査し、本測定開始前に全予備試行を再検査する。各試行で以下の条件をすべて満たす必要がある。失敗したら本測定を保留し、該当方向の `probe.csv`、エラーに表示された試行番号と測定値、復元ログを確認する。

- 要求前5ブロック中4個以上が有効で、各実効MHzが開始値の±5%以内。
- 要求後18～20 msに有効10ブロック以上。その実効MHz中央値が目標値の±5%以内。
- 0～20 msの有効ブロック合計時間が90%以上。無効ブロックと観測区間の両端を含め、有効な観測がない連続時間は最大250 µs。1.5 GHzでは1ブロックが約94 µsあるため、無効ブロック1個（最長200 µs）とその前後の隙間までを許容する。

`quality_failures` は不合格の条件を示す。最長の欠測区間の始点と終点は `unobserved_begin_us`、`unobserved_end_us` に記録する。時刻の単位は要求完了からのµs。不合格時は元の結果を残し、復元を確認してから手順1で新しい `OUT` を用意する。以前の上限100 µsで停止した場合も、新版で手順1・2をやり直す。旧版の予備測定を新しい閾値で合格扱いにしない。

本測定でも各試行の `quality_ok`、`start_hits`、`max_unobserved_us` などを `trace-trials.csv` に残す。終盤の未到達などを事後に除外せず、図と併せて確認する。

## 3. 本測定と作図

```bash
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  D="$OUT/response"
  "${runner[@]}" --allow-global --trace-20ms "$OUT/check" "$D"
  grep -qx 'state=complete' "$D/comparison-status.txt"
  diff -u "$D/"{before,after}/cpufreq.txt
  for d in "$D"/trace-20ms/*; do
    grep -qx 'BOOST_RESTORATION errors=0' "$d/helper.log"
    grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$d/helper.log"
    grep -E '^(CONTROLLER|MEASUREMENT|TRACE_COMPLETE|BOOST_RESTORATION|HELPER_RESTORATION)' "$d/helper.log"
    diff -u "$D/before/cpufreq.txt" "$d/after/cpufreq.txt"
    cat "$d/trace-trials.csv" "$d/voltage-status.json"
    if [[ -f "$d/voltage-trials.csv" ]]; then cat "$d/voltage-trials.csv"; fi
    (cd "$d" && printf '%s\n' trace-*.png)
  done
)
```

1. 予備確認の版・起動ID・設定・復元結果を照合する。全機種で全方向の予備記録と電圧入力の一致も再検査する。CPU2でTSC増加率を約200 msずつ5回測る。最大と最小の差が中央値の1%以内、中央値が9175Fで4,200 tick/µsの±0.5%、7373Xで3,050、7443Pで2,850、9124で3,000 tick/µsの各±2%以内であることを確認する。汎用は100～10,000 tick/µsの実測値を使う。
2. 電圧取得時は一般ユーザーの別プロセスを測定コア以外に固定し、読み取りの前後をCLOCK_MONOTONIC_RAWで記録する。権限分離ヘルパーは測定コア以外で方向ごとに監督する。全policyのガバナー・上下限・元がuserspaceの場合の要求値とBoostの状態を保存し、Boostを無効にして各CPUのMSRで確認する。各policyをuserspaceにして背景CPUに最低値を要求する。一般ユーザーの測定子はCPU2に固定され、FD 3で周波数を要求し、FD 4で自身のコアサイクル数を読む。
3. 遅延測定のC方式と移動平均は適用しない。試行ごとにCPU2へ開始値を要求し、40 ms＋0～999 µsの負荷をかける。追加時間は `helper.log` の `GRID_WAIT` に記録する。設定の検査後、要求前5ブロックを記録する。
4. 目標の書き込み開始・完了をCLOCK_MONOTONIC_RAWで記録する。**書き込み完了を0 µs**とし、直後から終了が20 ms以上になる最初のブロックまで測る。書き込み中は観測できない。1ブロックは依存ADD 1,024回のΔTSCを100標本。初回到達の検出、到達後の待機、試行の採否判定や補充は行わない。
5. 方向ごとに全試行終了後に生データを書き出し、ヘルパーが設定を復元する。終了状態・復元ログ・設定差分・試行数・記録範囲の検査に失敗すると次の方向は実行しない。電圧必須時は読み取りエラーまたは要求後の有効な電圧が0件の試行があれば、復元を確認して停止する。各測定子の上限は120秒。電圧の読み取り開始は方向ごとに最大125秒・125,000回。共通入口では30分経過後に次の方向を開始しない。全方向の復元確認後、uvでオフライン作図する。

## 4. 図とCSVを読む

`1500-to-2400` などの方向別ディレクトリ（計6または2個）に各図のPNG・SVGを保存する。周波数・実行時間・ΔTSCの図の横軸は要求完了からの時間で、主目盛1 ms。負の時刻は要求前。灰色は有効ブロックの中点、橙は試行0、青は100 µs区間の中央値（本測定5試行以上、予備2試行）。欠測を補間しない。

| ファイル | 内容 |
|---|---|
| `trace-frequency` | コアサイクル増分÷スレッドCPU時間（µs）で求めた実効MHz。破線は開始・目標の要求値 |
| `trace-20ms` | ADD列の平均実行時間（ns）。平均ΔTSCを`--epyc9175f` では4.2 tick/ns、その他の入口では実測のTSC増加率で割る |
| `trace-ticks` | ADD列のΔTSC中央値。9175Fで観測した42 tick刻みは他の入口で仮定しない |
| `trace-latency-ticks` | ブロック内の中央値の2倍を超えるΔTSCを取り除き、90標本以上残った場合の平均。CSVの `latency_ticks` は200 µs超または標本不足で空欄。図と100 µs集計には有効ブロックだけを使う |
| `probe.csv` | 要求開始・完了、ブロック開始・終了の絶対ns、スレッドCPU時間差、サイクル数、生ΔTSC各100個。ブロック−5～−1は要求前 |
| `trace-blocks.csv` | 相対µs、隙間、実効MHz（`cycles_per_thread_us`）、実行時間、ΔTSC、valid |
| `trace-trials.csv` | 書き込み時間、最初の観測時刻、最終時刻、最大の隙間、有効時間割合、開始・終盤の実効MHz中央値 |
| `trace-100us.csv` | 0～20 msの200区間。中点で分類し、各試行内の中央値から試行間中央値を求める。欠測は空欄 |

### 電圧の記録

- `voltage-source.json` に入力パス、センサー名、ラベル、更新周期の申告値と選択状態を保存する。`voltage-raw.csv` は方向全体の読み取り開始・終了の絶対ns、電圧（mV）、エラーを保持する。
- `trace-voltage.csv` は試行番号、要求完了時刻、相対開始・終了・中点（µs）、電圧（mV）を含む。読み取り全体が要求完了の5 ms前から書き込み開始まで、または完了から20 ms後までに収まるものだけを用いる。書き込みや境界をまたぐ読み取りは除外する。`trace-voltage.png` とSVGの点は読み取り中点に置く。センサー内部の変換時刻は不明。補間しない。
- `voltage-trials.csv` で要求後の件数、異なるmV値の数、初回・最終中点、両端を含む最大間隔（µs）を確認する。`voltage-status.json` の `recorded` は全試行で要求後に1件以上かつ読み取りエラーなし、`partial` はエラーまたは欠測試行あり、`unavailable` は入力なしを表す。全点同値でもセンサーの更新を確認できなければ電圧一定とは判断できない。入力がなければ電圧CSVと図は生成しない。

- `voltage-status.json` の `declared_interval_us` と `warnings` を確認する。更新周期が不明または1 ms以上、要求後2点未満、最大間隔2 ms超、全試行で試行内変化が見えない場合に注意を促す。`recorded` でも約1 msの遷移を分解できる保証はない。電圧遷移の分析には、更新周期と実際の読み取り間隔が対象の遷移時間に対して十分短いことを別途確認する。

### 周波数ブロックの扱い

`valid=1` はスレッドCPU時間と壁時計時間の比が0.90～1.05、サイクル数が正、長さ200 µs以下、終了が20 ms以内。壁時計の区間はPMUとスレッドCPU時間の読み取りを内側に含むため、読み取りの隣で起きた割り込みは両方の時間に入る。境界をまたぐ最終ブロックも生データには残す。全機種でPMUイベントを固定し、ブロック中の有効時間と実行時間の増分が異なると停止する。

要求前に有効3ブロック以上、18～20 msに有効10ブロック以上あり、各中央値が対応する要求値の±5%内なら、それぞれ `start_ok`、`tail_ok` が1になる。診断用で試行の除外には使わない。`state=complete` は取得・復元・形式検査の完了を示す。実効MHzは読出し境界のずれを含む区間平均で、PLLの切替時刻は確定できない。

作図だけが失敗した場合や旧版の20 ms記録を再集計する場合は `bash plot_results.sh --offline "$OUT/response"` を実行する。生データを保持し、派生CSVと図を更新する。

## 5. 中断・異常時

エラー・中断・タイムアウト時もヘルパーの復元終了を待つ。直近の `helper.log`、`before/cpufreq.txt`、該当段階または方向の `after/cpufreq.txt` を確認する。全機種でBoostの復元も確認する。`Recovery needed` が出た場合に限り、当該ヘルパーの終了と保存状態を確認し、表示されたPIDで `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。差が残る場合は再開せず管理者に連絡する。

```bash
D="$OUT/check"  # 本測定時は "$OUT/response"
bash production_cpu_preflight.sh --cpu 2 --out "$OUT/recovered"
diff -u "$D/before/cpufreq.txt" "$OUT/recovered/cpufreq.txt"
```

## 旧コマンドとの対応

旧版のCPU2限定測定、7373Xの `--match-latency`、機種や予備結果を省略する入口は廃止した。以前の結果は再作図できる。旧版・遅延測定・9175Fの定常確認の結果は本測定の前提に使えない。全機種でこの版の手順2から得た予備結果を使う。
