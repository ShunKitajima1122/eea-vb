# EPYC 9175Fで遷移遅延を測る

EPYC 7373Xでは[7373X用の手順](EPYC7373X-LATENCY-ja.md)を使う。

実行入口は `bash experiment_adapted.sh` の `--latency-only-check`、`--latency-only-pilot`、`--latency-only`。測定方法の識別子は `latency_only_v1`。CPU2で1.5、2.8、4.2 GHzの全6方向を1巡する。予備測定は各方向10回（計60回）、**本測定は各方向1,000回（計6,000回）**。棄却分は補充しない。

[実験プログラムが行う操作](#4-実験プログラムが行う操作)では、CPU2への要求と計時の順序を1.5 → 4.2 GHzの例で示す。

**共有環境への影響**　前回の[40 ms測定](EPYC9175F-SWEEP-ja.md)と同じ背景条件を保つため、各バッチで全16 policyをuserspaceにし、非対象15 CPUに1.5 GHzを要求し、全体のBoostを一時無効化する。この範囲の変更とCPU2の連続負荷が許可された専用時間帯だけ実施する。通常優先度の一般ユーザーで実行し、測定の権限操作は既存の監督ヘルパーに限定する。SMT、CPUのオンライン状態、周波数上限、IRQ設定は変えない。

## 1. 取得と事前確認

同じ一般ユーザーのBashで各節を順に実行する。途中でエラーが出たら次に進まない。以下はCPU設定に書き込まない。初回の作図環境準備はuvとネットワークが必要。

```bash
cd ~/eea/v-b/eea-vb
(
  set -eu
  test -z "$(git status --porcelain)"
  git pull --ff-only origin main
  git log -1 --oneline
  bash experiment_adapted.sh --latency-only-check
  taskset -pc $$
  cat /sys/devices/system/cpu/online
  bash plot_results.sh --check
  bash plot_results.sh --offline --check
  bash run_ftalat.sh --self-test
  bash run_ftalat.sh --build-only
  bash build_adapted_ftalat.sh --latency-only
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
)
```

- 読み取り専用の確認はCPU型番・署名、CPU2と制御用CPUのaffinity、全16 CPUのpolicy共有範囲・SMT相方・ドライバ・周波数範囲、配布ファイルのハッシュと実行計画を検査する。
- 最後の `cmp` で相違があれば測定を止める。今回のヘルパーには `--no-cycles` が必要。旧版とバージョン表示が同じでも完全一致を要求する。[ヘルパーの一致確認と更新](EPYC9175F-ja.md#3-ヘルパーの一致確認)に従い、管理者が許可し、実行中の測定や未復元状態がなく、旧版とハッシュを保管した場合のみ `bash run_ftalat.sh --install-helper` を行い、再度 `cmp` する。共有ファイルの更新は実験後も残る。戻す場合は管理者が保管済みの旧版を復元しハッシュを確認する。
- 測定プロセスには周波数要求用FD 3だけを委譲する。ヘルパーのperfイベントの事前オープンと測定プロセス用のオープンをどちらも省く。従来の測定モードでは引き続きFD 4を使う。

## 2. 予備測定

ここから全CPUに影響する。結果はリポジトリの外の新規ディレクトリに保存する。別実験の定常確認や旧方式の予備結果は流用しない。

```bash
mkdir -p "$HOME/eea/v-b/results"
OUT=$(mktemp -d "$HOME/eea/v-b/results/epyc9175f-latency.XXXXXXXX")
printf 'OUT=%s\n' "$OUT"
(
  set -eu
  test -d "$OUT"
  test -z "$(git status --porcelain)"
  git rev-parse HEAD > "$OUT/git-commit.txt"
  bash experiment_adapted.sh --latency-only-pilot "$OUT/pilot"
  python3 -I -B grid_sweep.py pilot "$OUT/pilot" latency_only_v1
  diff -u "$OUT/pilot/"{before,after}/cpufreq.txt
  cat "$OUT/pilot/difference-summary.csv"
)
```

全6方向で各10件中8件以上の採用、復元エラーなし、設定差分なしを確認する。各方向の `batch-0/helper.log` で両端の `LATENCY_CONTROL` と `fd_cycles=none` を確認する。校正が不安定な場合や負荷の競合が疑われる場合は本測定を保留する。

## 3. 本測定

各方向1,000試行を1バッチで実行する。従来の到達遅延と要求前の待機時間から見込んだ6方向の測定時間は約6分。校正、設定の確認・復元、集計・作図の時間は別にかかる。旧版の予備結果は使わず、この版で手順2を完了してから進む。

```bash
(
  set -eu
  test "$(cat "$OUT/git-commit.txt")" = "$(git rev-parse HEAD)"
  test -z "$(git status --porcelain)"
  dest="$OUT/main"
  bash experiment_adapted.sh --latency-only "$OUT/pilot" "$dest"
  grep -qx 'state=complete' "$dest/comparison-status.txt"
  grep -qx 'trials_per_condition=1000' "$dest/settings.txt"
  python3 -I -B - "$dest/difference-summary.csv" <<'PY'
import csv, sys
with open(sys.argv[1]) as f:
    rows = list(csv.DictReader(f))
if len(rows) != 6 or any(int(row['attempted']) != 1000 for row in rows):
    sys.exit("Expected 1,000 trials in each of six directions")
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

- 予備と同じ起動・ソース・ヘルパー・CPUFreq設定を確認する。方向ごとに1バッチで設定を復元し、成功後に次へ進む。測定プロセスごとに120秒上限。開始から30分以降は次のバッチを開始しない。バッチで採用0件なら停止する。
- **中断・異常時**　後続を止め、ヘルパーの終了を待つ。直近の `batch-0/helper.log` と実行前後のcpufreq.txtを確認する。復元エラーまたは不明なら再測定しない。`Recovery needed` と表示された場合は保存状態と該当プロセスの終了を確認し、表示されたPIDだけに `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を使う。`bash run_ftalat.sh --cpu 2 --out "$OUT/recovered"` で読み直し、当該測定の `before/cpufreq.txt` と比較する。相違が残る場合は管理者に連絡する。

## 4. 実験プログラムが行う操作

**CPU2に固定した測定プロセス自身が周波数を要求し、そのままCPU2でADD命令列を繰り返し実行する。** 同じ命令列を実行する時間が目標周波数での校正範囲に入ったかを調べ、要求の書き込み完了から到達までの経過時間を求める。CPUの内部で周波数が切り替わる瞬間を直接観測することはできない。

### 4.1 実行開始から1方向の測定準備まで

1. [実行スクリプト](experiment_adapted.sh)が対象CPU、実行可能なCPUの範囲、CPUFreq設定、配布ファイルのハッシュを確認する。`--latency-only-check` はここで計画を表示して終了する。予備測定と本測定では変更前の設定を保存し、以下の操作に進む。
2. [TSCの校正プログラム](tsc_calibrate.c)がCPU2で約200 msのスリープを5回行い、各回のTSC増分を実際の経過時間で割る。中央値が4,200 tick/µsの±0.5%以内で、最大値と最小値の差が中央値の1%以下であることを確かめる。この処理は6方向の測定前に1回行う。
3. [実行計画](grid_sweep.py)では1.5 ↔ 2.8、2.8 ↔ 4.2、1.5 ↔ 4.2 GHzを上昇・下降に分け、固定シード `9175` で6方向の順番を決める。実際の順番を `plan.txt` に保存する。**1方向を1バッチ**とし、その方向の全試行を終えてから次の方向に進む。
4. 各バッチで[監督ヘルパー](ftalat_cpufreq_helper.c)がCPU2以外の許可されたCPUを選び、復元用に各policyのガバナー、周波数の上下限、元が `userspace` の場合の要求値、全体と各policyのBoost設定を保存する。全体のBoostを無効にし、各policyの `boost` と各CPUのMSR（HWCRのCPB_DISビット）を読み、無効化を確認する。このMSR読み取りはBoost設定の確認に使う。サイクルカウンタは開かない。
5. ヘルパーが全16 policyの `scaling_governor` を `userspace` に設定し、CPU2には許可範囲内の最小の対応周波数、残り15 CPUには1.5 GHzを要求する。非対象CPUに負荷用スレッドは起動しない。
6. ヘルパーはCPU2の `policy2/scaling_setspeed` を書き込み用に開き、ファイル記述子（FD）3として一般ユーザーの[測定プロセス](latency_only.c)に渡す。測定プロセスはCPU2に固定され、通常優先度で動く。ヘルパーは別のCPUからプロセスの終了や中断を監視する。各試行の周波数要求に `sudo` や別プロセスの起動は伴わない。

### 4.2 ADD命令列の計時と到達範囲の校正

| 測る量 | 取得方法 | 用途 |
|---|---|---|
| 命令列1回のΔTSC（tick） | [計時命令](patched/rdtsc.h)で[ADD命令列](patched/loop.h)の前後のTSCを読み、終了値から開始値を引く | 同じ仕事に要した時間を比較する。4.2 tick/nsなら実行時間は `ΔTSC / 4.2` ns |
| 要求後の経過時間（µs） | `CLOCK_MONOTONIC_RAW` で要求書き込み直後と各ブロックの開始・終了を計時する | 到達遅延の算出、時間切れと観測の途切れの判定に使う |

- **1標本**　`CPUID → RDTSC` の後、同じレジスタ（EAX）に1を足す命令を128個ずつ8回、計1,024個実行し、`RDTSCP → CPUID` で計時を終える。前の加算結果を次の加算に使うため、コア周波数が高いほど、この命令列を終えるまでのΔTSCは小さくなる。計時区間にはループ等の処理も含まれる。
- **1ブロック**　100標本を続けて測る。ブロックが200 µsを超えたら無効とする。時間内の標本に0または42 tickの倍数でない値があれば測定を中止する。ブロック内の中央値の2倍を超える標本を除き、90標本以上残れば平均を求める。無効なブロックは一致に数えない。生の標本はこの計算後に破棄する。
- **両端の校正**　上昇・下降のどちらでも、まず低い方、次に高い方を要求する。それぞれCPU2で時計を読み続けて200 ms負荷をかけ、設定を照合してから100ブロックを測る。各端点で有効なブロックが90個以上あり、同一ブロック内に42 tick離れた標本の組が観測されることを確認する。
- **到達範囲**　各端点の有効なブロック平均の中央値を使い、2点から `D(f) = a + b/f` を求める（fはMHz）。下限は `D(f)` と `D(f + 100)` の中点、上限は `D(f)` と `D(f − 100)` の中点で、両境界を含む。100 MHz刻みは隣接する周波数との境界を計算するための仮定である。**途中の周波数を100 MHzずつ順に要求する操作は行わない。**
- **校正の合否**　各端点で校正100ブロック中80個以上が範囲内に入ること、低周波側の中央値の方が大きいこと、両範囲が重ならないことを確認する。要求の取り違えを検出する補助条件として、各中央値と周波数の積が4,536,000 tick·MHzの±5%以内であることも要求する。この基準は1,080 × 4,200 MHzで求めた。1,080は依存ADD 1,024回と計時などに要するコアサイクル数の目安で、実測したΔTSCと要求周波数から換算した。校正の妥当性確認にのみ使う。到達範囲は両端の実測値から求める。

### 4.3 1試行の流れ（1.5 → 4.2 GHzの例）

| 順序 | CPU2で行う操作 | 判定と時刻 |
|---|---|---|
| ① 開始状態を作る | [周波数要求処理](patched/FreqSetter.c)でFD 3に `1500000`（kHz）を書き、出力をフラッシュする。時計を読み続けて40 msと疑似乱数で決めた0〜999 µsの追加負荷をかける | この準備時間は遅延に含めない |
| ② 開始状態を確かめる | 全policyの設定を照合し、CPU2で5ブロックを測る | 1.5 GHzの範囲に入るものが4個未満なら `baseline` とし、目標要求を出さずにこの試行を終える |
| ③ 目標を1回要求する | 同じFDに `4200000`（kHz）を書き、`fflush` が成功した直後に時計を読む | この時刻を `t₀` とする。書き込み処理自体の所要時間は含めない |
| ④ 到達を探す | 待ち時間を挟まずにブロックを繰り返し測り、各平均を4.2 GHzの範囲と比較する | 初めて3個連続で一致したとき、その**先頭ブロックの終了時刻**を `t₁` とする。不一致またはブロック間の空白が100 µsを超えると連続数をリセットする |
| ⑤ 直後の状態を確かめる | 続く5ブロックを測る | 4個以上一致すれば採用する。検証中に100 µsを超える空白がある場合や一致が足りない場合は棄却し、再探索しない |
| ⑥ 試行を終える | 設定を再照合し、次の試行では再び1.5 GHzを要求する | 採用時の `arrival_us = (t₁ − t₀) / 1000`（両時刻はns）。開始周波数へ戻す遷移はこの方向の遅延に含めない |

次の模式例では、○は目標範囲内、×は範囲外のブロックを表す。各記号の位置はブロックの終了時点を示す。

```text
t₀ → [ × × × ] → [ ○₁ ○₂ ○₃ ] → [ ○₄ ○₅ × ○₇ ○₈ ]
                   ○₁ で t₁ を記録
                         ○₃ で3連続を確認
                                             ○₈ で採用を決定
```

採用が決まるのは最後の○を測り終えた時点だが、報告する遅延は3連続一致の先頭の○₁までの時間である。判定はブロック単位なので、ブロック内のどの時点で性能が変わったかは分からない。

**要求前の40 msは負荷をかける時間、要求後の40 msは検証完了までの上限**である。上限までに3連続一致を確認できなければ `timeout`、確認後に検証が完了しなければ `validation` とする。検証が済めば残り時間を待たずに終える。38〜40 msの持続確認、スレッドCPU時間による実行割合の確認、サイクル数による周波数照合は行わない。割り込みの影響や到達後の推移を調べる場合は[時系列測定](EPYC9175F-SWEEP-ja.md)を使う。

### 4.4 バッチの終了から集計まで

1. 測定プロセスは予備10試行または本測定1,000試行の結果をメモリに保持し、全試行の終了後にまとめて `latency.csv` に出力する。途中で異常終了したバッチは結果が残らないことがある。
2. 測定プロセスの終了後、ヘルパーが各policyのガバナー、元が `userspace` だった場合の要求値、続いてBoost設定を復元する。中断・異常時も復元を試みる。スクリプトは終了状態、復元ログ、設定の差分を確認し、異常があれば以降のバッチを開始しない。
3. 6方向の終了後、開始前と終了後の設定をもう一度比較してから集計・作図する。周波数差の図では上昇と下降を分け、各方向の中央値と第5〜第95百分位を示す。上昇・下降それぞれ3点の中央値に直線を当てはめ、要求周波数差100 MHz当たりの遅延の変化量を求める。この傾きだけではCPU内部の遷移段数は特定できない。

## 5. 保存内容

- 各方向の `batch-0/latency.csv` は1試行1行。本測定ではヘッダーを除き1,000行（試行番号0〜999）。試行番号、採否、到達遅延（µs）、理由、開始側・直後の一致数をバッチ終了後に出力。棄却時の遅延は空欄。理由は `baseline`（開始側不一致）、`timeout`（未確認）、`validation`（確認後の検証失敗・時間切れ・ブロック間隔超過）。
- 生ΔTSC、ブロック時系列、サイクル数、スレッドCPU時間は保存しない。校正の帯と一致数、実行条件、復元確認、再現に必要な版の情報は残す。
- uvのNumPy・Matplotlibで測定後に集計し、方向別の試行順とヒストグラム、全体の周波数差と遅延の図をPNGとSVGで保存する。分布は採用試行のみ。再作図は `bash plot_results.sh --offline "$OUT/main"`。

## 6. 従来の結果との比較

以下は過去の時系列データによる判定の検証結果である。今回の各方向1,000試行の集計には含めない。

保存済みの40 ms測定2回分（6方向 × 100試行 × 2）に対し、記録されたブロック時刻とΔTSCで新しい判定を再現した。比較対象は両データとも従来のモデル帯方式（50e50ec）。新旧とも採用した1,199件中1,180件で到達時刻が一致し、19件では新方式が最大147.171 µs早かった。従来は38〜40 msに有効ブロックがなかった1件も、直後の検証に合格したため新方式では採用された。

この比較で評価したのは判定条件の違いだけである。計測処理を減らすとブロック間隔や次の試行の開始時刻も変わるため、実機での遅延分布への影響は新たに測定する必要がある。従来方式と新方式の試行を混ぜて集計しない。
