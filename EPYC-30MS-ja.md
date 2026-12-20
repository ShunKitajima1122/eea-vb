# AMD CPUで周波数要求直後から30 msの応答を記録する

CPU2で [遅延測定](EPYC-LATENCY-ja.md) と同じ周波数を使い、3点なら6方向、2点なら往復2方向の応答を記録する。目標周波数の **書き込み完了を0 µs** とし、要求前5ブロックと要求後30 msの推定周波数・実行時間・ΔTSCを保存する。CPU電源電圧は別コアで並行して読み、同じ時刻に合わせる。全機種で方式は `amd_trace_v3` 、予備は各方向2試行（計12または4試行）、本測定は各方向10試行（計60または20試行）。方向の順序は遅延測定と同じ固定シードで決め、各測定の `plan.txt` に保存する。

**予備・本測定は全CPUの設定変更とCPU2への連続負荷が許可された専用時間帯に限る。** 方向ごとに全policyをuserspaceにし、全体のBoostを一時無効化する。CPU2以外の全論理CPUには共通表から選択した最低値を要求する。一般ユーザー・通常優先度で実行し、全体にsudoを付けない。上下限、SMT、オンライン状態、IRQ、カーネル設定は変更しない。

### 両実験に共通する実行条件

CPU2の型番・family・modelは記録用で、実行可否や測定条件の選択には使わない。全AMD CPUで同じ検査を行う。次の条件を満たせなければ停止し、ドライバやCPU構成を自動変更しない。

| 確認対象 | 必要な条件 |
|---|---|
| CPU2 | Linux上の `AuthenticAMD` 。 `lm` 、 `constant_tsc` 、 `nonstop_tsc` 、 `rdtscp` 、 `msr` がある |
| オンラインCPU | 0から始まる連番でCPU2を含む。最大4,096論理CPU。ソケット数とコア数は実機から取得する |
| SMTと実行範囲 | 1コア1～2スレッド。 `thread_siblings_list` が相互に一致し、相方のソケット・コア番号も一致する。affinity内にCPU2と、別の物理コアの制御用CPUが必要 |
| CPUFreq | 各論理CPUに独立した `acpi-cpufreq` policyと `userspace` がある。 `affected_cpus` と `related_cpus` は自身のみ。 `freqdomain_cpus` に自身以外を含めるのはオンラインのSMT相方とオフライン確認済みCPUのみ |
| 制御と計測 | 全体および各policyのBoost制御、各CPUの `/dev/cpu/N/msr` 、固定して使えるPMUサイクルイベントが必要。読み取り専用チェックではMSRの実読出しとPMUの動作までは分からない |

**要求周波数の選び方** [計画生成処理](grid_sweep.py) は、全ソケットの全policyに対して次の順で候補を絞る。

1. 各 `scaling_available_frequencies` から、最高値が次点よりちょうど1 MHz高い場合はその最高値を除き、 `scaling_boost_frequencies` があれば掲載値も除く。
2. 現在の `scaling_min_freq` 以上、 `scaling_max_freq` 以下で、 `base_frequency` があればそれ以下に限定する。800 MHz以上10,000 MHz未満の整数MHzだけを残し、全policyで共通する値を取る。
3. 最低・最高の差が200 MHz未満、または2点未満なら停止する。両端からそれぞれ200 MHz以上離れた内側の候補から、中点に最も近い1点を選ぶ。同距離なら低い方を選ぶ。内側の候補がなければ両端だけを使う。

| 選択した周波数 | 測定する方向 | CPU2以外への要求 |
|---|---|---|
| 低・中・高 | 低↔中、中↔高、低↔高の計6方向 | 全方向で低 |
| 低・高 | 低↔高の計2方向 | 全方向で低 |

手順1で対象ホストと許可範囲、 `levels_khz` 、 `background_khz` 、方向数、 `CPU2_sibling` を確認する。SMT相方も最低値を要求するが、そこで動く別の処理は結果に影響し得る。複数ソケットでは **全ソケット** に作用する。 `amd-pstate` 、共有policy、非連続のオンラインCPUは対象外。

