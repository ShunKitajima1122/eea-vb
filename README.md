# CPU コア周波数の遷移遅延と要求後 30 ms の周波数応答

## 主要な 4 実験

**遷移遅延** は、周波数の要求を書き終えてから目標の実行性能に達するまでの時間です。 **30 ms の周波数応答** は、書き込み完了を 0 として、途中でどのように周波数が変わるかを推定した時系列です。

| 実験・手順書 | 実行入口とモード | 方向数 | 予備 → 本測定（各方向） |
|---|---|---:|---:|
| [① AMD の遷移遅延](EPYC-LATENCY-ja.md) | [experiment_adapted.sh](experiment_adapted.sh) `--latency-only` | 2 または 6 | 10 → 10,000 試行 |
| [② Intel の遷移遅延](INTEL-TRANSITIONS-ja.md#4-周波数要求遅延測定) | [experiment_intel_transitions.py](experiment_intel_transitions.py) `--mode latency` | 6 | 10 → 10,000 試行 |
| [③ AMD の 30 ms 周波数応答](EPYC-30MS-ja.md) | [experiment_adapted.sh](experiment_adapted.sh) `--trace-30ms` | 2 または 6 | 2 → 10 試行 |
| [④ Intel の 30 ms 周波数応答](INTEL-TRANSITIONS-ja.md#5-30-ms-周波数測定) | [experiment_intel_transitions.py](experiment_intel_transitions.py) `--mode 30ms` | 6 | 2 → 10 試行 |

2 点なら低↔高の 2 方向、3 点なら低↔中・低↔高・中↔高の 6 方向です。表は予定試行数です。遅延では開始側の検証に失敗して目標値を要求しなかった試行も棄却数に含めます。Intel はどちらの実験も [共通手順 1～3](INTEL-TRANSITIONS-ja.md) で 3 点を探索してから、手順 4 または 5 に進みます。

両社で遅延判定と 30 ms 観測のコードを共有しています。低→高という方向名が同じでも、要求する MHz、非対象 CPU の設定、校正と観測で許すブロックの長さが異なるため、比較前に実際の条件を確認してください。

[実行前の確認](#実行前の確認) · [AMD と Intel の条件差](#amd-と-intel-の測定条件の違い) · [共通の測定手順](#4-実験に共通する測定手順) · [保存と復元](#3-保存復元と結果の比較) · [参考実験](#参考)

## 実行前の確認

**4 実験とも全ソケットの全オンライン CPUFreq policy と Boost／Turbo に影響します。** Intel の 3 点探索も同じ範囲に作用します。共有サーバーでは、この範囲の変更が許可された専用時間帯に実施してください。

[取得・更新手順](GIT-SERVER-ja.md) に従って最新の `main` を取得し、一般ユーザーでリポジトリ直下から実行します。ホスト、CPU2 の policy と SMT 相方、利用可能な別の物理コアを確認し、対象に合う読み取り専用チェックを選びます。

```bash
# AMD
bash experiment_adapted.sh --latency-only-check
EPYC_VOLTAGE=required bash experiment_adapted.sh --trace-30ms-check

# Intel
python3 -I -B experiment_intel_transitions.py --check
python3 -I -B experiment_intel_transitions.py --check --mode 30ms --voltage auto
```

- チェックでは周波数を変更しません。実機での PMU の動作や要求への追従は、探索・校正で検査します。Intel で `base_frequency` を取得できない場合は、対象機で確認した上限を `--fallback-max-khz` で指定します。
- 上表の手順書の先頭から、作図環境の準備、ビルド、共有ヘルパーの照合・必要時の導入、Intel の探索、予備測定、本測定の順に進みます。ヘルパーの導入・更新は実験後も残ります。実行入口全体に `sudo` を付けず、試行中に `sudo` を呼びません。
- 実行版を `git rev-parse HEAD` で記録し、結果はリポジトリ外の新規ディレクトリに保存します。手順書の既定は `../results` です。 `SHA256SUMS` が変わる文書更新でも、旧版の予備結果や Intel の探索結果は流用できません。

## AMD と Intel の測定条件の違い

### 対象 CPU と変更範囲

| 項目 | AMD（①③） | Intel（②④） |
|---|---|---|
| [CPU 識別](cpu_identity.py) とドライバー | `AuthenticAMD` 、 `acpi-cpufreq` 。 `amd_pstate` 系は対象外 | `GenuineIntel` 、 `intel_cpufreq` （passive）。 `intel_pstate` 表示の active や `acpi-cpufreq` は対象外。型番文字列と family、model も検査 |
| 追加のハードウェア要件 | `msr` フラグと全オンライン CPU の `/dev/cpu/N/msr` が必要 | MSR デバイスは不要。 `intel_pstate/no_turbo` が必要 |
| オンライン CPU と policy | CPU0 から連続、3～4,096 論理 CPU。CPU 番号と policy 番号が一致し、余分な policy がないこと | 番号の連続性や CPU 番号との一致は不要。 `affected_cpus` が空の policy は除き、オンライン CPU 全体を重複なく覆うこと |
| SMT と周波数ドメイン | 全 CPU のソケット・コア・相方の整合性を検査。 `freqdomain_cpus` に同一コアの相方とオフライン CPU 以外の他 CPU を許さない | CPU2 と相方の対応を相互確認。全 policy の単独所属を確認し、AMD の `freqdomain_cpus` 検査は行わない |
| 実行許可 | 予備・本測定でモードの前に `--allow-global` | 探索・予備・本測定で `--allow-all-policies` |
| Boost / Turbo の制御 | `cpufreq/boost=0` と各 policy の `boost=0` を確認。全オンライン CPU の HWCR bit 25（CPB 無効）も照合 | `intel_pstate/no_turbo=1` を確認。存在する `min_perf_pct` ・ `max_perf_pct` も前後で照合 |
| 非対象 CPU の要求値 | 全 policy に共通する選択点の最低値 L に統一 | 各 policy の許可範囲内の表の最低値。表がなければ `scaling_min_freq` 。探索で選んだ L と異なり得る |
| [試行前後の読み戻し](settling_probe.c) | CPU2 は要求値そのもの、他は L と一致。全 policy の所属・governor・Boost も確認 | CPU2 は端点別の校正時の読み戻し値との一致を要求し、丸めを許容。探索中は PMU で追従を判定。他は各最低値と一致。所属・ドライバー・governor・Turbo も確認 |

両社とも Linux x86-64、CPU2 の `lm` ・ `constant_tsc` ・ `nonstop_tsc` ・ `rdtscp` 、固定して使える PMU サイクルイベント、論理 CPU ごとに独立した `userspace` 対応 policy が必要です。機種名の固定リストはありません。SMT は 1 コア最大 2 スレッドで、ドライバー・SMT・オンライン状態は変更しません。監督用には affinity 内で CPU2 とその相方を除く最小番号の CPU を選びます。非対象 CPU には監督用 CPU と CPU2 の SMT 相方も含みます。最低値を要求しても相方の負荷は残り得ます。

### 周波数の選び方

| 項目 | [AMD の ACPI 表](grid_sweep.py) | [Intel の探索](experiment_intel_transitions.py) |
|---|---|---|
| 候補の範囲 | 各 policy の表を許可範囲内かつ `base_frequency` （存在時）以下に絞り、共通部分を採用。800 MHz 以上 10 GHz 未満、1 MHz 単位 | CPU2 の `max(cpuinfo_min_freq, scaling_min_freq)` から `min(base_frequency または手動上限, scaling_max_freq)` 。100 MHz 超 10 GHz 未満、100 MHz の整数倍。表があれば表にも限定 |
| 除外・事前探索 | Boost 表の値と、表の最大値が直下の値より 1 MHz 高い場合の最大値を除外。事前の実負荷探索は行わない | 候補が 3 点以上、両端差が 400 MHz 以上必要。 `--discover` で [intel_scan.c](intel_scan.c) を実行 |
| 低・高（L・H） | 共通集合の最小・最大。差が 200 MHz 未満なら停止 | 低い順・高い順に別々に探索し、それぞれ最初に実効 MHz が合格した要求値 |
| 中間（M） | 両端から各 200 MHz 以上離れた候補のうち算術中点に最も近い値。同距離なら低い方。候補がなければ 2 点で続行 | 算術中点を 100 MHz 単位に四捨五入（50 MHz は上）。両端から各 200 MHz 以上必要。候補外・追従不合格なら停止し、2 点には縮小しない |
| 決定結果 | 事前確認と各方向の開始前に表・構成を再検査し、 `levels_khz` を記録 | 低・高・中の `scan.csv` と `levels.json` を保存。両実験で `--levels` に同じ探索先を指定できる |

Intel の探索では候補ごとに 40 ms 能動待機し、5 ms の PMU 測定を 3 回行います。 **3 回すべて** で要求との差が `min(75 MHz, 要求値の 5%)` 以内なら合格です。AMD も Intel も、選択後に各方向の 2 端点を改めて校正します。選択点は要求値であり、中間の動作周波数やハードウェアの遷移幅を示すものではありません。

### 校正・試行の品質判定

時間上限は **校正の 100 標本ブロック** 、 **遅延の 20 標本窓** 、 **30 ms 観測の 100 標本ブロック** で区別します。Intel の端点ごとの上限を T、両社の観測用の上限を B とし、式には ns 単位の値を使います。

| 項目 | AMD | Intel |
|---|---|---|
| [端点校正](amd_calibration.h) の取得時間 | 両端とも 0 µs 超、200 µs 以下 | 0 ns 超、T 以下。棄却前 100 ブロックの所要時間中央値を m とし、 `T = min(1000000, ceil(1.5 × m))` 。時刻が進まないブロックは 0 ns として中央値に含め、採用しない |
| 遅延の試行中（①②） | 20 標本窓は 200 µs 以内。校正後も PMU の FD 4 を保持し、試行中は読まない | 同じく 200 µs 以内。T は使わない。校正後に FD 4 を閉じる |
| 30 ms の追加照合（③④） | 再取得にも 200 µs を適用。有効ブロックの選別と中央値計算まで PMU の計測区間に含む | 端点別の T を再利用。取得と標本の外れ値処理後に PMU 区間を終え、時間による選別・中央値計算・診断出力を行う |
| 30 ms の要求前・要求後の上限 B | 200,000 ns 固定 | `max(T低, T高)` 。方向ごとの `block_limit_ns` に記録 |
| [予備測定で許す最長未観測時間](plot_results.py) | 250 µs | `ceil(B / 1000) + 50` µs |
| 予備測定の 28～30 ms に必要な有効ブロック数 | 10 個以上 | `max(1, floor(2000000 / B) − 1)` 個以上 |
| 30 ms の電圧指定 | `EPYC_VOLTAGE` 。未設定時は `auto` 、手順書は `required` | `--voltage` 。既定・手順書とも `auto` |

例えば B が両社とも 200 µs の場合、許される最長未観測時間はどちらも 250 µs ですが、終盤に必要な個数は AMD が 10、Intel が 9 です。比較時は実際の B、未観測時間、終盤の個数も確認してください。

### 実行管理・記録・復元

| 項目 | AMD | Intel |
|---|---|---|
| [ビルド](build_adapted_ftalat.sh) | 実行時にも再ビルド。 `latency_only` / `adapted_ftalat` | `--intel-transitions` で事前ビルド。 `FTALAT_INTEL_TRANSITIONS` を定義した `intel_scan` / `intel_latency` / `intel_trace30` 。保存先に 512 MiB 以上の空きを検査 |
| 方向ごとの開始前確認 | 表・トポロジー・affinity・MSR デバイスを再検査。遅延の本測定では毎方向、ほかは方向ループ前に `sudo -v` | 探索の各段階と各方向で `sudo -v` 後に環境を再照合。監督 CPU 番号、全 policy の最低値、測定プロセスの CPU・優先度・FD もログで照合 |
| 方法識別子（遅延 / 30 ms） | `latency_only_v2` / `amd_trace_v3` | `intel_latency_v1` / `intel_trace_v1` |
| 予備結果の照合 | `identity.txt` でカーネル、起動、構成、ヘルパー、配布版等を確認。条件、計画・各方向の結果、復元を再検査。30 ms は電圧入力も照合 | 探索の生カウンタから判定を再計算。環境・affinity・探索結果・バイナリ・ヘルパー・電圧入力・予備の主要ファイルのハッシュ等を `status.json` と照合し、各方向を再検査 |
| 追加の時間制限 | 遅延の予備と 30 ms は開始から 1,800 秒、遅延の本測定は方向数 × 2,160 秒を過ぎると次の方向を開始しない | 探索は各段階 660 秒。探索・測定の各プロセス上限に 30 秒を足した外側の監視を設定。TSC 校正は 10 秒上限 |
| 校正・進捗の記録 | `helper.log` の端点集計、 `comparison-status.txt` （作図前に完了を記録）。遅延の TSC 校正は `tsc.txt` のみ、30 ms は `tsc.csv` も保存 | 端点集計に加え `calibration-blocks.csv` に時間・上限・外れ値数・棄却理由を保存。両実験で `tsc.txt` と `tsc.csv` を保存。作図後に `status.json` の `complete` を更新 |
| 復元順と照合 | policy の復元後に全体・各 policy の Boost を復元。 `BOOST_RESTORATION errors=0` と前後の `cpufreq.txt` を確認 | `no_turbo` と、無効化に伴って低下した `min_perf_pct` を必要に応じて先に復元し、policy を復元。 `TURBO_RESTORATION errors=0` と `before.json` ・ `after.json` の一致を確認 |

## 4 実験に共通する測定手順

### 1. 準備と方向ごとの校正

1. [tsc_calibrate.c](tsc_calibrate.c) で CPU2 の TSC 増加率を `CLOCK_MONOTONIC_RAW` に対して実測します。約 200 ms × 5 回の中央値を使い、最大差が中央値の 1% を超えれば停止します。TSC 増加率とコア周波数は区別します。
2. [grid_sweep.py](grid_sweep.py) が全方向の順序を固定シード 9175 でシャッフルし、 `plan.txt` に記録します。各方向は 1 バッチです。 [監督ヘルパー](ftalat_cpufreq_helper.c) は CPU2 の物理コア外で動作し、元の governor・周波数上下限・元が `userspace` の場合の要求値と Boost / Turbo の設定を保存します。Boost / Turbo を無効化して全 policy を `userspace` に切り替え、初期値を要求します。上下限を直接広げません。
3. **CPU2 に固定した一般ユーザーの測定プロセスが開始値と目標値の両方を書き込みます。** 通常優先度（ `SCHED_OTHER` 、RT 0）で、委譲された [FD 3](patched/FreqSetter.c) から `scaling_setspeed` に書き込みます。時刻の起点は `fprintf` と `fflush` が完了した直後の `CLOCK_MONOTONIC_RAW` です。
4. 当該方向の低い端点、高い端点の順に要求し、各 200 ms 能動待機後に 5 ms の実効 MHz を確認します。FD 4 の固定 PMU サイクル差をスレッド CPU 時間差で割り、要求との差は `min(75 MHz, 要求値の 5%)` 以内、スレッド CPU 時間は経過時間の 90～100%、PMU は区間全体で稼働することが条件です。
5. [依存 ADD 1,024 個](patched/loop.h) の前後の ΔTSC を 1 標本とし、端点ごとに 100 標本 × 100 ブロックを取得します。ブロック内の中央値の 2 倍を超える標本を除き、90 標本以上残った平均を使います。時間条件も満たす有効ブロックが各 90 個以上必要です。
6. 各端点の有効平均の中央値 D と要求 MHz の積の比（低側 / 高側）が 0.95～1.05 に収まることを確認し、2 点を通る `D(f) = a + b/f` （b > 0）を求めます。端点の D と ±100 MHz におけるモデル値の中間を境界とし、両端の範囲が重ならず、各 100 ブロック中 80 個以上が有効かつ範囲内であることを求めます。100 MHz は判定の基準幅です。

各試行で行う全 policy の確認は、開始側の待機後と試行終了時です。確認に要する時間と要求前の標本取得時間が待機時間に加わります。目標要求後の計測区間には含めません。追加待機の疑似乱数は各方向で同じ初期値から生成します。

### 2A. 遷移遅延の 1 試行（①②）

[latency_only.c](latency_only.c) は開始側への復帰と目標側への到達を同じ方法で判定します。電圧は取得しません。

1. 開始値を要求し、復帰の確認・検証後に 5 ms ＋ 0～999 µs の疑似乱数時間だけ能動待機します。全 policy の状態を再確認し、新たな 5 窓のうち 4 窓以上が開始範囲に入れば目標値を要求します。
2. **起点** は目標値の書き込み完了です。外れ値を取り除かず、20 標本の算術平均を 1 標本ずつずらして調べます。同じ位置合わせで重ならない 5 窓が連続一致したら、 **到達時刻** を先頭窓の終了、 **確認時刻** を 5 窓目の終了とします。
3. 直後の新しい 5 窓をすべて調べ、4 窓以上が一致すれば検証に合格します。 **採否は検証終了時** に決め、採用時の遅延は先頭窓の終了から起点を引いた値です。検証失敗後に同じ試行内で探し直しません。
4. 標本間隔が 100 µs を超えると探索をリセットし、検証中なら失敗とします。検証の 5 窓全体は 1 ms 以内。復帰・目標それぞれの期限は全選択点の最大差 Δf（MHz）から `10 + ceil(Δf / 100)` ms を求め、40～80 ms に制限します。確認は期限未満、検証終了は期限以下が必要です。

予備は全方向で各 8/10 以上、本測定は各方向で 1 件以上の採用が必要です。1 方向の測定プロセス上限は予備 210 秒、本測定 2,100 秒です。採用率と棄却理由も併記して分布を比較します。

### 2B. 30 ms 周波数応答の 1 試行（③④）

[adapted_ftalat.c](adapted_ftalat.c) は試行前に両端点で再度各 200 ms 待ち、新たな 100 ブロックで `f = b / (D − a)` と PMU 実効 MHz を照合します。推定値と実効値の差、実効値と要求値の差がともに校正時の許容差内なら FD 4 を閉じます。

1. 開始値を要求し、40 ms ＋ 0～999 µs の疑似乱数時間だけ能動待機します。環境を確認し、要求前の 5 ブロックを記録します。遅延測定の復帰判定は行いません。
2. 目標値の書き込み完了を 0 とし、30 ms に達するまで 100 標本ずつ連続記録します。ブロックの実測時間は可変です。観測中に PMU とスレッド CPU 時計は読みません。時間上限 B 以内、外れ値 10 個以下、除去後の平均 D が a より大きいブロックから MHz を推定します。30 ms をまたぐブロックは生データに残し、集計から外します。
3. 予備では全試行で、要求前 5 ブロック中 4 個以上が開始値の ±5% 以内、有効時間率 90% 以上、終盤の有効ブロックの中央値が目標の ±5% 以内であることを求めます。上表の最長未観測時間と終盤の必要個数も検査します。本測定では試行別の `quality_ok` と理由を記録します。1 方向の測定プロセス上限は予備・本測定とも 120 秒です。
4. [電圧取得](voltage_trace.py) は CPU2 と相方以外の CPU から、確認済みの hwmon 入力を約 1 ms 間隔で並行して読みます（最大 125 秒、125,000 回）。 `auto` は識別できなければ欠測、 `required` または入力パス指定時は全試行で要求後の記録があり読取エラーがないことが必要です。センサーの更新周期と読み取り間隔は異なり得ます。電圧の比較では対象ソケット・電源レール・実際の読み取り間隔を確認してください。

### 3. 保存・復元と結果の比較

各方向の試行をメモリに保持してから CSV に保存します。正常終了・エラー・中断・タイムアウト時にヘルパーが復元を試みます。各 `helper.log` の `HELPER_RESTORATION errors=0 child_status=0` と上表の復元結果を確認してください。復元が未確認なら後続を止め、 `Recovery needed` があれば手順書の復旧節に従い、該当ヘルパーの終了と保存状態を確認してから表示された PID で `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行し、再照合します。

| 比較する量 | 最初に見るファイル |
|---|---|
| 実際の開始・目標 MHz、差、方向順、SMT、TSC 増加率 | `settings.txt` 、 `plan.txt` 、 `tsc.txt` 、各方向の `helper.log` |
| 遅延の採用数・棄却理由・中央値・分位点 | `difference-summary.csv` と方向別の `batch-0/latency.csv` 。 `candidate_us` ・ `confirmed_us` ・ `end_us` を区別し、採用分の `arrival_us` を集計。生 ΔTSC 列は保存しない |
| 遅延分布と試行順 | 方向別の `grid-histogram` （25 µs 幅）と `grid-latency` 。同一実行のヒストグラムは軸を統一 |
| 30 ms の校正・生データ・品質 | `trace-calibration.csv` 、 `probe.csv` 、 `trace-blocks.csv` 、 `trace-trials.csv` 、 `voltage-status.json` |
| 30 ms の推定周波数・実行時間 | `trace-frequency` が推定 MHz、 `trace-30ms` が ADD 列の平均実行時間。 `trace-100us.csv` はブロック中点で 100 µs ごとに集計し、欠測は補間しない |

図は PNG と SVG で保存します。再作図には `bash plot_results.sh --offline 結果ディレクトリ` を使います。両社の比較では同じ開始・目標 MHz と方向の組を優先し、異なる場合は両端の MHz と差を明記します。 `steps` は周波数差の 100 MHz 換算値です。観測した段数や、ハードウェア内部の切り替え時刻を直接示す値ではありません。

## 参考

以下は著者版との比較、機種別の診断、別の時間幅での観測です。各行の試行数、判定基準、影響範囲はその実験にだけ適用します。主要 4 実験の予備測定には使えません。

### 著者版の移植と固定対照（AMD・Intel）

R. Schöne et al., “Energy Efficiency Aspects of the AMD Zen 2 Architecture,” IEEE CLUSTER 2021 の V-B（ [IEEE Xplore](https://ieeexplore.ieee.org/document/9556102) ・ [arXiv](https://arxiv.org/abs/2108.00808) ）を出発点にしています。 [著者原本](upstream/) ・ [出典](UPSTREAM.txt) ・ [移植版](patched/) ・ [差分](CHANGES.patch) を収録しています。

- [run_ftalat.sh](run_ftalat.sh) の `--run` は既定で affinity 内の先頭 CPU、対象物理コア範囲、通常優先度、方向ごとに 100 試行、試行間 0～9,999 µs、校正前の追加待機なしです。表の最小→最大、明示した 1 方向、または `--all` で表の全順序対を測れます。 `--scope all` 、非対象値、Boost 無効化、FIFO は個別指定です。
- [移植版の判定](patched/main.c) は各端点 10,000 標本で校正し、目標の第 1～第 3 四分位に入る最初の **1 標本** を検出します。復帰は開始側の信頼区間の下端 × 0.95～上端 × 1.05 で検出し、目標と復帰を各 100 標本の信頼区間の重なりで検証します。書き込み前・後の両起点を記録します。 [採用基準と自動作図](OPERATIONS-ja.md#v-bの自動作図) に従い、 `latency` と `latency-trials` を参照します。
- [Xeon Gold 6326 の比較手順](OPERATIONS-ja.md#intelの校正前ウォームアップ比較) は CPU2、非対象 1.5 GHz、通常優先度です。2.8→1.5 GHz で校正前 0・5・20 ms を各 3 回 × 100 試行、 `--fixed-control` で 1.5 GHz 固定の時刻記録有無、 `--compare-median` で同一の上下試行に対する信頼区間と中央値の判定を比較します。

### AMD の機種別実験と診断

以下は EPYC 9175F の CPU2 を使う手順です。全 policy を変更する実験では原則として Boost を無効化し、非対象 CPU には既定で 1.5 GHz を要求します。 **この章の `experiment_background_low.sh --check` は設定変更と負荷を伴います。**

| 実験・入口 | 主要 4 実験と区別する条件 |
|---|---|
| [CPU2 の Boost 比較](compare_cpu2_boost_off.sh) | 全体の Boost は有効のまま policy2 の Boost だけを一時無効化。対象コア範囲で 2.8→1.5 GHz を 100 試行 |
| [定常確認と移植版](experiment_background_low.sh) | 非対象 1.5 または 2.8 GHz。 [定常負荷](global_boost_probe.py) は 2.8→1.5→2.8 GHz、各 1 秒待機後 300 ms × 10 窓、各 9 窓以上の合格と [MSR 照合](check_global_boost_msr.py) （各段階 15 区間以上、90% 以上合格）が必要。 `--measure` は上下各 100 試行、 `--diagnose` は下降 100 試行 |
| [レジスター監視](monitor_cpu2_control_state.sh) | 周波数要求なし。既定 30 秒、約 100 ms 間隔で HWCR・P-state・CPPC・APERF/MPERF を読む。読み出し自体が CPU2 を中断し得る |
| [v8 校正・復帰診断](experiment_settling.sh) | [settling_probe.c](settling_probe.c) で起動時校正と 200 ms 待機後の分割校正、各端点 30 ブロックの固定対照を比較。2.8→1.5→2.8 GHz を 10 試行し、復帰直後と 0.1・0.5・1・5・10 ms 後を検査 |
| [v9 適応版](EPYC9175F-ja.md) | `experiment_adapted.sh --compare` 。1.5↔2.8 GHz 各 100 試行。復帰後に 100 µs 間隔で 3 ブロック連続一致を求める方式と 5 ms 待つ方式を比較。復帰期限 100 ms、試行間 0～9,999 µs。通常優先度と明示指定の FIFO 99、信頼区間と中央値の比較も可能 |
| [検出後の 5 ms と TSC](EPYC9175F-POST-ja.md) | `--post-5ms` は v9 の 5 ms 待機方式、通常優先度で初回検出後の 100 標本ブロックを記録。別の [tsc_grid.c](tsc_grid.c) は周波数を要求せず RDTSC・RDTSCP 各 4,096 回で刻みを検査 |
| [20 ms の格子判定](EPYC9175F-GRID-ja.md) | `--grid-latency` 。1.5↔2.8 GHz 各 10 試行、開始側 30 ms 固定待機。100 標本の中央値が固定対照の中心 ± 実測刻み q に入るかを [grid_latency.py](grid_latency.py) で判定 |
| [40 ms の周波数差比較](EPYC9175F-SWEEP-ja.md) | `--grid-sweep-pilot` / `--grid-sweep` 。1.5・2.8・4.2 GHz の 6 方向、各 10 / 100 試行。40 ms ＋ 0～999 µs 待機。42 tick の刻みを検査し、外れ値除去後の平均とモデル範囲を使用。格子判定とともに実効 MHz も併用し、3 ブロック連続一致後に次の 5 個中 4 個以上を要求 |
| [非対象 CPU の要求値比較](experiment_background_dependency.sh) | [background_dependency.py](background_dependency.py) で A = 1.5、B = 2.8 GHz を ABBA または BAAB の順に設定。各回で定常確認と v9 の両方式・両方向を実行。非対象に追加負荷はかけない |
| [オンライン数の比較](experiment_offline_contrast.sh) | [offline_contrast.py](offline_contrast.py) ・ [offline_probe.c](offline_probe.c) で CPU0～15 と CPU0・2 のみを比較。2.8 GHz 固定で試行内の書き込みを省く対照と 1.5→2.8 GHz を各 100 試行。CPU hotplug を伴う |
| [APERF/MPERF 応答](experiment_frequency_response.sh) | [frequency_response.c](frequency_response.c) で RDPRU を使い 4.2 GHz 基準で換算。1.5・2.8 GHz の同値再要求と上下の 4 条件。既定は各 20 試行、100 ms 待機、要求前 5 ms・後 50 ms、100 µs 窓、固定対照の ±2% に 1 ms 継続。 [設定](frequency_response.py) により 25～1,000 µs 窓、1～50 試行、要求後 10～200 ms、非対象周波数・C2 利用・オンライン数を比較 |

[旧 20 ms 共通手順](EPYC-20MS-ja.md) は 30 ms に移行済みで、保存済みの時系列は再作図できます。上表の `--grid-latency` は独立した実験です。 [旧 v5 入口](experiment_global_boost_off.sh) は廃止済みです。アイドル状態や CPU hotplug を変更する対照には、全体への影響と復元を含めて [個別の運用手順](OPERATIONS-ja.md) を確認してください。

### Intel の機種別実験と診断

以下の入口は主要実験の `--discover` を使わず、Turbo を一時無効化する指定も行いません。静的診断以外は `intel_cpufreq` を使い、既定では CPU2 で観測し、別の物理コアから要求を送ります。

| 実験・入口 | 対象と測定条件 |
|---|---|
| [固定要求診断](experiment_intel_static.py) | Xeon E-2136、CPU0・2 が使用可能、 `intel_cpufreq` または `acpi-cpufreq` 。非対象 800 MHz。CPU2 は **FIFO 99** で 3.3→0.8→1.0→1.2→1.5→3.3 GHz。 [各段階](intel_static_probe.c) で 2 秒待機後、500 ms × 20 窓のサイクル数・スレッド時間・ΔTSC（各窓 1,000 標本）と CPU0 からの turbostat（1 秒 × 6 回）を照合 |
| [2 ms の PMU・ΔTSC 同時観測](INTEL-RESPONSE-ja.md) | [experiment_intel_response.py](experiment_intel_response.py) と [intel_response.c](intel_response.c) 。Xeon E-2136・Gold 6326 は 1.5↔2.8 GHz、Core i5-6200U は 1.5↔2.3 GHz。全非対象 800 MHz、各方向 10 / 100 試行。20 ms ＋ 試行番号に応じた 0～999 µs 待機、要求予定の約 200 µs 前から観測。窓 5 または 10 µs。両端と 2.0・2.1 GHz（任意で 2.05 GHz）を各 3 回固定対照に使用 |
| [2 ms の連続 ΔTSC](INTEL-TSC-ja.md) | 同じ入口の `--tsc` と [intel_tsc.c](intel_tsc.c) 。上と同じ 3 機種・両端・非対象値・試行数。10 µs 窓の PMU 予備測定で 2.0・2.1 GHz の分離を確認後、100 MHz 刻みの各点を 3 回校正。試行中は PMU を使わず依存 ADD 1,024 個ごとの ΔTSC を連続記録 |
| [周期要求への追従](INTEL-PERIODIC-ja.md) | [experiment_intel_periodic.py](experiment_intel_periodic.py) と [intel_periodic.c](intel_periodic.c) 。Xeon E-2136・Gold 6326。20 ms 準備後 100 ms 観測。1.5・2.8 GHz 固定、同値反復、交互要求、2.2 GHz 固定対照。要求周期は既定 200 µs、10～2,000 µs かつ PMU 窓の 2 倍以上。 `--observer pmu` は 5 / 10 µs 窓、 `loop` は [固定対照で換算](analyze_intel_periodic_loop.py) 。既定は対象 policy のみ、指定時は SMT 相方または全非対象にも要求。RT 優先度は既定 0、指定時 1～99 |

2 ms 実験の合格基準も異なります。両方式とも直前 150 µs の中央値が開始値の ±5% 以内で、各方向の 80% 以上の試行が品質条件を満たす必要があります。

- [PMU 併用](analyze_intel_response.py) は直前の有効窓 5 個以上、要求後の有効時間率 90% 以上が必要です。固定対照は全試行の品質合格に加えて、有効な周波数測定値の 95% 以上が要求値の ±5% 以内であることを求めます。
- [連続 ΔTSC](analyze_intel_tsc.py) は直前 50 標本以上、要求後 500 標本以上、最長の空白または標本時間 10 µs 以下が必要です。校正では 100 MHz 間隔の分離と、各点およびその点を除いて推定した周波数の誤差が 25 MHz 以内かを検査します。

### その他のグラフ作成プログラム

[plot_transition_figures.py](plot_transition_figures.py) は、実験時に自動では作成されない機種間の比較図などを、保存済みの結果から作成します。周波数の要求や測定は行いません。

```bash
uv run --no-project --with 'numpy>=1.24,<3' --with 'matplotlib>=3.7,<4' \
    python -I -B plot_transition_figures.py 結果の親ディレクトリ 出力先
```

入力は EPYC 7373X・9124・9175F と Xeon E-2136・Gold 6326 の遷移遅延（各方向 10,000 試行）、EPYC 9175F と Xeon Gold 6326 の 30 ms 周波数応答（各方向 10 試行）です。使用する結果のディレクトリ名は、プログラム冒頭の `LATENCY_RUNS` 、 `TRACE_9175F` 、 `TRACE_6326` で指定します。出力先の `image/` に次の図を PNG と PDF で、 `data/` に図と表の数値を CSV で保存します。日本語フォント（Yu Gothic、Meiryo、Noto Sans CJK JP、IPAexGothic のいずれか）が必要です。

| 図 | 内容 |
|---|---|
| `fig_trial_flow` | 遷移遅延の 1 試行の流れ（模式図） |
| `fig_overview` | 機種ごとの遅延の中央値と P5～P95 |
| `fig_amd_hist` | EPYC 7373X・9124 の遅延のヒストグラム |
| `fig_phase` | 追加待機時間と遅延の関係 |
| `fig_9175f_latency` | EPYC 9175F の要求周波数差と遅延（直線は 3 方向の中央値への最小二乗法）、段数の影響を除いた遅延のヒストグラム |
| `fig_9175f_trace` | EPYC 9175F の要求後 30 ms の推定周波数 |
| `fig_9175f_steps` | EPYC 9175F の段の間隔と、最終段の前後の推定周波数 |
| `fig_e2136_hist` | Xeon E-2136 の遅延のヒストグラム |
| `fig_gold6326_hist` | Xeon Gold 6326 の遅延のヒストグラム |
| `fig_gold6326_trace` | Xeon Gold 6326 の要求直後の推定周波数 |

### 共通資料

[準備と復元](OPERATIONS-ja.md) · [測定方法と出力](METHODS-ja.md) · [トラブル時の確認](TROUBLESHOOTING-ja.md) · [変更履歴・実機結果](CHANGELOG-ja.md) · [既存の検証記録](VALIDATION.txt) · [GPL-3.0-or-later](LICENSE)

開発用の自己テストは `bash run_ftalat.sh --self-test` です。初回は Python 3 と uv で Matplotlib・NumPy を準備し、 `bash plot_results.sh --check` で作図環境を確認できます。
