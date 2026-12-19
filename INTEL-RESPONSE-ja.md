# Intel CPUで単発の周波数要求前後を2 ms観測する

ΔTSCのみを連続記録する場合は、[TSC版の手順1](INTEL-TSC-ja.md)から進める。PMUによる10 µs窓の事前確認もその手順に含まれる。

**目的**　到達までの途中に、複数の周波数で性能がしばらく一定になる区間があるかを調べる。1回の要求を別の物理コアから出し、対象CPUでPMUによる実効周波数と依存ADD命令列のΔTSCを同じ試行・同じ時間軸に記録する。CPU内部の倍率レジスタは読まない。

- 版は `intel-response-v1`。入口は [experiment_intel_response.py](experiment_intel_response.py)、[観測処理](intel_response.c)、[集計・作図](analyze_intel_response.py)。手順1で使用コミットを確認し、手順2で記録する。
- [高頻度交互要求](INTEL-PERIODIC-ja.md)とは別実験。書き込みの実行中も観測する。過去の同一スレッドからの単発要求とは、書き込み側CPU・優先度・背景・測定負荷が異なる。
- **予備測定・本測定とも、対象以外の全オンラインCPUに800 MHzを要求する。** 制御CPUとSMT相方も含み、他の利用者の処理も遅くなり得る。全policyの変更が許可された時間帯に限り実行する。全体のBoost、周波数上下限、SMT、CPUのオンライン状態、カーネルやPMUの権限設定は変更しない。SCHED_OTHERで実行する。

| CPU | 過去に測った対象 | 過去のSMT相方 | 低域 ↔ 高域 | 遷移図の上昇側フォルダ |
|---|---|---|---|---|
| Xeon E-2136 | CPU2 | CPU8 | 1.5 ↔ 2.8 GHz | 1500-to-2800 |
| Xeon Gold 6326 | CPU2 | なし | 1.5 ↔ 2.8 GHz | 1500-to-2800 |
| Core i5-6200U | CPU1 | CPU3 | 1.5 ↔ 2.3 GHz | 1500-to-2300 |

## 1. 取得・ビルドと読み取り専用の確認

対象CPUと制御CPUの物理コアを使用できる時間に、一般ユーザーの同じBashで進める。対象は上表の実機で現在の構成を確認して選ぶ。CPU名・ベンダー・ファミリー・モデルで機種を検査する。同型機の個体までは識別しない。各節で失敗したら後続に進まない。

```bash
cd "$(git rev-parse --show-toplevel)"
CPU=2                   # Core i5-6200Uでは1
OPT=(--cpu "$CPU" --window-us 5)
# 2.05 GHzも対照に加える場合は、ここで次の行を有効にする
# OPT+=(--midpoint)
(
  set -eu
  test -z "$(git status --porcelain)"
  git pull --ff-only origin main
  git log -1 --oneline
  sha256sum --quiet -c SHA256SUMS
  taskset -pc $$
  python3 -I -B experiment_intel_response.py --check "${OPT[@]}"
  bash plot_results.sh --check
  bash plot_results.sh --offline --check
  bash run_ftalat.sh --self-test
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
)
```

