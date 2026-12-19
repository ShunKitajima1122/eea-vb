# AMD CPUで周波数遷移遅延を測る

CPU2で目標の書き込みが完了してから、依存ADD命令列の実行時間が目標の校正範囲に入るまでを測る。`latency_only_v2` は開始状態への復帰を確認して5 ms＋0～999 µs待ち、直近20標本の移動平均を使う。到達時刻と採否決定時刻は[手順4.3](#43-1試行の流れ)で区別する。

3周波数なら6方向、汎用モードで2周波数なら2方向を測る。各方向の予備は10試行、本測定は**10,000試行**（計60,000または20,000試行）。棄却分は補充しない。

**全モードで予備・本測定は全policyを変更し、全体のBoostを一時無効化する。** [20 ms観測](EPYC-20MS-ja.md)と同じくCPU2以外の全CPUに最低値を要求する。全CPUへの変更とCPU2の連続負荷が許可された専用時間帯で実施する。通常優先度の一般ユーザーで実行し、権限が必要な操作は既設の監督ヘルパーに限る。SMT、オンライン状態、上下限、IRQ、カーネル設定は変更しない。

### 型番を指定しない場合の条件

`--amd-acpi` は AMD x86-64 のCPU2を使い、型番やソケット数を固定しない。下表の4機種もこの入口を使える。機種別オプションとは校正条件が異なるため、予備から本測定まで同じ入口を使う。

- オンラインCPUが0からの連番（CPU2を含む、最大4,096論理CPU）で、各論理CPUに独立した `acpi-cpufreq` policyと `userspace` が必要。SMTは1コア1～2スレッド。相方の番号は実機から読み、周波数ドメインに他のオンラインコアが含まれる場合は停止する。CPU2と別の物理コアをaffinity内に確保する。
- 全policyの表と現在の上下限の共通部分から800 MHz以上の整数MHzを使う。`base_frequency` があれば上限に加え、`scaling_boost_frequencies` の値と、最高値が次点より1 MHzだけ高い場合の最高値を除く。両端から200 MHz以上離れた中間候補のうち中点に最も近い値を選ぶ。同距離なら低い方を選ぶ。中間がなければ両端の往復のみ。両端の差も200 MHz未満なら停止する。
- `constant_tsc`、`nonstop_tsc`、`rdtscp`、`msr`、全体と各policyのBoost制御、各CPUのMSRデバイス、固定PMUイベントを使用する。TSC増加率は実測し、5回の最大差が中央値の1%を超える場合は停止する。読み取り専用チェックでは権限が必要なMSR読み出しやPMUの実動作までは確認できない。
- `amd-pstate`、共有policy、非連続のオンラインCPUなどは対象外。ドライバやCPU構成の自動変更は行わない。複数ソケットでも**全ソケット**に作用する。手順1で対象ホスト、CPU2、相方、制御側の実行範囲、全policy変更の許可、`levels_khz` と方向数を確認する。

### 機種別オプションを使う場合

| 条件 | EPYC 9175F | EPYC 7373X | EPYC 7443P | EPYC 9124 |
|---|---|---|---|---|
| オンラインCPU | 0～15 | 0～15 | 0～23（SMT有効時は0～47） | 0～15 |
| CPU2に要求する3点 | 全policy共通のACPI表から選択。例 1.5、2.8、4.2 GHz | 全policy共通のACPI表から選択。例 1.5、2.4、3.05 GHz | 全policy共通のACPI表から選択。例 1.5、2.2、2.85 GHz | 全policy共通のACPI表から選択。例 1.5、2.2、3.0 GHz |
| 非対象CPUへの要求 | 選択した最低値 | 選択した最低値 | 選択した最低値 | 選択した最低値 |
| TSC増加率の許容範囲 | 4,200 tick/µsの±0.5% | 3,050 tick/µsの±2%（暫定） | 2,850 tick/µsの±2%（暫定） | 3,000 tick/µsの±2%（暫定） |
| ΔTSCの刻み | 42 tickの倍数を確認 | 固定値を仮定せず、校正時の最大公約数を記録 | 校正時の最大公約数を記録 | 校正時の最大公約数を記録 |

### EPYC 7443PのSMT有効構成

7443Pでは遅延測定と20 ms観測の両方で、SMT無効（UEFIまたは `nosmt`）に加えてSMT有効の構成も受け付ける。ある測定環境では `nosmt` の構成でCPU2の要求周波数がΔTSCに反映されなかった（1.5・2.1 GHzとも中央値1,092.98 tick）。原因として、オフラインのSMT相方（CPU26）の周波数要求がコアの周波数を決めている可能性を疑い、`nosmt` を外し `amd_pstate=disable`（acpi-cpufreqを使用）で測る。この原因は未確定であり、SMT有効構成で `LATENCY_FIXED` の中央値が端点ごとに変わるかで確かめる。

- オンラインCPUが0～47で、CPU *n* とCPU *n*+24が同じコア（`thread_siblings_list` が `n,n+24`）、各CPUが独自のpolicyを持ち（`related_cpus`・`affected_cpus` が自CPUだけ）、`freqdomain_cpus` が同じコアの2CPUに収まることを検査する。共有policyになる構成は拒否する。
- CPU2の相方CPU26を含む非対象の47 CPUに最低値を要求する。CPU26には負荷をかけないが、OSの他の処理がCPU26で動く可能性は残り、同じコアのCPU2の計時に影響し得る。この点はSMT無効の9175F・7373X・9124や `nosmt` の7443Pと条件が異なる。
- `identity.txt` と `settings.txt` に `online_cpus` と `smt` を記録する。予備測定と本測定でSMTの状態が異なる場合は本測定を拒否する。`nosmt` で取得した予備結果は流用できない。
- [20 ms観測](EPYC-20MS-ja.md)でもCPU26に最低値を要求し、電圧の読み取りはCPU2・26以外で行う。

[実験プログラムが行う操作](#4-実験プログラムが行う操作)に校正・到達・採否判定の順序を記す。各試行の遅延と採否を保存する。実効周波数の時系列が必要な場合は[20 ms観測](EPYC-20MS-ja.md)を使う。

全機種で、遅延測定の復元確認後に[同じ周波数・方向の20 ms観測](EPYC-20MS-ja.md)を行える。20 ms観測用の予備測定が別途必要になる。

## 1. 取得・事前確認とヘルパーの準備

[取得手順](GIT-SERVER-ja.md)でこのリポジトリのmainを用意し、対象ホストで**次のうち該当する1行だけ**を実行する。以降は同じ一般ユーザーのBashで手順1～3を実行し、エラー時には先へ進まない。

実行前に端末上で対象ホストと利用許可を確認する。リポジトリ内で開始し、結果の保存先を変更する場合は `RESULTS_DIR` にリポジトリ外の絶対パスを指定する。共有するログから端末プロンプト、アカウント名、パス、識別子を除く。

**手順1の最後に共有ヘルパーを照合し、必要なら自動でインストールする。** 更新が許可され、他の測定や未復元状態がないときに実行する。一致時はメッセージを表示してsudoを使わず終了する。不一致時は旧版とSHA256SUMSを `build/helper-backup.XXXXXXXX/` に退避し、未設置時も含めてヘルパーだけをsudoで導入する。更新後の再照合に失敗したら先へ進まない。更新は実験後も残る。[退避と復旧](OPERATIONS-ja.md#epycの共有ヘルパー更新)を参照。

| 機種 | 選択コマンド |
|---|---|
| AMD汎用 | `runner=(bash experiment_adapted.sh --amd-acpi --allow-global)` |
| EPYC 9175F | `runner=(bash experiment_adapted.sh --epyc9175f --allow-global)` |
| EPYC 7373X | `runner=(bash experiment_adapted.sh --epyc7373x --allow-global)` |
| EPYC 7443P | `runner=(bash experiment_adapted.sh --epyc7443p --allow-global)` |
| EPYC 9124 | `runner=(bash experiment_adapted.sh --epyc9124 --allow-global)` |

手順1ではCPU設定を書き換えない。読み取り専用の `--latency-only-check` は `--allow-global` を省略できる。旧手順を使っていた場合も、予備・本測定には機種別オプションまたは `--amd-acpi` と `--allow-global` を明示する。初回の作図環境準備はuvとネットワークが必要。

```bash
cd "$(git rev-parse --show-toplevel)"
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git branch --show-current)" = main
  git pull --ff-only origin main
  git log -1 --oneline
  taskset -pc $$
  cat /sys/devices/system/cpu/online
  cat /sys/devices/system/cpu/cpufreq/policy2/{scaling_driver,scaling_available_frequencies}
  "${runner[@]}" --latency-only-check
  bash plot_results.sh --check
  bash plot_results.sh --offline --check
  bash build_adapted_ftalat.sh --latency-only
  bash run_ftalat.sh --self-test --install-helper
)
```

- CPU型番・署名、CPU2と制御用CPUのaffinity、全CPUのpolicy共有範囲・SMT相方・ドライバ・周波数範囲、配布ファイルのハッシュを検査する。各CPUの `/dev/cpu/N/msr` がない場合は管理者に確認する。機種、`levels_khz`、`background_khz`、各方向の実行計画が意図どおりか確認する。
- 機種別指定の9175Fは1ソケット・16コア、SMT無効、family 26、model 2を検査する。7373Xは16コア、[7443P](https://www.amd.com/en/products/processors/server/epyc/7003-series/amd-epyc-7443p.html)は24コアとし、どちらも1ソケット、SMT無効、family 25、model 1を検査する。[9124](https://www.amd.com/en/products/processors/server/epyc/4th-generation-9004-and-8004-series/amd-epyc-9124.html)は16コア、1ソケット、SMT無効、[family 25、model 17](https://www.spec.org/cpu2017/results/res2025q4/cpu2017-20251121-50518.pdf#page=5)を検査する。[7443Pの構成例](https://www.spec.org/cpu2017/results/res2021q3/cpu2017-20210510-26200.html)のとおり、7443PのSMT無効時だけCPU 0～23を想定する。9175F・7373X・9124はCPU 0～15を使用する。7443PのSMT有効構成ではCPU 0～47と[上記](#epyc-7443pのsmt有効構成)の対応を検査し、`--latency-only-check` が `SMT=on online=0-47 policies=48 CPU2_sibling=CPU26` を表示する。この場合、手順1の `online` は `0-47` になる。
- 全4機種で全policyの `scaling_available_frequencies` の共通部分から、1,000 MHz以上かつ機種上限（9175Fは4,200 MHz、7373Xは3,050 MHz、7443Pは2,850 MHz、9124は3,000 MHz）以下の整数MHzを抽出する。最低・最高とその中点に最も近い内側の1点を選ぶ。同距離なら低い方を使う。最低は2,000 MHz以下、最高は2,800 MHz以上、隣接差は200 MHz以上が必要。3点を選べない場合や要求がpolicyの上下限を外れる場合は停止する。
- 機種別では測定プロセスには周波数要求用FD 3だけを委譲する。ヘルパーのperfイベントの事前オープンと測定プロセス用のオープンをどちらも省く。汎用では固定周波数での照合のためFD 4も使う。

## 2. 予備測定（各方向10試行）

ここから全CPUに影響する。結果はリポジトリの外の新規ディレクトリに保存する。`pilot` と `main` はプログラムが作成するため、事前に作成しない。別実験の定常確認や旧版の予備結果は流用できない。

```bash
# 汎用ではCPU名を読み、機種別では指定した型番を使う。例 epyc9175f-latency.XXXXXXXX
cpu_tag=${runner[2]#--}
if [[ $cpu_tag == amd-acpi ]]; then
  cpu_tag=$(python3 -I -B cpu_identity.py amd-acpi 2 --slug)
fi
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/${cpu_tag:?CPU名の取得に失敗}-latency.XXXXXXXX")
printf 'Run=%s\n' "${OUT##*/}"
(
  set -eu
  test -d "$OUT"
  test -z "$(git status --porcelain)"
  git rev-parse HEAD > "$OUT/git-commit.txt"
  "${runner[@]}" --latency-only-pilot "$OUT/pilot"
  python3 -I -B grid_sweep.py pilot "$OUT/pilot" latency_only_v2
  diff -u "$OUT/pilot/"{before,after}/cpufreq.txt
  cat "$OUT/pilot/"{settings.txt,tsc.txt,plan.txt,difference-summary.csv}
  (cd "$OUT/pilot" && grep -HE '^(MEASUREMENT|LATENCY_FIXED|LATENCY_CONTROL|LATENCY_PMU|LATENCY_TSC)' *-to-*/batch-0/helper.log)
)
```

全方向で各10件中8件以上の採用、復元エラーなし、設定差分なしを確認する。各方向の `batch-0/helper.log` で両端の `LATENCY_CONTROL` 、汎用では `LATENCY_PMU` と `fd_cycles=4`、機種別では `fd_cycles=none` を確認する。校正が不安定な場合や負荷の競合が疑われる場合は本測定を保留する。

汎用で `fixed PMU frequency mismatch` や `inconsistent fixed ADD durations` が出たら、要求と実効MHz、SMT相方の動作、他の負荷を確認する。機種別で `implausible fixed ADD duration` が出て停止した場合は本測定に進まない。両端点の `LATENCY_FIXED` の `cycles` がほぼ等しく1,080から外れていれば、機種の計時コストが基準値と異なる可能性が高い。端点によって大きく異なれば、要求した周波数で動いていない可能性を疑う。どちらの場合も基準値や許容幅を変更せず、記録を添えて判断を仰ぐ。

```bash
(cd "$OUT/pilot" && grep -H '^LATENCY_FIXED' *-to-*/batch-0/helper.log)
```

## 3. 本測定（各方向10,000試行）

各方向10,000試行を1バッチで実行する。本測定は予備測定の機種、要求周波数、起動ID、ソース、ヘルパー、CPUFreq設定と復元結果を照合する。手順2を同じ版・同じホストで完了してから進む。

```bash
(
  set -eu
  test "$(cat "$OUT/git-commit.txt")" = "$(git rev-parse HEAD)"
  test -z "$(git status --porcelain)"
  dest="$OUT/main"
  "${runner[@]}" --latency-only "$OUT/pilot" "$dest"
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

本測定の測定プロセスは1方向当たり機種別1,200秒、汎用2,100秒を上限とする。予備測定は従来どおり機種別120秒、汎用210秒。各試行の復帰・目標到達の期限は変えない。

本測定では各方向の開始前に `sudo -v` で認証を確認する。直前の方向の設定復元後に再認証を求められる場合がある。開始から `方向数 × (1方向の上限秒数 + 60)` 秒経過後は次の方向を開始しない。予備測定の開始期限は30分。バッチの採用が0件の場合や復元に失敗した場合も後続を停止する。

### 中断・異常時

ヘルパーの終了を待ち、直近の `batch-0/helper.log` と実行前後の `cpufreq.txt` を確認する。復元失敗や状態不明のまま次へ進まない。`Recovery needed` が表示された場合に限り、保存状態と当該プロセスの終了を確認し、表示されたPIDで `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。以下で確認し、差が残れば管理者に連絡する。

```bash
D="$OUT/pilot"  # 本測定時は "$OUT/main"
bash production_cpu_preflight.sh --cpu 2 --out "$OUT/recovered"
diff -u "$D/before/cpufreq.txt" "$OUT/recovered/cpufreq.txt"
```

## 4. 実験プログラムが行う操作

**CPU2に固定した測定プロセス自身が周波数を要求し、そのままCPU2でADD命令列を繰り返し実行する。** 同じ命令列を実行する時間が目標周波数での校正範囲に入ったかを調べ、要求の書き込み完了から到達までの経過時間を求める。CPUの内部で周波数が切り替わる瞬間を直接観測することはできない。

### 4.1 実行開始から1方向の測定準備まで

1. [実行スクリプト](experiment_adapted.sh)が対象CPU、実行可能なCPUの範囲、CPUFreq設定、配布ファイルのハッシュを確認する。`--latency-only-check` はここで計画を表示して終了する。予備測定と本測定では変更前の設定を保存し、以下の操作に進む。
2. [TSCの校正プログラム](tsc_calibrate.c)がCPU2で約200 msのスリープを5回行い、各回のTSC増分を実際の経過時間で割る。中央値が機種別の許容範囲内（汎用では100～10,000 tick/µs）で、最大値と最小値の差が中央値の1%以下であることを確かめる。この処理は全方向の測定前に1回行う。
3. [実行計画](grid_sweep.py)では低域↔中域、中域↔高域、低域↔高域を上昇・下降に分け、固定シード `9175` で全方向の順番を決める。実際の順番を `plan.txt` に保存する。**1方向を1バッチ**とし、その方向の全試行を終えてから次の方向に進む。
4. 各バッチで[監督ヘルパー](ftalat_cpufreq_helper.c)がCPU2以外の許可されたCPUを選び、復元用に各policyのガバナー、周波数の上下限、元が `userspace` の場合の要求値、全体と各policyのBoost設定を保存する。全体のBoostを無効にし、各policyの `boost` と各CPUのMSR（HWCRのCPB_DISビット）を読み、無効化を確認する。このMSR読み取りはBoost設定の確認に使う。汎用では固定PMUカウンタを開き、機種別では開かない。
5. ヘルパーが全policyの `scaling_governor` を `userspace` に設定し、CPU2には許可範囲内の最小の対応周波数、CPU2以外の全CPUには選んだ中で最低の周波数を要求する。非対象CPUに負荷用スレッドは起動しない。
6. ヘルパーはCPU2の `policy2/scaling_setspeed` を書き込み用に開き、ファイル記述子（FD）3として一般ユーザーの[測定プロセス](latency_only.c)に渡す。測定プロセスはCPU2に固定され、通常優先度で動く。ヘルパーは別のCPUからプロセスの終了や中断を監視する。各試行の周波数要求に `sudo` や別プロセスの起動は伴わない。

### 4.2 ADD命令列の計時と到達範囲の校正

| 測る量 | 取得方法 | 用途 |
|---|---|---|
| 命令列1回のΔTSC（tick） | [計時命令](patched/rdtsc.h)で[ADD命令列](patched/loop.h)の前後のTSCを読み、終了値から開始値を引く | 同じ仕事に要した時間を比較する。4.2 tick/nsなら実行時間は `ΔTSC / 4.2` ns |
| 要求後の経過時間（µs） | `CLOCK_MONOTONIC_RAW` で要求書き込み直後と各標本の終了（校正では各ブロックの開始・終了）を計時する | 到達遅延の算出、時間切れと観測の途切れの判定に使う |

- **1標本**　`CPUID → RDTSC` の後、同じレジスタ（EAX）に1を足す命令を128個ずつ8回、計1,024個実行し、`RDTSCP → CPUID` で計時を終える。前の加算結果を次の加算に使うため、コア周波数が高いほど、この命令列を終えるまでのΔTSCは小さくなる。計時区間にはループ等の処理も含まれる。
- **校正専用の1ブロック**　100標本を続けて測る。ブロックが200 µsを超えたら無効とする。時間内の標本に0、または `--epyc9175f` で42 tickの倍数でない値があれば測定を中止する。ブロック内の中央値の2倍を超える標本を除き、90標本以上残れば平均を求める。無効なブロックは一致に数えない。生の標本はこの計算後に破棄する。
- **両端の校正**　上昇・下降のどちらでも、まず低い方、次に高い方を要求する。それぞれCPU2で時計を読み続けて200 ms負荷をかけ、設定を照合してから100ブロックを測る。各端点で90ブロック以上が有効であることを確認する。`--epyc9175f` は各端点の少なくとも1ブロックで、最小値より42 tick大きい標本を要求する。その他のモードでは端点ごとに観測したΔTSCの最大公約数を `LATENCY_TSC` に記録する。
- **到達範囲**　各端点の有効なブロック平均の中央値を使い、2点から `D(f) = a + b/f` を求める（fはMHz）。下限は `D(f)` と `D(f + 100)` の中点、上限は `D(f)` と `D(f − 100)` の中点で、両境界を含む。100 MHzは範囲を定める参照幅であり、CPUが100 MHzずつ、または1 msごとに動くことは仮定しない。**途中の周波数を100 MHzずつ順に要求する操作は行わない。**
- **校正の合否**　各端点で校正100ブロック中80個以上が範囲内に入ること、低周波側の中央値の方が大きいこと、両範囲が重ならないことを確認する。機種別では要求の取り違えを検出する補助条件として、各中央値と要求MHzの積が `1,080 × TSC増加率（tick/µs）` の±5%以内にあることを要求する。9175Fでは4,200を用いて4,536,000 tick·MHzを基準とし、7373X・7443P・9124ではTSC増加率の実測値を使う。1,080は9175Fの実測に基づく依存ADD 1,024回と計時などのコアサイクル数の目安で、7373X・7443P・9124では暫定値として予備測定で適否を確認する。到達範囲は両端の実測値から求める。各端点の中央値、換算したコアサイクル数（`中央値 × 要求MHz ÷ TSC増加率`）と1,080との比を、合否判定の前に `LATENCY_FIXED` として `helper.log` に記録する。判定は両端点の記録後に行うため、片方が外れても両端点の値が残る。

- **汎用の独立照合**　各端点で200 msの負荷後、5 msの能動待機を固定PMUとスレッドCPU時計で測る。スレッド時間が壁時計時間の90%以上で、実効MHzと要求値の差が50 MHzと要求値の5%の小さい方以内であることを確認する。さらに、低い側と高い側の換算コアサイクル数の比を0.95～1.05に制限する。汎用では1,080との比は参考値にとどめる。試行中にPMUは読まない。

### 4.3 1試行の流れ

1. CPU2がFD 3に開始周波数を書き、書き込み完了から下記と同じ移動平均・連続一致・直後検証で復帰を確認する。復帰失敗なら目標を要求しない。
2. 復帰検証が終わった時点から **5 ms＋0～999 µs** の能動待機を行う（C方式）。固定シードの疑似乱数を使う。全policyの設定を確認して開始周波数を新しい5窓で再検査し、4窓未満の一致なら目標を要求しない。準備時間は遅延に含めない。
3. CPU2が目標周波数を1回要求する。`fprintf` と `fflush` が成功した直後の `CLOCK_MONOTONIC_RAW` を **t₀** とする。
4. 直後から1標本ごとに時刻を読み、直近20標本のΔTSCの算術平均を更新する。校正用の外れ値除去は適用しない。窓の開始を1標本ずつずらし、**重複しない5窓すべて**が到達範囲内に入った最初の組を探す。先頭窓の終了を **t₁**、5窓目の終了を連続一致の確認時刻とする。標本間隔が100 µsを超えたらその標本を捨て、探索をリセットする。200 µsを超える窓は不一致とする。
5. 確認直後から新しい20標本ずつの5窓を測り、4窓以上が範囲内なら採用する。間隔100 µs超、検証全体で1 ms超、期限超過または一致不足なら棄却し、再探索しない。開始状態の再検査にもこの5窓の条件を使う。
6. 全policyを再照合する。採用時の遅延は **t₁ − t₀**。開始側と目標側の期限は独立で、各要求の完了から直後検証の終了までを含む。機種別は各40 ms。汎用は選択した最高・最低の差をΔf MHzとして `10 + ceil(Δf / 100)` msを40～80 msに制限する。これは待ち時間の上限を決めるための余裕であり、遷移のモデルには使わない。

たとえば要求後の標本番号を1から数え、最初の組が8～27、28～47、48～67、68～87、88～107なら、27番の終了が到達時刻、107番の終了が確認時刻、108～207番が検証用になる。隣接する移動平均が共有する19標本を繰り返し一致として数えない。到達時刻には20標本の実行、時計読み取り、判定処理の影響が含まれる。

### 4.4 バッチの終了から集計まで

1. 測定プロセスは予備10試行または本測定10,000試行の結果をメモリに保持し、全試行の終了後にまとめて `latency.csv` に出力する。途中で異常終了したバッチは結果が残らないことがある。
2. 測定プロセスの終了後、ヘルパーが各policyのガバナー、元が `userspace` だった場合の要求値、続いてBoost設定を復元する。中断・異常時も復元を試みる。スクリプトは終了状態、復元ログ、設定の差分を確認し、異常があれば以降のバッチを開始しない。
3. 全方向の終了後、開始前と終了後の設定をもう一度比較してから集計・作図する。周波数差の図では上昇と下降を分け、各方向の中央値と第5〜第95百分位を示す。3周波数を選べた場合のみ、上昇・下降それぞれ3点の中央値に直線を当てはめ、要求周波数差100 MHz当たりの遅延の変化量を求める。この傾きだけではCPU内部の遷移段数は特定できない。

## 5. 保存内容

各方向の `batch-0/latency.csv` に1試行1行を保存する。本測定の試行番号は各方向0～9,999。時刻は対応する要求完了からのµs。未実施・未確認の補助時刻は0、棄却時の `arrival_us` は空欄になる。

| 列 | 意味 |
|---|---|
| `trial`, `accepted`, `reason` | 0始まりの番号、採用フラグ、採否理由 |
| `return_candidate_us`, `return_confirmed_us`, `return_end_us`, `return_hits` | 開始側の先頭窓終了、5窓連続確認、検証終了または打切り、検証の一致数 |
| `jitter_us`, `baseline_hits` | 割り当てた追加待機時間、目標要求直前の一致数 |
| `candidate_us`, `confirmed_us`, `end_us`, `validation_hits` | 目標側の先頭窓終了、5窓連続確認、検証終了または打切り、検証の一致数 |
| `arrival_us` | 採用した試行の `candidate_us` |

- `return_timeout` と `return_validation` は開始側の連続一致待ちの期限切れと直後検証失敗。`baseline` は待機後の再検査失敗。目標側では `timeout`、`validation`、採用なら `ok`。
- 生ΔTSCの時系列は保存しない。`settings.txt` は方式と条件、`identity.txt` は照合情報、`difference-summary.csv` は方向別集計。`steps` は周波数差の100 MHz換算値で実測段数とは異なる。2周波数では `difference-fit.csv` は見出しのみ。
- 方向別の試行順とヒストグラム、周波数差と遅延の図をPNGとSVGに保存する。ヒストグラムは軸と階級幅を統一する。再作図は `bash plot_results.sh --offline "$OUT/main"`。

## 6. 以前の結果との比較

旧 `latency_only_v1` は開始要求後に40 ms＋追加時間を待ち、100標本ブロック3連続と続く4/5で判定した。旧記録の再集計は可能だが、新版と混ぜず、予備測定からやり直す。過去の時系列で移動平均を再計算しても、C方式による試行間隔の変化や各標本の正確な終了時刻は再現できない。
