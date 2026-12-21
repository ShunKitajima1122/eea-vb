# Intel CPU の周波数要求遅延測定と 30 ms 周波数測定

`experiment_intel_transitions.py` で、CPU2 が実際に追従できた低・中・高の 3 点を探索する。2 つの実験は同じ探索結果を使える。どちらも低↔中、低↔高、中↔高の 6 方向を測る。片方だけを実行する場合は、共通手順の後で該当する実験に進む。

| 実験 | 予備 / 本測定（各方向） | 測る量 |
|---|---|---|
| 周波数要求遅延 | 10 / 10,000 試行 | 要求書き込み完了から、到達が確認された先頭窓の終了までの時間 |
| 30 ms 周波数測定 | 2 / 10 試行 | 要求書き込み完了から 30 ms 間の ΔTSC による推定周波数、実行時間、対応機ではセンサー電圧 |

## 1. 対象と変更範囲の確認

対象は Linux x86-64 の Intel CPU で、 `scaling_driver` が **intel_cpufreq** の場合に限る。これは [Linux の Intel P-state ドライバーの passive モード](https://docs.kernel.org/admin-guide/pm/intel_pstate.html#passive-mode) である。 `intel_pstate` や `acpi-cpufreq` と表示された場合は停止する。ドライバー、SMT、CPU のオンライン状態は変更しない。

- 許可されたホストで、CPU2 とその SMT 相方の使用状況を確認する。CPU2 は単独の CPUFreq policy を持ち、 `userspace` が利用できること。CPU2 と、同じ物理コアに属さない制御用 CPU が affinity で許可されていること。通常優先度で実行する。
- **全ソケットの全オンライン policy と Turbo の変更が許可された専用時間帯に限り実施する。** 探索・予備測定・本測定のすべてで全 policy を `userspace` に切り替え、Turbo を一時的に無効化する。制御 CPU と CPU2 の SMT 相方を含む全非対象 CPU に、各 policy の許可範囲内の最低値を要求する。他の処理も遅くなり得る。相方で動く処理の影響は残る。
- 各オンライン CPU に独立した `intel_cpufreq` の policy と `userspace` が必要。 `intel_pstate/no_turbo` の状態を確認できない場合、または無効化できない場合は停止する。測定を伴う操作では `--allow-all-policies` が必須で、以下の共通コマンドで指定済み。省略しても CPU2 単独で実行することはできない。読み取り専用の `--check` はこの指定がなくても使える。
- GCC、Bash、Python 3、Git、GNU coreutils、uv、利用可能な PMU サイクルカウンタが必要。初回の描画環境構築にはネットワークが必要。保存先に 512 MiB 以上の空きを確保する。開始後は他の CPUFreq 操作を避ける。

[取得・更新手順](GIT-SERVER-ja.md) に従い、最新の `main` のリポジトリ直下で、同じ Bash を使う。実行入口全体に `sudo` を付けない。まず読み取り専用で型番、ドライバー、CPU 範囲、SMT、制御 CPU、候補範囲を確認する。ここではまだ周波数を要求しない。

**事前に決める探索上限** は両実験で共通。CPU2 の `base_frequency` が読めれば自動で採用する。取得できない場合は、次の `fallback_max_khz=''` を対象 CPU に合わせて書き換える。例えば 2.8 GHz を上限にするなら `fallback_max_khz=2800000` とする。値は kHz の整数で、100000 超、10000000 未満。手動値を入力しても `base_frequency` が優先される。両方とも使えない場合は設定変更前に停止する。

```bash
export LC_ALL=C
fallback_max_khz=''
runner=(python3 -I -B experiment_intel_transitions.py --allow-all-policies)
if [[ -n $fallback_max_khz ]]; then
  runner+=(--fallback-max-khz "$fallback_max_khz")
fi
"${runner[@]}" --check
```

`upper_source` は `base_frequency` または `manual` 、 `upper_khz` はその値、 `effective_upper_khz` は現在の policy 上限も適用した探索上限を表す。 `candidates_khz` で実際に試せる候補の範囲を確認する。 `step_khz=100000` は両実験に共通の探索間隔を表す。上限が未指定で停止した場合は、手動値を入力して上のブロック全体を再実行する。探索後に採用された上限の値や取得元が変わった場合は、新しい保存先で探索からやり直す。

各手順で `Step PASSED` を確認してから進む。 `FAILED` の場合は `Next action` と末尾の復旧手順を確認する。

## 2. ビルドと保存先の作成

共通ヘルパーの設置・更新が許可されていることを確認する。既設版とビルドが同一なら表示のみ。異なる場合は既設版を退避して更新し、未設置なら新規に設置する。次のブロックは CPUFreq を変更しない。

```bash
OUT=$(
  exec 3>&1 >&2
  source ./amd_step.sh || { echo 'Step FAILED. Next action: use the repository root.'; exit 1; }
  amd_runbook_step 1
  test "$(git branch --show-current)" = main
  changes=$(git status --porcelain)
  test -z "$changes"
  git log -1 --format=%h
  "${runner[@]}" --check
  amd_next='Check uv and the network, then retry preparation.'
  bash plot_results.sh --check
  amd_next='Check GCC, shared helper permissions and pending recovery before retrying.'
  bash build_adapted_ftalat.sh --intel-transitions
  bash run_ftalat.sh --transition-tools --install-helper
  amd_next='Check output permissions and available disk space.'
  cpu_tag=$(python3 -I -B cpu_identity.py intel-transition 2 --slug)
  results_dir="${RESULTS_DIR:-$(dirname "$PWD")/results}"
  mkdir -p -- "$results_dir"
  d=$(mktemp -d "$results_dir/$cpu_tag-transitions.XXXXXXXX")
  git rev-parse HEAD > "$d/git-commit.txt"
  printf 'Output directory: %s\n' "$d"
  printf '%s\n' "$d" >&3
)
```

### 作図環境の確認で止まる場合

`Step PASSED` の後に `Plot check OK` が出ず、 `uv` が `autofs_wait` で待機している場合、親ディレクトリの `pyproject.toml` の探索が自動マウント待ちを引き起こしている可能性がある。 `Ctrl+C` で中断し、プロンプトが戻ったら次の設定で `uv` の作業場所だけを `/` に変更する。

```bash
export UV_WORKING_DIR=/ UV_NO_CONFIG=1
bash plot_results.sh --check && bash plot_results.sh --offline --check
```

両方で `Plot check OK` が出たら、同じ端末で手順 2 を最初からやり直し、実験終了まで設定を維持する。

## 3. 共通の 3 点を実測する

ここから CPU2 に負荷をかけ、全オンライン policy と Turbo を一時制御する。旧版の探索結果や予備測定は流用できない。出力の子ディレクトリはプログラムが作成する。既存のディレクトリは上書きしない。

```bash
"${runner[@]}" --discover "${OUT:?}/levels"
```

`Measured levels (kHz)` は低・中・高の順。 `range midpoint (kHz)` は丸める前の算術中点を示す。例えば最小が 800 MHz、最大が 3,300 MHz なら、中点の 2,050 MHz を四捨五入して 2,100 MHz を試す。中央の実測結果は `levels/middle/scan.csv` に保存する。次の読み取り専用コマンドで探索データと現環境の整合性を再確認できる。

```bash
"${runner[@]}" --check --levels "${OUT:?}/levels"
```

## 4. 周波数要求遅延測定

予備測定では各方向で 10 試行中 8 試行以上の採用が必要。遅延測定では電圧センサーを探索しない。

```bash
"${runner[@]}" --mode latency --levels "${OUT:?}/levels" --pilot "$OUT/latency-pilot"
```

成功後に本測定を行う。各方向 10,000 試行で、棄却分は補充しない。各方向に少なくとも 1 件の採用が必要。成功時も採用率と棄却理由を確認する。

```bash
"${runner[@]}" --mode latency --levels "${OUT:?}/levels" --run "$OUT/latency-pilot" "$OUT/latency-main"
```

## 5. 30 ms 周波数測定

電圧の取得可否を読み取り専用で確認する。 `auto` は一意に識別できる読み取り可能な CPU 電源レールがあれば使用し、特定できなければ警告を出して周波数測定を続ける。電圧を必須とする場合は `voltage=required` 、または配線と単位を確認済みの hwmon の `in*_input` の絶対パスを指定する。

```bash
voltage=auto
trace=("${runner[@]}" --mode 30ms --voltage "$voltage" --levels "${OUT:?}/levels")
"${trace[@]}" --check
```

全 6 方向、各 2 試行のすべてが下記の品質条件を満たすことを確認する。

```bash
"${trace[@]}" --pilot "$OUT/30ms-pilot"
```

成功後に各方向 10 試行の本測定を行う。予備測定と同じ電圧設定を使う。

```bash
"${trace[@]}" --run "$OUT/30ms-pilot" "$OUT/30ms-main"
```

## 6. 実験プログラムが行う操作

### 全 CPU の設定と確認

1. 探索の各段階と予備・本測定の各方向で、ヘルパーが元の `no_turbo` 、存在する場合の `min_perf_pct` 、全オンライン policy の governor、上下限、元が `userspace` の場合の要求値を保存する。
2. `no_turbo=1` を確認してから全 policy を `userspace` にし、各 policy に最低値を要求する。最低値は `scaling_min_freq` 、周波数表がある場合は現在の許可範囲に含まれる表の最小値。CPU2 だけがこの後に探索・校正・試行の要求を上書きする。既に Turbo が無効ならそのまま維持する。周波数の上下限には直接書き込まないが、 [Turbo 無効化に伴いカーネルが上下限を一時的に制限する場合がある](https://docs.kernel.org/admin-guide/pm/intel_pstate.html#interpretation-of-policy-attributes) 。
3. 探索・校正時に加えて、両実験とも開始側の待機後と各試行の終了時に、CPU2 への固定、オンライン CPU 一覧、 `no_turbo=1` 、全オンライン policy の所属 CPU、ドライバー、governor と `scaling_setspeed` を確認する。非対象 CPU は各最低値との一致が必要。CPU2 は [ドライバーが反映した値が読み戻される](https://codebrowser.dev/linux/linux/drivers/cpufreq/cpufreq_userspace.c.html#50) ため、各要求値の校正時に確認した読み戻し値との一致を求める。探索中は実効 MHz の追従判定で候補を選ぶ。条件が変化した場合は測定を停止して復元に進む。
4. 確認処理は AMD 版と同じく、目標の書き込み完了から到達判定・検証終了まで、または 30 ms の観測中には行わない。全 policy の確認にかかる時間は、開始側の待機終了から目標要求までの間隔に含まれる。

### 要求値の探索

[CPUFreq の userspace governor](https://docs.kernel.org/admin-guide/pm/cpufreq.html#userspace) で要求した値と実際の動作周波数には差が生じ得る。そこで、周波数の読み戻しだけで合否を決めず、CPU2 が実行したサイクル数から確認する。

```text
CPU2 の base_frequency が取得できるか
  ├── はい → 基準値 = base_frequency
  └── いいえ → 基準値 = 手動指定の kHz（未指定なら停止）
             ↓
下限 = max(cpuinfo_min_freq, scaling_min_freq)
上限 = min(基準値, scaling_max_freq)
             ↓
範囲内の 100 MHz の整数倍に限定（周波数表があれば表との共通部分）
  ├── 低い順に要求 → 最初に合格した L
  └── 高い順に要求 → 最初に合格した H
             ↓
       (L + H) / 2 を 100 MHz 単位に四捨五入 → M
       M を要求して合格を確認（不合格なら停止）
             ↓
       L ↔ M     L ↔ H     M ↔ H
```

1. `base_frequency` が存在しない、読み取りに失敗する、または正の整数でない場合に限り `--fallback-max-khz` を使う。 下限を 100 MHz 単位で切り上げ、上限を同じ単位で切り下げて、その間を両端も含めて 100 MHz 刻みで探索する。 `scaling_available_frequencies` があれば表にも載っている候補だけを使う。実装上の範囲は 100 MHz 超、10 GHz 未満。
2. 各候補を `scaling_setspeed` に書き、40 ms 能動待機する。続く 5 ms の能動実行を 3 回測る。各窓で `実効 MHz = 1000 × サイクル数の差 / スレッド CPU 時間の差（ns）` を計算し、 **3 回とも要求値との差が 75 MHz と要求値の 5% の小さい方以下** なら合格。PMU の稼働が不完全、またはスレッド CPU 時間が経過時間の 90～100% から外れた場合は探索を中止する。
3. 合格した最小・最大の要求値の算術中点を 100 MHz 単位に四捨五入する。端数がちょうど 50 MHz なら高い方を選ぶ。到達範囲を分離するため、中央と両端の差はそれぞれ 200 MHz 以上必要。間隔が足りない場合、中央が候補に含まれない場合、または中央が上記の実効周波数の判定に通らない場合は、別の候補に置き換えず停止する。
4. `levels/low` 、 `levels/high` 、 `levels/middle` の各 `scan.csv` に候補順・生カウンタ・時間・実効 MHz・許容差・合否を保存する。 `levels/levels.json` に `search_limit` （上限の取得元・指定値・適用値）、採用した 3 点の kHz、設定、照合用ハッシュを記録する。これは探索時の負荷と候補集合で確認した要求値であり、全中間値の追従や別の負荷での動作を保証しない。

### 各方向の校正

予備・本測定の開始時に CPU2 の TSC 増加率を実測する。方向順はシード 9175 でシャッフルし、 `plan.txt` に保存する。各方向で、その 2 点の低い方から高い方へ順に校正する。

| 順序 | 操作と検査 |
|---|---|
| 1 | 各端点を要求して 200 ms 能動待機し、5 ms の実効 MHz が探索と同じ許容差内か確認する。 |
| 2 | 依存 ADD 1,024 個の前後の ΔTSC を 1 標本とする。100 標本で 1 ブロックとし、各端点で 100 ブロックを取得する。下記の時間判定を満たし、ブロック内の ΔTSC の中央値の 2 倍を超える標本を除いて 90 標本以上残れば、その算術平均を採用する。 |
| 3 | 各端点で 100 ブロック中 90 個以上が有効なら、有効平均の中央値を $D_L$ 、 $D_H$ とする。要求 MHz を $f_L$ 、 $f_H$ とし、 $0.95 \le (D_L f_L)/(D_H f_H) \le 1.05$ を確認する。 |
| 4 | 2 点を通る $D(f)=a+b/f$ を求める。 $b=(D_L-D_H)/(1/f_L-1/f_H)>0$ 、 $a=D_L-b/f_L$ 。端点ごとに $D(f)$ と $D(f+100)$ の中間から $D(f)$ と $D(f-100)$ の中間までを到達範囲とする。両端の範囲が重ならず、各 100 ブロック中 80 個以上が有効かつ範囲内であることを要求する。 |

**校正ブロックの時間判定** は両実験で共通。100 標本の取得開始から終了までの経過時間を `CLOCK_MONOTONIC_RAW` で測る。これには ΔTSC の外側の命令も含む。端点ごとに、棄却前の 100 ブロックの所要時間の中央値を T とする。時刻が進まなかったブロックは 0 ns として記録し、無効にする。

- 端点別の上限は `min(1000000, ceil(1.5 × T))` ns。所要時間が正でこの上限以下なら時間判定に合格する。追加の標本取得は行わない。
- 例えば低い側の T が 250 µs、高い側が 80 µs なら、校正の上限はそれぞれ 375 µs と 120 µs。遅延測定の 20 標本窓には従来どおり 200 µs を使う。

### 遅延を決める時刻

開始側を要求し、目標側と同じ方法で復帰を確認する。復帰検証終了後、5 ms と疑似乱数 0～999 µs を足した時間だけ能動待機する。新しい 20 標本ずつの 5 窓中 4 窓以上が開始範囲内なら目標値を書き込む。計測中の判定には PMU を使わない。

```text
書き込み完了       同じ位置合わせで 5 窓連続一致       新しい 5 窓で検証
   t0 ── … ── [○][○][○][○][○] ── [○][×][○][○][○]
               ↑           ↑                    ↑
               t1          確定                  採用（4/5）
         遅延 = t1 − t0
```

20 標本の算術平均を 1 標本ずつずらして調べる。20 標本離れた窓同士の一致をつなぎ、重ならない 5 窓が初めて連続一致したときの **先頭窓の終了** を到達時刻とする。直後の検証に失敗した試行は棄却する。窓は 200 µs 以内、標本間隔が 100 µs を超えると探索をリセットし、検証中は失敗とする。検証の 5 窓全体は 1 ms 以内。各要求の期限は全 3 点の最大差を MHz で表した Δf から `10 + ceil(Δf / 100)` ms を求め、40～80 ms に制限する。確定は期限未満、検証終了は期限以下とする。

### 30 ms の観測と品質判定

1. 各方向の校正後、両端で再びそれぞれ 200 ms 待ち、端点ごとの校正で決めた上限をそのまま使い、新たな 100 ブロックから推定した $f=b/(D-a)$ とその間の PMU 実効 MHz を照合する。実効値と要求値の差、推定値と実効値の差がともに探索時の許容差内なら PMU を閉じる。
2. 開始側を要求し、40 ms と 0～999 µs の能動待機後に 5 ブロック取得する。目標の書き込み完了を 0 とし、30 ms に達するまで ΔTSC とブロックの開始・終了時刻を記録する。観測中はサイクルカウンタとスレッド CPU 時計を読まない。30 ms をまたぐブロックは生データに残し、集計から外す。
3. 観測には両端の校正上限の大きい方を B（ns）として使う。上の例では 375 µs。開始前も含め、所要時間が B 以下、外れ値が 10 標本以下、周波数推定式の分母が正のブロックを有効とする。予備測定では、開始前 5 ブロック中 4 個以上が開始値の ±5% 以内、有効時間率 90% 以上、最長の未観測区間が `ceil(B / 1000) + 50` µs 以下であることを確認する。28～30 ms に収まる有効ブロックが `max(1, floor(2000000 / B) - 1)` 個以上あり（長さが B に近いブロックでも 2 ms に必ず収まる個数）、その推定 MHz の中央値が目標の ±5% 以内であることも必要。本測定では試行ごとの品質を記録する。
4. 電圧取得時は別の物理コアから約 1 ms 間隔で読み、読み取り時刻を要求完了に揃える。センサーの更新間隔は読み取り間隔とは異なり得る。CPU2 単独の電圧とは限らない。

## 7. 結果と復元

- ヘルパーは一般ユーザーの CPU2 測定プロセスに要求用 FD 3 と校正用 FD 4 を渡す。 `sudo` は認証とヘルパー起動に使い、試行中は呼ばない。探索は各段階 660 秒、遅延は各方向で予備 210 秒・本測定 2,100 秒、30 ms は各方向 120 秒が測定プロセスの上限。外側の監視にはさらに 30 秒の余裕がある。
- 正常終了、異常終了、割り込み、タイムアウト時にヘルパーが復元を試みる。先に `no_turbo` を元に戻し、無効化で下がった `min_perf_pct` があれば復元してから、各 policy の上下限を照合し、元の governor と必要な要求値を復元する。各 `helper.log` の `TURBO_DURING no_turbo=1` 、 `TURBO_RESTORATION errors=0` と元の `no_turbo` 値、 `HELPER_RESTORATION errors=0 child_status=0` および `before.json` ・ `after.json` の一致を検査する。異常時は後続を停止する。 `Recovery needed` があれば当該ヘルパーの終了と保存状態を確認し、表示された PID で `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。該当する `before.json` を指定して `"${runner[@]}" --check --compare-before /path/to/before.json` で照合し、元の設定との相違や復元漏れがあれば管理者に連絡する。
- 予備・本測定の `status.json` の `complete` は復元検査と作図まで成功すると `true` になる。本測定前に同じモードの予備結果、入力ファイル、バイナリ、ヘルパー、起動環境、policy、SMT、affinity、探索結果を再照合する。変更があれば新しい保存先で探索からやり直す。

| 保存場所 | 主な内容 |
|---|---|
| 各方向の `calibration-blocks.csv` と `helper.log` （遅延では `batch-0` 内） | 端点別の校正記録と集計。 `fit` は初回校正、 `check` は 30 ms 実験の再照合 |
| 遅延の各方向の `batch-0/latency.csv` | `accepted` 、 `reason` 、採用時の `arrival_us` 、判定候補・確定・検証終了の各時刻 |
| 遅延の `difference-summary.csv` と各方向の図 | 採用数、分布、周波数差との関係。 `grid-histogram` の階級幅は 25 µs |
| 30 ms の各方向 | `trace-calibration.csv` 、 `probe.csv` 、 `trace-frequency` の図、 `voltage-status.json` 、取得時の `voltage-raw.csv` |

### 校正で停止したときの確認

`invalid latency controls` が出たら本測定に進まず、まず設定の復元を確認する。次に端末または `helper.log` の `CALIBRATION_BLOCKS` で、該当する周波数と段階の最小値・中央値・95 パーセンタイル（昇順の 95 番目）・最大値・適用上限を ns 単位で確認する。 `usable` が 90 未満なら、次の順で数えた棄却理由を確認する。

| 理由 | 確認する項目 |
|---|---|
| `clock` | 時計が進まなかった回数。時刻の取得環境を確認する。 |
| `timeout` | 取得時間が上限を超えた回数。中央値、1 ms の絶対上限、対象 CPU と SMT 相方の負荷を確認する。 |
| `outliers` | 時間判定に通ったが外れ値が 11 標本以上あった回数。割り込みや他の負荷を確認する。 |

`calibration-blocks.csv` は 100 ブロックの取得が終わるごとに、採否判定で停止する前に書き出す。各行に所要時間、上限、除外標本数、棄却理由または `ok` を記録する。PMU の検査などでブロック取得前に停止した場合は、その端点の行はない。

30 ms の各方向の `settings.txt` に観測用の `block_limit_ns` を保存する。再解析では校正記録から再計算した上限と照合し、相違があれば停止する。実測上限の導入前に記録した結果の再作図には当時の周波数依存の上限を使う。

再作図のみの場合は `bash plot_results.sh --offline "$OUT/latency-main"` または `bash plot_results.sh --offline "$OUT/30ms-main"` を使う。再作図によって不合格の予備測定を合格扱いにはできない。