遅延測定の後に行う場合は、全方向で復元エラー0、測定前後の `cpufreq.txt` の差分なしを確認する。新しい `OUT` を用意し、手順1の周波数とSMT構成を遅延測定の記録と照合する。両実験の違いは [実験プログラムが行う操作](#4-実験プログラムが行う操作) に示す。

## 1. 事前確認とヘルパーの準備

[取得・更新手順](GIT-SERVER-ja.md) に従い、このリポジトリの `amd_trace_v3` 対応版を用意する。以下は同じBashで実行し、失敗したら次へ進まない。

実行前に端末上で対象ホストと利用許可を確認する。リポジトリのルートで開始し、結果の保存先を変更する場合は `RESULTS_DIR` にリポジトリ外の絶対パスを指定する。共有するログから端末プロンプト、アカウント名、パス、識別子を除く。

各手順の最後に `Step ... PASSED` または `Step ... FAILED` を英語で表示する。成功は自動検査の合格を示す。実験の許可範囲や測定品質は手順に沿って確認する。失敗時は `Next action:` に従い、次の手順へ進まない。手順1では対象の測定プログラム、監督ヘルパー、TSC校正ツールをビルドし、ヘルパーの自己テストを行う。開発用の全実験の自己テストは実行しない。

**手順1の最後に共有ヘルパーを照合し、必要なら自動でインストールする。** 更新が許可され、他の測定や未復元状態がないときに実行する。一致時はメッセージを表示してsudoを使わず終了する。不一致時は旧版とSHA256SUMSを `build/helper-backup.XXXXXXXX/` に退避し、未設置時も含めてヘルパーだけをsudoで導入する。更新後の再照合に失敗したら先へ進まない。更新は実験後も残る。 [退避と復旧](OPERATIONS-ja.md#epycの共有ヘルパー更新) を参照。

読み取り専用の事前確認には `--allow-global` は不要。全機種で予備・本測定のときだけ指定する。

### 電圧センサーの選択

下の手順では `export EPYC_VOLTAGE=required` で電圧を必須にする。一般ユーザーが読める [Linux hwmonの電圧入力](https://docs.kernel.org/hwmon/sysfs-interface.html) （ `inN_input` 、mV）を使う。自動選択ではチップ名とラベルからCPUコア電源の候補を絞り、候補が1個で0 mV超、2,000 mV以下の場合に使う。電圧入力の有無はマザーボードやドライバにも依存する。事前確認で表示される `chip` 、 `label` 、 `path` が対象機のCPU電源に対応することを確認する。電圧の設定変更やドライバの追加は行わない。

- 候補が複数ある場合などは、配線や機器資料でCPU電源と確認した入力に限り、下の設定を例のように `export EPYC_VOLTAGE=/sys/class/hwmon/hwmon3/in0_input` に置き換える。番号は起動ごとに変わり得る。複数ソケットではCPU2が属するソケットの入力を指定する。センサーを特定できない場合はここで止める。
- 従来どおり電圧が取得できない機器で周波数測定を続ける場合は `export EPYC_VOLTAGE=auto` （変数未設定時の既定）を使う。取得不能なら理由を保存し、電圧は欠測にする。周波数や要求VIDからの推定値は使わない。
- **1 msは読み取りの目標間隔。** センサーの更新周期は別に確認する。 `update_interval_ms` または `update_interval_us` が30 ms以上、あるいは不明な場合は警告する。CPU電源が複数コアで共有されている場合、値には他コアの動作も反映される。センサーが返す値からCPU2単独の電圧や電圧遷移時刻は確定できない。

```bash
export EPYC_VOLTAGE=required
# Keep diagnostics on stderr and return the directory to this shell.
OUT=$(
  exec 3>&1 >&2
  source ./amd_step.sh || { echo 'Step FAILED. Next action: run from the updated repository root.' >&2; exit 1; }
  amd_runbook_step 1
  amd_next='Check the CPU identity and write access to RESULTS_DIR, then retry this step.'
  cpu_tag=$(python3 -I -B cpu_identity.py amd-acpi 2 --slug)
  mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
  OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/${cpu_tag:?Cannot determine the CPU name}-30ms.XXXXXXXX")
  printf '%s\n' "$OUT" >&3
  exec 3>&-
  printf 'Run=%s\n' "${OUT##*/}"
  test -d "$OUT"
  amd_next='Check for uncommitted changes and verify the repository state before retrying.'
  changes=$(git status --porcelain)
  test -z "$changes"
  git log -1 --format=%h
  git rev-parse HEAD > "$OUT/git-commit.txt"
  taskset -pc $$
  amd_next='Check CPU2 affinity, ACPI policies, MSR devices and the selected CPU voltage input. Repeat step 1 with a verified sensor.'
  bash experiment_adapted.sh --trace-30ms-check
  cat /sys/devices/system/clocksource/clocksource0/current_clocksource
  amd_next='Check uv, the Python environment and network access, then repeat step 1.'
  bash plot_results.sh --check
  amd_next='Review the compiler or helper error. Confirm installation permission and resolve pending recovery before retrying step 1.'
  bash build_adapted_ftalat.sh
  bash run_ftalat.sh --amd-tools --install-helper
)
```

`--trace-30ms-check` は読み取り専用。表示された `amd-acpi` の周波数・方向、制御側の実行範囲と電圧入力を確認する。CPU設定の変更は手順2から。手順1で共有ファイルを変更するのはヘルパーの導入時だけ。初回作図にはuvとネットワークが必要。

## 2. 各方向の予備測定

手順1と同じBashで実行する。 `$OUT/check` と手順3の `$OUT/response` はプログラムが新規作成する。事前に作成しない。

```bash
(
  source ./amd_step.sh || { echo 'Step FAILED. Next action: run from the updated repository root.' >&2; exit 1; }
  amd_runbook_step 2
  amd_next='Use the same clean commit and OUT directory as the previous step. Repeat preparation if either has changed.'
  : "${OUT:?Set OUT to the original experiment directory}"
  changes=$(git status --porcelain)
  test -z "$changes"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  amd_next='Stop before the main run. Verify restoration in helper.log and the CPUFreq snapshots. Review trace-calibration.csv, frequency coverage and voltage-status.json. Restart at step 1 with a new OUT.'
  bash experiment_adapted.sh --allow-global --trace-30ms-pilot "$OUT/check"
  cat "$OUT/check/plan.txt"
  for d in "$OUT"/check/trace-30ms-pilot/*; do
    cat "$d/trace-calibration.csv" "$d/trace-trials.csv" "$d/voltage-status.json"
    if [[ -f "$d/voltage-trials.csv" ]]; then cat "$d/voltage-trials.csv"; fi
    test -s "$d/trace-frequency.png"
    echo "${d##*/}/trace-frequency.png"
  done
)
```

各方向の `trace-calibration.csv` で両端点の `pmu_mhz` 、 `estimated_mhz` と絶対差 `error_mhz` を確認する。照合の上限は75 MHzと要求値の5%の小さい方。 `trace frequency cross-check failed` で停止したら `helper.log` の `TRACE_CHECK` と復元結果を確認し、負荷やSMT相方の影響を調べてから新しい `OUT` でやり直す。

電圧の読み取り件数、欠測、最大間隔を確認する。大きな欠測や説明できない開始値・終盤値があれば本測定を保留する。復元に失敗した場合や設定差分が残る場合は手順6を参照する。

### 予備測定の合格条件

各方向の復元後にその方向の2試行を検査し、本測定開始前に全予備試行を再検査する。各試行で以下の条件をすべて満たす必要がある。失敗したら本測定を保留し、該当方向の `probe.csv` 、エラーに表示された試行番号と測定値、復元ログを確認する。

- 要求前5ブロック中4個以上が有効で、各推定周波数が開始値の±5%以内。
- 要求後28～30 msに有効10ブロック以上。その推定周波数中央値が目標値の±5%以内。
- 0～30 msの有効ブロック合計時間が90%以上。無効ブロックと観測区間の両端を含め、有効な観測がない連続時間は最大250 µs。1.5 GHzでは1ブロックが約94 µsあるため、無効ブロック1個（最長200 µs）とその前後の隙間までを許容する。

`quality_failures` は不合格の条件を示す。最長の欠測区間の始点と終点は `unobserved_begin_us` 、 `unobserved_end_us` に記録する。時刻の単位は要求完了からのµs。不合格時は元の結果を残し、復元を確認してから手順1で新しい `OUT` を用意する。20 ms版の予備結果は再利用できない。

本測定でも各試行の `quality_ok` 、 `start_hits` 、 `max_unobserved_us` などを `trace-trials.csv` に残す。終盤の未到達などを事後に除外せず、図と併せて確認する。

## 3. 本測定と作図

```bash
(
  source ./amd_step.sh || { echo 'Step FAILED. Next action: run from the updated repository root.' >&2; exit 1; }
  amd_runbook_step 3
  amd_next='Use the same clean commit and OUT directory as the previous step. Repeat preparation if either has changed.'
  : "${OUT:?Set OUT to the original experiment directory}"
  changes=$(git status --porcelain)
  test -z "$changes"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  D="$OUT/response"
  amd_next='Keep all data. Verify restoration before retrying. Review the pilot and helper logs. If only plotting failed, rerun the offline plot command.'
  bash experiment_adapted.sh --allow-global --trace-30ms "$OUT/check" "$D"
  grep -qx 'state=complete' "$D/comparison-status.txt"
  diff -u "$D/"{before,after}/cpufreq.txt
  for d in "$D"/trace-30ms/*; do
    grep -qx 'BOOST_RESTORATION errors=0' "$d/helper.log"
    grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$d/helper.log"
    grep -E '^(CONTROLLER|MEASUREMENT|TRACE_COMPLETE|BOOST_RESTORATION|HELPER_RESTORATION)' "$d/helper.log"
    diff -u "$D/before/cpufreq.txt" "$d/after/cpufreq.txt"
    cat "$d/trace-calibration.csv" "$d/trace-trials.csv" "$d/voltage-status.json"
    if [[ -f "$d/voltage-trials.csv" ]]; then cat "$d/voltage-trials.csv"; fi
    test -s "$d/trace-frequency.png"
    (cd "$d" && printf '%s\n' trace-*.png)
  done
)
```

## 4. 実験プログラムが行う操作

**目標の書き込み完了を0 µsとして、最初に30 msに達するブロックの終了まで記録する。** [遅延測定](EPYC-LATENCY-ja.md) と2点校正を共用する。試行中はサイクルカウンタとスレッドCPU時計を読まない。周波数は取得後に各ブロックのΔTSCから推定する。20標本の到達判定は使わず、目標に達した後も観測を続ける。

### 4.1 設定の確認と役割分担

| 順序 | 担当 | 操作と確認内容 |
|---|---|---|
| 1 | [実行スクリプト](experiment_adapted.sh) | CPU2の機能、affinity、全policy、SMT構成、共通周波数、配布ファイルのハッシュを検査する。読み取り専用チェックは計画を表示して終了する |
| 2 | 実行スクリプト | 変更前の設定を保存する。予備と本測定の照合にはカーネル、起動IDのハッシュ、ソースとヘルパー、トポロジー、周波数、CPUFreq設定、予備の完了・復元結果を使う。CPU情報は `cpu.json` に別途保存する |
| 3 | [TSC校正](tsc_calibrate.c) | CPU2で約200 msのスリープを5回行い、各回のTSC増分を実経過時間で割る。最大と最小の差が中央値の1%以下、中央値が100～10,000 tick/µsであることを確認する。全方向にこの実測中央値を使う |
| 4 | [計画生成処理](grid_sweep.py) | 選択した2点または3点の全方向を固定シード `9175` で並べ替え、 `plan.txt` に保存する。以下の操作は方向ごとに繰り返す |
| 5 | [監督ヘルパー](ftalat_cpufreq_helper.c) | CPU2と別の物理コアで監督する。各policyのガバナー・上下限、元が `userspace` の場合の要求値、全体と各policyのBoost状態を保存する。全体のBoostを無効にし、各policyの `boost` と各CPUのMSR（HWCRのCPB_DIS）で確認する |
| 6 | 監督ヘルパー | 全policyを `userspace` にしてCPU2に許可範囲内の最小の対応値、ほかの全CPUに共通表で選んだ最低値を要求する。背景負荷用スレッドは起動しない |
| 7 | CPU2の測定プロセス | 通常優先度の一般ユーザーでCPU2に固定する。ヘルパーから渡されたFD 3で `policy2/scaling_setspeed` に書き、試行前の校正・精度照合に限りFD 4で自スレッドの固定PMUサイクルイベントを読む。各要求に `sudo` や別プロセスの起動は伴わない |

`identity.txt` と `settings.txt` に `online_cpus` 、 `smt` 、 `cpu2_sibling` （相方なしは `-1` ）を記録する。構成が変わった場合は新しい予備測定が必要になる。PMUは各照合区間の実行時間が増え、有効時間と実行時間の増分が等しいことを確認する。読み出し不能や計数の中断があれば停止する。

30 ms観測では、 [電圧取得プロセス](voltage_trace.py) が入力を確認し、 `voltage-source.json` に記録する。本測定前には予備の入力との一致、全方向の記録と合格条件を再検査する。入力があるときは監督ヘルパーを起動してから、一般ユーザーの電圧取得プロセスだけをCPU2とそのSMT相方以外のCPUに固定する。

### 4.2 方向ごとの2点校正と実効周波数による照合

読み取り専用の手順1では固定周波数を要求できないため、予備・本測定の各方向で最初の試行に入る前に実施する。上昇・下降とも低い端点を $f_L$ 、高い端点を $f_H$ とする。周波数の単位はMHz、ΔTSCの単位はtick。

```text
低・高の順に固定して校正 → 2点から係数 a, b を計算
    ↓
低・高を再度要求し、新しい標本で推定値とPMU実効周波数を照合
    ├─ 不合格 → 試行を開始せず設定を復元
    └─ 合格   → PMUのFDを閉じ、要求前5ブロックと要求後30 msを記録
```

1. [共通の校正処理](amd_calibration.h) は各端点を要求して200 ms能動待機し、次の5 msの能動待機でPMU実効周波数と要求値を照合する。次に100ブロックを採る。各ブロックは100標本、長さは正で200 µs以下とし、中央値の2倍を超えるΔTSCを除いて90標本以上残ったときに算術平均を求める。有効ブロックが90個未満なら停止する。
2. 端点ごとに有効な平均の中央値を $D_L$ 、 $D_H$ とする。 [遅延測定の校正条件](EPYC-LATENCY-ja.md#42-校正ブロックの有効性と到達範囲) と同様に、 $D_L f_L/(D_H f_H)$ が0.95～1.05、係数 $b$ が正、各端点で有効かつ範囲内の平均が80個以上、両範囲が重ならないことを要求する。

$$
D(f)=a+\frac{b}{f},\qquad
b=\frac{D_L-D_H}{1/f_L-1/f_H},\qquad
a=D_L-\frac{b}{f_L}
$$

3. 精度照合のため各端点をもう一度要求し、200 ms能動待機する。新たに100ブロックを採り、同じ条件で平均の中央値 $D_c$ を求める。この100ブロックの処理全体を囲んでサイクル増分とスレッドCPU時間を読み、増分を時間（µs）で割った実効周波数と $b/(D_c-a)$ を比較する。係数の算出にはこの標本を使わない。
4. どちらのPMU照合でもスレッドCPU時間は壁時計の90～100%とし、実効周波数と要求値の絶対差が **75 MHzと要求値の5%の小さい方以下** であることを求める。手順3の推定値と実効周波数の絶対差にも同じ上限を適用する。両端点が合格したらFD 4を閉じる。固定状態での照合だけでは、遷移中の推定精度は保証できない。

### 4.3 1試行の流れ

```mermaid
flowchart LR
    A["開始値を要求"] --> B["40 ms ＋ 0～999 µs負荷"]
    B --> C["設定確認と要求前5ブロック"]
    C --> D["目標の書き込み"]
    D -->|完了が時刻0| E["要求後の1ブロックを記録"]
    E --> F{"終了が30 ms以上か"}
    F -->|いいえ| E
    F -->|はい| G["全policyを再照合"]
```

| 区間 | CPU2の [測定処理](adapted_ftalat.c) | 別コアの電圧記録を試行に対応付ける条件 |
|---|---|---|
| 開始要求後 | 開始周波数を要求し、40 msと疑似乱数による追加時間だけ能動待機する。追加時間は `helper.log` の `GRID_WAIT` に残す | 方向全体を通して読み取る |
| 目標要求前 | 設定を確認し、−5～−1の5ブロックを記録する。開始状態の良否は記録後に検査する | 0 µsの5 ms前から書き込み開始までに読み取り全体が収まる |
| 書き込み中 | `CLOCK_MONOTONIC_RAW` で開始と完了を記録する。この間にADD列は測れない | 書き込みをまたぐ読み取りは除く |
| 完了後 | 0番から連続測定する。終了が30 ms以上になる最初のブロックも保存する | 0～30 msに読み取り全体が収まる |

電圧は `inN_input` の読み取り前後を同じ壁時計で記録し、中点にmV値を置く。読み取り開始間隔の目安は1 ms。センサー自体の更新周期や変換時刻は別のため、欠測の補間や周波数からの推定は行わない。

### 4.4 1ブロックで測る量と有効性

[共通の計測処理](amd_calibration.h) では、依存するADD命令1,024個を含む命令列の前後のTSC差を1標本とする。要求前も要求後も同じ処理を使う。

```text
壁時計開始 → ΔTSC × 100標本 → 壁時計終了
                 ↓ 取得後に処理
中央値の2倍を超える標本を除く → 残った標本の平均 D → 推定周波数
```

| 段階 | 判定と出力 |
|---|---|
| 取得・形式検査 | 1試行の容量は要求前を含め4,096ブロック。容量超過、試行やブロックの欠落、時刻順の矛盾、非正のΔTSC、30 ms未満での終了などはエラー |
| 外れ値を除いた平均 | 90標本以上残り、ブロック長が正で200 µs以下なら算術平均 $D$ を `latency_ticks` に記録する |
| 周波数推定 | 上の平均があり、 $D>a$ かつブロック終了が30 ms以下なら `valid=1` とし、 $\hat f=b/(D-a)$ を `estimated_mhz` に記録する。それ以外は空欄。30 msを超えた最終ブロックは生データに残す |
| ADD列の実行時間 | ΔTSC全100個の算術平均を実測TSC増加率（tick/ns）で割る。中央値も別に出力する |

例えば $D(f)=40+3240000/f$ なら、外れ値除去後の平均が1,660 tickのとき推定値は2,000 MHz。ブロック内で周波数が変わる場合や割り込みが残る場合、推定値にはその影響も含まれる。試行中のスレッドCPU時間で中断を判別することはできない。

### 4.5 予備試行の合否と本測定の診断

[集計処理](plot_results.py) は有効ブロックについて、次の4条件を **試行ごと** に検査する。予備では全方向の全試行が合格することを要求する。本測定では `quality_ok` と `quality_failures` を保存し、不合格の試行を丸ごと除外・補充する処理は行わない。

| 判定 | 合格条件 |
|---|---|
| 開始状態 | 要求前5個のうち、有効かつ推定周波数が開始値の±5%以内のものが4個以上 |
| 終盤の状態 | 開始時刻が28 ms以上の有効ブロックが10個以上あり、その推定周波数の中央値が目標値の±5%以内 |
| 観測時間 | 要求後の有効ブロックの壁時計時間が合計27 ms以上（90%以上） |
| 未観測時間 | 0から最初の有効ブロックまで、有効ブロック間、最後から30 msまでを含め最長250 µs以下。無効ブロックも未観測時間に含め、ns単位で比較する |

診断列 `start_ok` は要求前の有効ブロックが3個以上で、その中央値が開始値の±5%以内なら1。予備合格に必要な `start_hits` は各ブロックを個別に数える。 `tail_ok` は表の終盤条件を満たすと1になる。

### 4.6 出力と復元

1. 方向ごとに予備2試行または本測定10試行をメモリに保持し、全試行終了後に `probe.csv` へ書き出す。測定プロセスの上限は1方向120秒。電圧読み取りの開始は最大125秒、125,000回まで。
2. ヘルパーは中断・異常時もガバナー、元が `userspace` の場合の要求値、Boostの順で復元を試みる。終了状態、復元ログ、設定差分、試行数、記録範囲と予備の品質を検査し、失敗時は後続を止める。電圧必須時は読み取りエラーや要求後の電圧が0件の試行も停止理由になる。
3. 開始期限の30分を過ぎたら次の方向を開始しない。全方向の復元確認後にオフラインで作図する。 `state=complete` は取得・復元・形式検査の完了を示す。推定周波数はブロック単位の値であり、PLLの切り替え時刻は確定できない。

## 5. 図とCSVを読む

`1500-to-2400` などの方向別ディレクトリ（計6または2個）に各図のPNG・SVGを保存する。周波数・実行時間・ΔTSCの図の横軸は要求完了からの時間で、主目盛1 ms。縦軸の左に量と単位を反時計回りに90°回転させ、下から上に読める向きで表示する。負の時刻は要求前。灰色は有効ブロックの中点、橙は試行0、青は100 µs区間の中央値（本測定5試行以上、予備2試行）。欠測を補間しない。

| ファイル | 内容 |
|---|---|
| `trace-frequency` | 校正式を逆算した推定周波数（MHz）。破線は開始・目標の要求値 |
| `trace-30ms` | ADD列の平均実行時間（ns）。平均ΔTSCを実測のTSC増加率で割る |
| `trace-ticks` | 各ブロックで測ったADD列100回分のΔTSCの中央値（tick） |
| `trace-latency-ticks` | ブロック内の中央値の2倍を超えるΔTSCを取り除き、90標本以上残った場合の平均。CSVの `latency_ticks` は200 µs超または標本不足で空欄。図と100 µs集計には有効ブロックだけを使う |
| `trace-calibration.csv` | 低・高それぞれの要求kHz、校正と精度照合のΔTSC中央値、照合の有効ブロック数、実効・推定周波数と絶対差（MHz） |
| `tick-model.csv` | 作図時に校正値から再計算した係数 $a$ （tick）と $b$ （tick・MHz） |
| `probe.csv` | 要求開始・完了、ブロック開始・終了の絶対ns、生ΔTSC各100個。ブロック−5～−1は要求前 |
| `trace-blocks.csv` | 相対µs、隙間、推定周波数（ `estimated_mhz` ）、実行時間、ΔTSCの平均・中央値・外れ値除去後の平均、valid |
| `trace-trials.csv` | 書き込み時間、最初の観測時刻、最終時刻、最大の隙間、有効時間割合、開始・終盤の推定周波数中央値 |
| `trace-100us.csv` | 0～30 msの300区間。中点で分類し、各試行内の中央値から試行間中央値を求める。欠測は空欄 |

### 電圧の記録

- `voltage-source.json` に入力パス、センサー名、ラベル、更新周期の申告値と選択状態を保存する。 `voltage-raw.csv` は方向全体の読み取り開始・終了の絶対ns、電圧（mV）、エラーを保持する。
- `trace-voltage.csv` は試行番号、要求完了時刻、相対開始・終了・中点（µs）、電圧（mV）を含む。読み取り全体が要求完了の5 ms前から書き込み開始まで、または完了から30 ms後までに収まるものだけを用いる。書き込みや境界をまたぐ読み取りは除外する。 `trace-voltage.png` とSVGの点は読み取り中点に置く。センサー内部の変換時刻は不明。補間しない。
- `voltage-trials.csv` で要求後の件数、異なるmV値の数、初回・最終中点、両端を含む最大間隔（µs）を確認する。 `voltage-status.json` の `recorded` は全試行で要求後に1件以上かつ読み取りエラーなし、 `partial` はエラーまたは欠測試行あり、 `unavailable` は入力なしを表す。全点同値でもセンサーの更新を確認できなければ電圧一定とは判断できない。入力がなければ電圧CSVと図は生成しない。

- `voltage-status.json` の `declared_interval_us` と `warnings` を確認する。更新周期が不明または1 ms以上、要求後2点未満、最大間隔2 ms超、全試行で試行内変化が見えない場合に注意を促す。 `recorded` でも約1 msの遷移を分解できる保証はない。電圧遷移の分析には、更新周期と実際の読み取り間隔が対象の遷移時間に対して十分短いことを別途確認する。

作図だけが失敗した場合や旧版の20 ms記録を再集計する場合は `bash plot_results.sh --offline "$OUT/response"` を実行する。生データを保持し、派生CSVと図を更新する。

## 6. 中断・異常時

エラー・中断・タイムアウト時もヘルパーの復元終了を待つ。直近の `helper.log` 、 `before/cpufreq.txt` 、該当段階または方向の `after/cpufreq.txt` を確認する。全機種でBoostの復元も確認する。 `Recovery needed` が出た場合に限り、当該ヘルパーの終了と保存状態を確認し、表示されたPIDで `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。差が残る場合は再開せず管理者に連絡する。

```bash
(
  source ./amd_step.sh || { echo 'Step FAILED. Next action: run from the updated repository root.' >&2; exit 1; }
  amd_runbook_step recovery
  : "${OUT:?Set OUT to the original experiment directory}"
  D="$OUT/check"  # For the main run, use "$OUT/response".
  bash production_cpu_preflight.sh --cpufreq-only --cpu 2 --out "$OUT/recovered"
  diff -u "$D/before/cpufreq.txt" "$OUT/recovered/cpufreq.txt"
)
```

## 旧版の記録

本測定には同じ版・同じ構成で手順2を実行した予備結果を使う。旧版の結果は再作図できる。