- `--check` はCPU設定を書き換えずに、対象CPU、同一コアの論理CPU一覧（siblings）、別物理コアの制御CPU候補、対象policyの共有範囲・ドライバ・上下限と固定対照の要求値を表示する。対象は intel_cpufreq の userspace が利用できる単独policyに限る。実際の制御CPUは実行後の `CONTROLLER` とも照合する。
- 初回の作図準備にはuv、NumPy、Matplotlibが必要。ビルドと自己テストはCPUFreq設定を書き換えない。通常の再ビルドだけなら `bash run_ftalat.sh --build-only` を使う。
- 今回は権限分離ヘルパーの変更はない。`cmp` が一致すれば再設置不要。不一致・未設置なら停止し、[ヘルパー更新の条件](EPYC9175F-ja.md#3-ヘルパーの一致確認)を確認する。更新は利用中の実験や未復元状態がなく、管理者が許可し旧版とハッシュを保管した場合だけ `bash run_ftalat.sh --install-helper` を使い、再度照合する。設置の変更は永続する。戻す場合は管理者が保存した旧版を復元し、ハッシュを照合する。
- `--check` で `background_scope=all`、`background_requested_khz=800000` と `background_policies` の一覧を確認する。非対象の全policyでuserspaceと800 MHzが利用可能かを上下限・周波数表（存在時）で検査する。未対応なら中止し、下限は変更しない。800 MHzは要求値で、SMT相方を含む各CPUの実効値は保証されない。
- 旧版の `--sibling-low` は廃止した。旧版の予備測定は流用せず、下記の `--allow-all-policies` を付けて新規に測る。指定なしで測定を開始することはできない。

## 2. 予備測定

作図用パッケージは事前に準備し、測定後はオフラインで作図する。結果はリポジトリ外に保存する。空き容量は最低512 MiBとし、クォータも確認する。実験用ディレクトリを使い回さない。

```bash
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/intel-response.XXXXXXXX")
printf 'Run=%s\n' "${OUT##*/}"
(
  set -eu
  test -d "$OUT"
  test -z "$(git status --porcelain)"
  git rev-parse HEAD > "$OUT/git-commit.txt"
  sudo -v
  python3 -I -B experiment_intel_response.py --allow-all-policies --pilot "$OUT/pilot" "${OPT[@]}"
  grep -Fx 'HELPER_RESTORATION errors=0 child_status=0' "$OUT/pilot/helper.log"
  cat "$OUT/pilot/status.json" "$OUT/pilot/summary.json"
)
```

- `helper.log` の `scope=all`、`BACKGROUND requested_khz=800000` のpolicy数と非対象の各 `baseline=800000` を確認する。制御CPUも低速になるため、`trials.csv` の `write_ns` と開始状態も確認する。
- まず固定対照の `fixed-1500`、`fixed-2000`、`fixed-2100`、高域の図を見る。追加対照を選ぶと `fixed-2050` も生成する。各対照3試行、上昇・下降各10試行。各結果の `ready` と復元の `restored`・`complete` を確認する。
- 開始状態と有効時間の基準に全固定試行と上下各8/10試行以上が合格し、固定対照の有効窓の95%以上が各要求値±5%なら `ready` が真。これは測定品質の条件である。2.0 GHzと2.1 GHzを区別できるかは別に `controls_100mhz_resolved` で示す。
- 5 µs窓で欠測が多ければ、`OPT=(--cpu "$CPU" --window-us 10)` に変え、元の追加オプションがあれば再指定し、事前確認からやり直す。10 µs窓は細かい段差を平均化しやすい。周波数要求が範囲外のときに上下限を拡大したり、カウンタを開けないときにシステム全体の権限を緩和したりしない。

## 3. 本測定と再作図

```bash
(
  set -eu
  test "$(cat "$OUT/git-commit.txt")" = "$(git rev-parse HEAD)"
  test -z "$(git status --porcelain)"
  sudo -v
  python3 -I -B experiment_intel_response.py --allow-all-policies --run "$OUT/pilot" "$OUT/main" "${OPT[@]}"
  grep -Fx 'HELPER_RESTORATION errors=0 child_status=0' "$OUT/main/helper.log"
  cat "$OUT/main/status.json" "$OUT/main/summary.json"
)
```

- 同一起動・同一設定・同一バイナリ・配布ファイルのハッシュ、合格した予備結果と復元状態を確認し、固定対照各3回と上昇・下降各100回を実行する。追加対照を含めても最大215試行。測定プロセスには出力込みで40秒の上限、ヘルパーの呼び出しには50秒で終了要求を送る。解析・作図は復元後に実行する。
- 最初は各条件の試行0を作図する。別の試行を確認するときは、例えば次のように実行する。対象の周波数設定には書き込まない。試行番号は方向別に0始まり。固定対照は常に試行0を再作図する。

```bash
python3 -I -B experiment_intel_response.py --plot "$OUT/main" --trial 9
```

## 4. プログラムが行う操作

1. ヘルパーが全オンラインpolicyのガバナー、周波数上下限、元がuserspaceなら要求値を保存し、ガバナーをuserspaceにする。非対象policyごとに800,000 kHzを1回書き込み、全試行が終わるまで維持する。対象policyの `scaling_setspeed` をFD 3、測定スレッドのPMUコアサイクルイベントをFD 4として一般ユーザーの測定プロセスに渡す。制御スレッドは対象と別の物理コアでFD 3に書き込む。測定スレッドは対象CPUに固定される。
2. 低域、2.0 GHz、2.1 GHz、高域（任意で2.05 GHz）の順に同じ値を再要求する固定対照を3巡する。続いて低域から高域、高域から低域を交互に測る。各試行の先頭で開始周波数を要求し、約20 msに0〜999 µsのずれを加えた時間だけ待つ。
3. 切り替え予定の約200 µs前に観測を始める。制御スレッドが目標値を1回だけ書き込む。開始・完了を記録し、書き込み完了を0 µsとして、2,000 µsをカバーするまで観測を続ける。書き込み中の変化も残る。予定時刻から完了まで1 msを超える等の異常時は停止する。
4. 観測中は5 µs（指定時10 µs）ごとにPMUを読み、その間に同一レジスタへの依存ADD 1,024命令を繰り返す。1回ごとにRDTSCとRDTSCPの差、開始・終了の壁時計時刻を記録する。要求側・観測側の時刻は共通の CLOCK_MONOTONIC_RAW。実効周波数は `1,000 × Δコアサイクル数 / 実際の窓幅(ns)` MHzで、100 MHz刻みに丸めない。TSC増加率にEPYCの4.2 GHzを流用しない。
5. 試行中はメモリに保持し、全試行後に一括出力する。測定終了後に全policyのガバナーと元のuserspace要求値を復元し、事前設定と照合してから解析する。途中で異常終了すると未出力の試行が失われる場合がある。

## 5. 有効窓と図の読み方

- PMU窓は前後の読み取りが成功し、サイクル増分が正、窓幅が指定値の75〜125%、スレッド実行時間が窓幅の95〜105%、両端の読み取り所要時間が各々窓幅指定値の20%以下、イベントの実行時間と有効時間の増分が一致する場合に有効とする。読み取りはRDPMCを優先し、利用できなければFD 4のreadを使う。
- 書き込み開始前150 µs内に完全に収まる有効窓が5個以上あり、その周波数中央値が開始側±5%なら開始状態に合格。完了後0〜2,000 µsに完全に収まる有効窓のうちADD標本がある窓の時間の合計が1,800 µs以上なら、開始状態との両条件で `quality_ok=1`。本測定も各方向80%以上を要求する。目標への到達を条件に試行を取り除くことはない。
- **判定の区別**　この実験は到達遅延の自動判定を行わない。0 µsは要求の書き込み完了、`quality_ok` は観測後の品質判定。最初の変化と目標での持続は図と記録から別々に確認する。末尾200 µsの中央値は補助情報である。

| 出力 | 内容 |
|---|---|
| `settings.json`、`after.json`、`helper.log`、`status.json` | CPU、policy、実行条件、版のハッシュ、復元・完了の記録 |
| `capture.csv` | R行は通し番号、開始・目標kHz、開始側書込完了、目標予定・開始・完了、P行数、A行数。続くP行は時刻、累積サイクル、スレッドCPU時間、読み取り所要時間、イベント有効・実行時間、成否。A行はADDの開始・終了、ΔTSC。時間はns、ΔTSCはtick。各行種別をまとめて出力する |
| `windows.csv` | 書き込み完了基準の窓の始終（ns）、PMU有効フラグ、実効MHz、窓内ADD標本数とΔTSC中央値。無効周波数は空欄 |
| `trials.csv`、`summary.json` | 書き込み時間、開始状態、有効時間率、末尾の周波数、固定対照のP5・中央値・P95、品質判定 |
| `各条件/frequency-000.png`、`ticks-000.png` | 試行0の−100〜2,000 µs。橙の帯が書き込み中、破線が完了。横線はPMU窓、ΔTSCは1標本ごとに点で表示。末尾 `-early.png` は−100〜150 µs |
| `各方向/frequency-trials.png`、`ticks-trials.png` | 全試行のヒートマップ。横軸は完了後の時間、縦軸は試行番号。窓中央で時間区分に割り当て、同じ区分は平均、欠測は白。ΔTSC側は有効窓内の中央値を使う |

上昇・下降と各固定対照は別画像にし、同じ測定内で軸範囲を揃える。個別のΔTSC図にはPMUの品質判定とは独立に生標本を使う。縦軸外の標本もCSVに残る。ヒートマップだけで判断せず、必ず個別試行を確認する。

### 離散的な変化の確認

1. 2.0と2.1 GHzの各固定対照で、実効MHzのP5〜P95が低い方から順に重ならず、窓内のΔTSC中央値のP5〜P95も逆順で重ならない場合に `controls_100mhz_resolved=true` とする。この2点付近での識別の目安であり、実際の設定幅を100 MHzと決める条件ではない。
2. 中間値にも関心がある場合、両段階で `--midpoint` を指定し2.05 GHzを再要求する。2.0または2.1 GHzの固定対照と重なるか、中間に安定するか、2値の間を往復するかを両指標で見る。周波数表にない、またはドライバが受理しない場合はその条件を除いて最初から行う。OSやドライバでの丸めとCPU内部の動作を区別できない場合がある。
3. 上下の個別試行で、初期値と終値の間の同じ水準が複数の有効窓にわたって続き、同時にΔTSCにも逆方向の変化が現れるかを確認する。固定対照にも出る揺れや、ΔTSCだけが離散化する現象は区別する。周波数が切り替わる瞬間を含む窓では、2値を平均しただけでも中間値になる。
4. 必要なら5 µsと10 µsの別測定を比較する。時間分解能より短い段、2 ms以降の挙動は判定できない。複数試行の平均曲線だけから中間段の存在を結論づけない。

## 6. 異常終了と復元

中断やタイムアウト時はヘルパーが子の終了を待って復元する。後続は実行せず、該当ディレクトリの `helper.log` と `settings.json` を確認する。`after.json` があれば元の設定と照合する。復元が不明のまま再実行しない。

```bash
D="$OUT/pilot"       # 本測定時は "$OUT/main"
cat "$D/helper.log" "$D/status.json"
python3 -I -B experiment_intel_response.py --check "${OPT[@]}"
```

`Recovery needed` が出たときは保存状態と該当プロセスの終了を確認し、表示されたPIDだけに `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を使う。その後 `--check` のpoliciesと `settings.json` のenvironment内のpoliciesを比較する。差分が残る、または復元記録が見つからない場合は管理者に連絡する。復元済みで作図だけが失敗した場合は上の `--plot` を使う。再作図だけでは失敗した予備測定を本測定の前提に変更しない。
