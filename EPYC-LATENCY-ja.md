# AMD CPUで周波数遷移遅延を測る

CPU2で目標の書き込みが完了してから、依存ADD命令列の実行時間が目標の校正範囲に入るまでを測る。 `latency_only_v2` は開始状態への復帰を確認して5 ms＋0～999 µs待ち、直近20標本の移動平均を使う。到達時刻と採否決定時刻は [手順4.3](#43-1試行の流れ) で区別する。

3周波数なら6方向、2周波数なら2方向を測る。各方向の予備は10試行、本測定は **10,000試行** （計60,000または20,000試行）。棄却分は補充しない。

**予備・本測定は全policyを変更し、全体のBoostを一時無効化する。** [30 ms観測](EPYC-30MS-ja.md) と同じくCPU2以外の全CPUに最低値を要求する。全CPUへの変更とCPU2の連続負荷が許可された専用時間帯で実施する。通常優先度の一般ユーザーで実行し、権限が必要な操作は既設の監督ヘルパーに限る。SMT、オンライン状態、上下限、IRQ、カーネル設定は変更しない。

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

[実験プログラムが行う操作](#4-実験プログラムが行う操作) に校正と判定の詳細を示す。推定周波数の時系列も必要なら、全方向の復元を確認した後に [30 ms観測](EPYC-30MS-ja.md) を別の予備測定から行う。

## 1. 取得・事前確認とヘルパーの準備

[取得手順](GIT-SERVER-ja.md) でこのリポジトリのmainを用意する。対象ホストに一般ユーザーでログインする。手順1～3は同じBashで実行し、エラー時には先へ進まない。

実行前に端末上で対象ホストと利用許可を確認する。リポジトリのルートで開始し、結果の保存先を変更する場合は `RESULTS_DIR` にリポジトリ外の絶対パスを指定する。共有するログから端末プロンプト、アカウント名、パス、識別子を除く。

各手順の最後に `Step ... PASSED` または `Step ... FAILED` を英語で表示する。成功は自動検査の合格を示す。実験の許可範囲や測定品質は手順に沿って確認する。失敗時は `Next action:` に従い、次の手順へ進まない。手順1では対象の測定プログラム、監督ヘルパー、TSC校正ツールをビルドし、ヘルパーの自己テストを行う。開発用の全実験の自己テストは実行しない。

**手順1の最後に共有ヘルパーを照合し、必要なら自動でインストールする。** 更新が許可され、他の測定や未復元状態がないときに実行する。一致時はメッセージを表示してsudoを使わず終了する。不一致時は旧版とSHA256SUMSを `build/helper-backup.XXXXXXXX/` に退避し、未設置時も含めてヘルパーだけをsudoで導入する。更新後の再照合に失敗したら先へ進まない。更新は実験後も残る。 [退避と復旧](OPERATIONS-ja.md#epycの共有ヘルパー更新) を参照。

読み取り専用の事前確認には `--allow-global` は不要。全機種で予備・本測定のときだけ指定する。初回の作図環境準備はuvとネットワークが必要。

```bash
(
  source ./amd_step.sh || { echo 'Step FAILED. Next action: run from the updated repository root.' >&2; exit 1; }
  amd_runbook_step 1
  changes=$(git status --porcelain)
  test -z "$changes"
  test "$(git branch --show-current)" = main
  git pull --ff-only origin main
  git log -1 --format=%h
  taskset -pc $$
  cat /sys/devices/system/cpu/online
  cat /sys/devices/system/cpu/cpufreq/policy2/{scaling_driver,scaling_available_frequencies}
  amd_next='Check CPU2 affinity, policy topology, ACPI levels, MSR devices and distribution checksums. Repeat step 1.'
  bash experiment_adapted.sh --latency-only-check
  amd_next='Check uv, the Python environment and network access, then repeat step 1.'
  bash plot_results.sh --check
  amd_next='Review the compiler or helper error. Confirm installation permission and resolve pending recovery before retrying step 1.'
  bash build_adapted_ftalat.sh --latency-only
  bash run_ftalat.sh --amd-tools --install-helper
)
```

表示された `amd-acpi` の周波数と方向、SMT相方、全policy数を確認する。MSRデバイスがない場合は管理者に確認する。

## 2. 予備測定（各方向10試行）

ここから全CPUに影響する。遅延測定では電圧センサーを探索せず、電圧の取得・検証も行わない。結果はリポジトリの外の新規ディレクトリに保存する。 `pilot` と `main` はプログラムが作成するため、事前に作成しない。別実験の定常確認や旧版の予備結果は流用できない。

```bash
# Keep diagnostics on stderr and return the directory to this shell.
OUT=$(
  exec 3>&1 >&2
  source ./amd_step.sh || { echo 'Step FAILED. Next action: run from the updated repository root.' >&2; exit 1; }
  amd_runbook_step 2
  amd_next='Check the CPU identity and write access to RESULTS_DIR, then retry this step.'
  cpu_tag=$(python3 -I -B cpu_identity.py amd-acpi 2 --slug)
  mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
  OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/${cpu_tag:?Cannot determine the CPU name}-latency.XXXXXXXX")
  printf '%s\n' "$OUT" >&3
  exec 3>&-
  printf 'Run=%s\n' "${OUT##*/}"
  test -d "$OUT"
  amd_next='Check for uncommitted changes and verify the repository state before retrying.'
  changes=$(git status --porcelain)
  test -z "$changes"
  git rev-parse HEAD > "$OUT/git-commit.txt"
  amd_next='Stop before the main run. Verify restoration in helper.log and the CPUFreq snapshots. Review PMU calibration and accepted counts. Retry step 2 with a new OUT.'
  bash experiment_adapted.sh --allow-global --latency-only-pilot "$OUT/pilot"
  cat "$OUT/pilot/"{settings.txt,tsc.txt,plan.txt,difference-summary.csv}
  (cd "$OUT/pilot" && grep -HE '^(MEASUREMENT|LATENCY_FIXED|LATENCY_CONTROL|LATENCY_PMU)' *-to-*/batch-0/helper.log)
)
```

全方向で各10件中8件以上の採用、復元エラーなし、設定差分なしを確認する。各 `helper.log` で `fd_cycles=4` と、両端点の `LATENCY_PMU` 、 `LATENCY_FIXED` 、 `LATENCY_CONTROL` を確認する。

`fixed PMU frequency mismatch` や `inconsistent fixed ADD durations` が出た場合は本測定に進まない。要求値と実効MHz、両端点の換算サイクル数、SMT相方や他の負荷を確認する。各端点の校正値は予備測定の出力と `helper.log` に残る。

## 3. 本測定（各方向10,000試行）

各方向10,000試行を1バッチで実行する。本測定は予備測定のCPU構成、要求周波数、起動ID、ソース、ヘルパー、CPUFreq設定と復元結果を照合する。手順2を同じ版・同じホストで完了してから進む。

```bash
(
  source ./amd_step.sh || { echo 'Step FAILED. Next action: run from the updated repository root.' >&2; exit 1; }
  amd_runbook_step 3
  amd_next='Use the same clean commit and OUT directory as the previous step. Repeat preparation if either has changed.'
  : "${OUT:?Set OUT to the original experiment directory}"
  test "$(cat "$OUT/git-commit.txt")" = "$(git rev-parse HEAD)"
  changes=$(git status --porcelain)
  test -z "$changes"
  dest="$OUT/main"
  amd_next='Keep all data. Verify restoration before retrying. Review the pilot and helper logs. If only plotting failed, rerun the offline plot command.'
  bash experiment_adapted.sh --allow-global --latency-only "$OUT/pilot" "$dest"
  grep -qx 'state=complete' "$dest/comparison-status.txt"
  grep -qx 'trials_per_condition=10000' "$dest/settings.txt"
  python3 -I -B - "$dest/difference-summary.csv" <<'PY'
import csv, sys
with open(sys.argv[1]) as f:
    rows = list(csv.DictReader(f))
if len(rows) not in (2, 6) or any(int(row['attempted']) != 10000 for row in rows):
    sys.exit("Expected 10,000 trials in each planned direction")
PY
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

測定プロセスの上限は1方向当たり予備210秒、本測定2,100秒。各試行の期限は手順4.3に示す。

本測定では各方向の開始前に `sudo -v` で認証を確認する。直前の方向の設定復元後に再認証を求められる場合がある。開始から `方向数 × (1方向の上限秒数 + 60)` 秒経過後は次の方向を開始しない。予備測定の開始期限は30分。バッチの採用が0件の場合や復元に失敗した場合も後続を停止する。

### 中断・異常時

ヘルパーの終了を待ち、直近の `batch-0/helper.log` と実行前後の `cpufreq.txt` を確認する。復元失敗や状態不明のまま次へ進まない。 `Recovery needed` が表示された場合に限り、保存状態と当該プロセスの終了を確認し、表示されたPIDで `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。以下で確認し、差が残れば管理者に連絡する。

```bash
(
  source ./amd_step.sh || { echo 'Step FAILED. Next action: run from the updated repository root.' >&2; exit 1; }
  amd_runbook_step recovery
  : "${OUT:?Set OUT to the original experiment directory}"
  D="$OUT/pilot"  # For the main run, use "$OUT/main".
  bash production_cpu_preflight.sh --cpufreq-only --cpu 2 --out "$OUT/recovered"
  diff -u "$D/before/cpufreq.txt" "$OUT/recovered/cpufreq.txt"
)
```

## 4. 実験プログラムが行う操作

**遅延は、目標周波数の書き込み完了から、最初に5窓連続で一致した組の先頭窓が終わるまでの時間** とする。その後の検証に合格した試行だけを採用する。CPU内部の切り替え時刻は直接観測できないため、一定の仕事にかかる時間を指標にする。

```mermaid
flowchart LR
    A["実行条件とTSCを確認"] --> B["1方向を選び設定を保存・変更"]
    B --> C["低い側、高い側の順に校正"]
    C --> D["開始へ復帰 → 待機 → 目標を要求 → 判定"]
    D -->|次の試行| D
    D --> E["結果を出力し設定を復元・照合"]
    E -->|次の方向| B
    E -->|全方向完了| F["集計・作図"]
```

### 4.1 実行開始から1方向の測定準備まで

| 順序 | 担当 | 操作と確認内容 |
|---|---|---|
| 1 | [実行スクリプト](experiment_adapted.sh) | CPU2の機能、affinity、全policy、SMT構成、共通周波数、配布ファイルのハッシュを検査する。読み取り専用チェックは計画を表示して終了する |
| 2 | 実行スクリプト | 変更前の設定を保存する。予備と本測定の照合にはカーネル、起動IDのハッシュ、ソースとヘルパー、トポロジー、周波数、CPUFreq設定、予備の完了・復元結果を使う。CPU情報は `cpu.json` に別途保存する |
| 3 | [TSC校正](tsc_calibrate.c) | CPU2で約200 msのスリープを5回行い、各回のTSC増分を実経過時間で割る。最大と最小の差が中央値の1%以下、中央値が100～10,000 tick/µsであることを確認する。全方向にこの実測中央値を使う |
| 4 | [計画生成処理](grid_sweep.py) | 選択した2点または3点の全方向を固定シード `9175` で並べ替え、 `plan.txt` に保存する。以下の操作は方向ごとに繰り返す |
| 5 | [監督ヘルパー](ftalat_cpufreq_helper.c) | CPU2と別の物理コアで監督する。各policyのガバナー・上下限、元が `userspace` の場合の要求値、全体と各policyのBoost状態を保存する。全体のBoostを無効にし、各policyの `boost` と各CPUのMSR（HWCRのCPB_DIS）で確認する |
| 6 | 監督ヘルパー | 全policyを `userspace` にしてCPU2に許可範囲内の最小の対応値、ほかの全CPUに共通表で選んだ最低値を要求する。背景負荷用スレッドは起動しない |
| 7 | CPU2の測定プロセス | 通常優先度の一般ユーザーでCPU2に固定する。ヘルパーから渡されたFD 3で `policy2/scaling_setspeed` に書き、FD 4で自スレッドの固定PMUサイクルイベントを読む。各要求に `sudo` や別プロセスの起動は伴わない |

`identity.txt` と `settings.txt` に `online_cpus` 、 `smt` 、 `cpu2_sibling` （相方なしは `-1` ）を記録する。構成が変わった場合は新しい予備測定が必要になる。PMUは測定区間の実行時間が増え、有効時間と実行時間の増分が等しいことを確認する。読み出し不能や計数の中断があれば停止する。

### 4.2 校正ブロックの有効性と到達範囲

[測定プログラム](latency_only.c) は [共通の校正処理](amd_calibration.h) を使い、 **方向ごとに1回** 、開始と目標の両方で基準値を測る。上昇と下降で同じ2点を使う場合も校正し直す。

| 単位 | 内容 | 使う場面 |
|---|---|---|
| 1標本 | 依存するADD命令1,024個を含む命令列を1回実行し、前後のTSCの差を取る | 校正と試行に共通 |
| 校正ブロック | 連続100標本。大きな外れ値を除いて算術平均を求める | 固定した要求値での基準値を決める |
| 判定窓 | 連続20標本。全20個の算術平均を求める | 復帰、待機後の再検査、目標到達、直後の検証 |
| 1試行 | 開始への復帰から目標側の判定または途中棄却まで | 予備10試行、本測定10,000試行で1方向1バッチ |

[計時命令](patched/rdtsc.h) は `CPUID → RDTSC` から `RDTSCP → CPUID` までのΔTSCを測る。 [命令列](patched/loop.h) は同じEAXに1を足す命令を128個ずつ8回実行し、ループ等の時間も含む。ΔTSCの単位はtickで、周波数が高いほど小さくなる。ブロックの所要時間や要求からの遅延には別の時計 `CLOCK_MONOTONIC_RAW` を使う。

#### ① 校正する2点を選ぶ

開始と目標をMHzに直し、小さい方を $f_L$ 、大きい方を $f_H$ とする。例えば計画が1,500・2,200・3,000 MHzで、方向が3,000 → 2,200 MHzなら、 $f_L=2200$ 、 $f_H=3000$ となる。この方向の校正に1,500 MHzは使わない。

低い側、高い側の順に次の処理を行う。

1. その周波数をCPU2に要求し、時計を読み続けて200 ms負荷をかけ、全policyの設定を照合する。
2. さらに5 msの能動待機をPMUと `CLOCK_THREAD_CPUTIME_ID` で測る。スレッドCPU時間が壁時計時間の90～100%で、 `実効MHz = サイクル増分 ÷ スレッドCPU時間（µs）` と要求値の差が75 MHzと要求値の5%の小さい方以内であることを確認する。外れたら停止する。PMUは各試行中には読まない。
3. そのまま100ブロックを測り、設定を再照合する。以下の基準を満たすブロックの平均値を集める。

#### ② 100標本から有効なブロック平均を求める

```mermaid
flowchart TD
    A["連続100標本を計時"] --> B{"所要時間が正で200 µs以下か"}
    B -->|いいえ| X["このブロックを無効にする"]
    B -->|はい| C{"ΔTSCが0の標本があるか"}
    C -->|はい| Y["測定を中止する"]
    C -->|いいえ| D["中央値の2倍を超える標本を除く"]
    D --> E{"90標本以上残ったか"}
    E -->|いいえ| X
    E -->|はい| F["残った標本の算術平均を1個保存する"]
```

100個を小さい順に並べたとき、中央値は50番目と51番目の平均。両者の和と等しい標本は残す。例えば10個を除いたときは残る90個の和を90で割り、11個を除いたときは無効にする。残る標本数によるブロックの重み付けは行わない。

#### ③ 端点ごとの中央値から D(f) を求める

各端点で **100ブロック中90個以上が有効** であることを要求する。各ブロックの平均を小さい順に並べ、その中央値を採る。偶数個なら中央2個の算術平均を使う。

| 要求周波数（MHz） | 集計する値 | 得られる校正点 |
|---|---|---|
| $f_L$ | 低い側の有効ブロック平均の中央値 $D_L$ （tick） | $(f_L,D_L)$ |
| $f_H$ | 高い側の有効ブロック平均の中央値 $D_H$ （tick） | $(f_H,D_H)$ |

2点を通る曲線で、周波数 $f$ に対する1標本のΔTSCの基準値を表す。

$$
D(f)=a+\frac{b}{f},\qquad
b=\frac{D_L-D_H}{1/f_L-1/f_H},\qquad
a=D_L-\frac{b}{f_L}
$$

実装は端点の中央値と傾き $b$ から直接境界を求める。 `LATENCY_FIXED` の `cycles` は各中央値に要求MHzを掛け、実測TSC増加率（tick/µs）で割った換算値。両端で同じ仕事をしたかを確認するため、 $0.95 \le (D_L f_L)/(D_H f_H) \le 1.05$ を要求し、さらに $b>0$ を確認する。

#### ④ 端点ごとに到達範囲を決める

高い周波数ほどΔTSCが小さくなるため、下限には $f+100$ 、上限には $f-100$ を使う。 **両境界を含む** 。

$$
\frac{D(f)+D(f+100)}{2} \le \text{窓の平均ΔTSC} \le \frac{D(f)+D(f-100)}{2}
$$

例として、仮の校正点を (1,500 MHz, 2,200 tick)、(3,000 MHz, 1,120 tick) とすると、 $D(f)=40+3240000/f$ になる。3,000 MHz側の判定範囲は次のようになる（表示は小数第2位まで）。

```text
 ΔTSC (tick) →    1085.16     1102.58     1120.00     1138.62     1157.24
                  D(3100)        [======== D(3000) ========]       D(2900)
                                 下限                     上限
```

各端点で校正100ブロックのうち **有効かつ範囲内の平均が80個以上** 必要。例えば有効90個のうち79個が一致しても不合格になる。低周波側の下限が高周波側の上限以下でも停止する。 `helper.log` の `LATENCY_PMU` は実効MHz、 `LATENCY_FIXED` は中央値・有効数・最小・最大・換算サイクル数、 `LATENCY_CONTROL` は中心・両境界・有効数・一致数を示す。

100 MHzは境界計算の参照幅である。中間値を100 MHzずつ要求する操作はなく、CPUが100 MHz刻みや1 ms周期で遷移することも仮定しない。

### 4.3 1試行の流れ

| 順序 | CPU2の操作 | 合格条件と失敗時の扱い |
|---|---|---|
| 1. 復帰 | 開始周波数を要求し、書き込み完了から開始側の範囲を調べる | 下図の連続5窓と直後の4/5を満たす。失敗なら目標を要求せず棄却 |
| 2. 待機 | 復帰検証の終了から5 ms＋0～999 µsの能動待機（C方式）。追加時間は固定シードの疑似乱数 | 全policyを確認し、開始側を新しい5窓で再検査。4窓未満の一致なら目標を要求せず棄却 |
| 3. 計時開始 | 目標を1回要求し、 `fprintf` と `fflush` の成功直後に時計を読む | この時刻を $t_0$ とする。準備と書き込みの時間を除く |
| 4. 到達の探索 | 目標側の範囲に入る20標本の窓を探す | 重なりのない5窓が連続一致した最初の組で確定。先頭窓の終了を $t_1$ とする |
| 5. 直後の検証 | 確認直後の新しい100標本を20個ずつ5窓に分ける | 4窓以上が一致すれば採用。失敗なら再探索せず棄却。各試行の最後に全policyを再照合 |

**到達判定の例** 要求直後から標本を1番、2番、…と数える。探索中は1～20、2～21、3～22のように1標本ずつずらして平均を計算する。各窓と20標本前の窓をつなぎ、20通りの開始位置ごとに連続一致数を数える。隣接する移動平均が共有する19標本を二重に数えない。

```text
  t₀                 t₁                              確認
   ↓                  ↓                                ↓
  要求 → 1…7 → [ 8–27 ] → [28–47] → [48–67] → [68–87] → [88–107]
                  ○          ○         ○         ○          ○
              └───────────── 連続一致 5/5 ──────────────────┘
                                                         ↓
  検証 → [108–127] → [128–147] → [148–167] → [168–187] → [188–207] → 採用
             ○           ×           ○           ○           ○
         └────────────────────── 一致 4/5 ─────────────────────┘
```

| この例の時点 | CSVの列 | 意味 |
|---|---|---|
| 27番の終了 | `candidate_us` | 到達候補。採用された場合にこの値 $t_1-t_0$ を `arrival_us` に保存する |
| 107番の終了 | `confirmed_us` | 5窓連続の一致が初めて分かる |
| 207番の終了 | `end_us` | 直後検証で4窓が一致し、採用が決まる。棄却した場合は `arrival_us` を空欄にする |

仮に1標本の間隔が0.5 µsで一定なら、到達候補は13.5 µs、確認は53.5 µs、採用決定は103.5 µsとなり、記録する遅延は **13.5 µs** になる。実測では各標本の終了時刻を使う。

○は20標本の算術平均が範囲内、×は不一致。1標本ごとの内外の多数決は行わない。到達時刻には先頭窓の20標本の実行と時計読み取り等の影響が含まれる。

| 例外・期限 | 判定 |
|---|---|
| 試行中のΔTSCが0 | 測定を中止する。試行中の外れ値除去は行わない |
| 前の時刻から100 µs超の空白 | 探索中は当該標本を捨て全系列をリセット。検証・再検査中はその時点で失敗 |
| 1窓の長さが200 µs超 | その窓を不一致とする。検証・再検査の全体が1 msを超えた場合は失敗 |
| 要求ごとの期限 | 選択した計画全体の最高と最低の差をΔf MHzとして `10 + ceil(Δf / 100)` msを40～80 msに制限する。開始側と目標側で別々に書き込み完了から計時し、5窓目の確認は期限未満、直後検証の終了は期限以下が必要 |

### 4.4 バッチの終了から集計まで

1. 測定プロセスは予備10試行または本測定10,000試行の結果をメモリに保持し、全試行の終了後にまとめて `latency.csv` に出力する。途中で異常終了したバッチは結果が残らないことがある。
2. 測定プロセスの終了後、ヘルパーが各policyのガバナー、元が `userspace` だった場合の要求値、続いてBoost設定を復元する。中断・異常時も復元を試みる。スクリプトは終了状態、復元ログ、設定の差分を確認し、異常があれば以降のバッチを開始しない。
3. 全方向の終了後、開始前と終了後の設定をもう一度比較してから集計・作図する。周波数差の図では上昇と下降を分け、各方向の中央値と第5〜第95百分位を示す。3周波数を選べた場合のみ、上昇・下降それぞれ3点の中央値に直線を当てはめ、要求周波数差100 MHz当たりの遅延の変化量を求める。この傾きだけではCPU内部の遷移段数は特定できない。

## 5. 保存内容

各方向の `batch-0/latency.csv` に1試行1行を保存する。本測定の試行番号は各方向0～9,999。時刻は対応する要求完了からのµs。未実施・未確認の補助時刻は0、棄却時の `arrival_us` は空欄になる。

| 列 | 意味 |
|---|---|
| `trial` , `accepted` , `reason` | 0始まりの番号、採用フラグ、採否理由 |
| `return_candidate_us` , `return_confirmed_us` , `return_end_us` , `return_hits` | 開始側の先頭窓終了、5窓連続確認、検証終了または打切り、検証の一致数 |
| `jitter_us` , `baseline_hits` | 割り当てた追加待機時間、目標要求直前の一致数 |
| `candidate_us` , `confirmed_us` , `end_us` , `validation_hits` | 目標側の先頭窓終了、5窓連続確認、検証終了または打切り、検証の一致数 |
| `arrival_us` | 採用した試行の `candidate_us` |

- `return_timeout` と `return_validation` は開始側の連続一致待ちの期限切れと直後検証失敗。 `baseline` は待機後の再検査失敗。目標側では `timeout` 、 `validation` 、採用なら `ok` 。
- 生ΔTSCの時系列は保存しない。 `settings.txt` は方式と条件、 `identity.txt` は照合情報、 `difference-summary.csv` は方向別集計。 `steps` は周波数差の100 MHz換算値で実測段数とは異なる。2周波数では `difference-fit.csv` は見出しのみ。
- 方向別の試行順とヒストグラム、周波数差と遅延の図をPNGとSVGに保存する。縦軸の左に量と単位を反時計回りに90°回転させ、下から上に読める向きで表示する。 `difference-latency` は周波数差（MHz）と遅延（ms）の関係を示し、両軸を0から始める。回帰の切片は自由に推定する。 `grid-histogram` は横軸の遅延（ms）、縦軸の採用試行数とも0から始め、全方向で軸の範囲を揃える。階級幅は **25 µs固定** 。0以上25 µs未満、25以上50 µs未満の順に分け、ちょうど25 µsの値は2番目の階級に入る。再作図は `bash plot_results.sh --offline "$OUT/main"` 。

## 6. 以前の結果との比較

旧 `latency_only_v1` は開始要求後に40 ms＋追加時間を待ち、100標本ブロック3連続と続く4/5で判定した。旧記録の再集計は可能だが、新版と混ぜず、予備測定からやり直す。過去の時系列で移動平均を再計算しても、C方式による試行間隔の変化や各標本の正確な終了時刻は再現できない。
