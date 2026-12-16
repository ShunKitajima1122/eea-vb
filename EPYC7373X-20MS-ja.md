# EPYC 7373Xで周波数要求直後から20 msの実効周波数を記録する

CPU2で高域→低域（forward）、低域→高域（reverse）の順に測る。最初に見る図は方向別の **`trace-frequency.png`**。横軸は目標周波数の書き込み完了からの時間、縦軸はブロック中の実効周波数（MHz）。[9175Fの20 ms実験](EPYC9175F-20MS-ja.md)と同じ依存ADD列を使い、要求前5ブロックと要求後20 msを記録する。目標への初回到達を待つ処理はない。

**変更はCPU2の単独policyだけ。** CPU2の負荷とガバナー変更が許可されたホスト・時間帯で実行する。全体のBoost、他CPUのガバナー・周波数、上下限、SMT、オンライン状態、IRQ、カーネル設定は維持する。Boostや他CPUの負荷が異なると、9175F版とは背景条件が異なる。実効値が要求値を超えることもある。

## 1. 使用版と読み取り専用の事前確認

[取得手順](GIT-SERVER-ja.md)で `ShunKitajima1122/eea-vb` のmainを取得する。使用する方式は `epyc7373x_trace_v1`。以降は同じ一般ユーザーのBashで各節を順に実行し、失敗したら次に進まない。スクリプト全体にはsudoを付けない。

```bash
cd ~/eea/v-b/eea-vb
runner=(bash experiment_adapted.sh --epyc7373x)
(
  set -eu
  test -z "$(git status --porcelain)"
  git pull --ff-only origin main
  git log -1 --oneline
  hostname
  taskset -pc $$
  cat /sys/devices/system/cpu/cpufreq/policy2/{scaling_driver,scaling_available_frequencies,related_cpus}
  "${runner[@]}" --trace-20ms-check
)
```

CPU2のベンダー・機種名・family 25・model 1、1ソケット16コア、オンラインCPU 0～15、CPU2のSMT相方なし、CPU2と他の制御用CPUが使えること、単独policy2、`acpi-cpufreq`、userspace対応、上下限、ソースのチェックサムを検査する。`endpoints_khz` はCPU2のACPI表で1,000～3,050 MHzの整数MHzに該当する最低・最高の2点。低域は2,000 MHz以下、高域は2,800 MHz以上が必要。例えば `3051000 3050000 2400000 1500000` なら **1.50 ↔ 3.05 GHz**。表や上下限が合わなければ停止する。

## 2. ビルドと自己テスト

CPU設定の変更はない。初回はuvがNumPyとMatplotlibを取得する。既設ヘルパーと一致しない場合は[一致確認の手順](EPYC9175F-ja.md#3-ヘルパーの一致確認)を参照する。

```bash
mkdir -p "$HOME/eea/v-b/results"
OUT=$(mktemp -d "$HOME/eea/v-b/results/epyc7373x-20ms.XXXXXXXX")
printf 'OUT=%s\n' "$OUT"
(
  set -eu
  test -d "$OUT"
  git rev-parse HEAD > "$OUT/git-commit.txt"
  bash plot_results.sh --check
  bash plot_results.sh --offline --check
  bash run_ftalat.sh --self-test
  bash build_adapted_ftalat.sh
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
)
```

## 3. 予備測定（各方向2試行）

出力先の `pilot` と `response` はプログラムが新規作成する。先に作成しない。

```bash
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  "${runner[@]}" --trace-20ms-pilot "$OUT/pilot"
  grep -qx 'state=complete' "$OUT/pilot/comparison-status.txt"
  diff -u "$OUT/pilot/"{before,after}/cpufreq.txt
  for d in "$OUT"/pilot/trace-20ms-pilot/{forward,reverse}; do
    grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$d/helper.log"
    diff -u "$OUT/pilot/before/cpufreq.txt" "$d/after/cpufreq.txt"
    cat "$d/trace-trials.csv"
    echo "$d/trace-frequency.png"
  done
)
```

差分がなく、要求前・終盤に十分な有効ブロックがあり、実効MHzの変化を観測できるか確認する。大きな欠測、復元不明、説明できない開始値や終盤値があれば本測定を保留する。

## 4. 本測定（各方向10試行）

```bash
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  grep -qx 'state=complete' "$OUT/pilot/comparison-status.txt"
  D="$OUT/response"
  "${runner[@]}" --trace-20ms "$D"
  grep -qx 'state=complete' "$D/comparison-status.txt"
  diff -u "$D/"{before,after}/cpufreq.txt
  for d in "$D"/trace-20ms/{forward,reverse}; do
    grep -E '^(CONTROLLER|MEASUREMENT|TRACE_COMPLETE|HELPER_RESTORATION)' "$d/helper.log"
    diff -u "$D/before/cpufreq.txt" "$d/after/cpufreq.txt"
    cat "$d/trace-trials.csv"
    test -s "$d/trace-frequency.png"
    echo "$d/trace-frequency.svg"
  done
)
```

## 5. 取得順序と時刻の定義

1. 実行環境を再検査し、設定を `before/cpufreq.txt` に保存する。CPU2で約200 msずつ5回TSC増加率を測る。中央値が3,050 tick/µsの±2%以内、最大と最小の差が中央値の1%以内であることを確認する。実測値は実行時間の換算に使う。
2. 各方向の直前にCPU2の構成と要求値を再確認する。権限分離ヘルパーがCPU2以外の使用可能なCPUで監督し、policy2のガバナー・上下限と元がuserspaceなら要求値を保存する。userspaceに変更し、許容される表の最低値を要求する。測定子は一般ユーザー、通常優先度でCPU2に固定され、FD 3で要求し、FD 4で自身のコアサイクル数を読む。PMUイベントは固定し、ブロック中に有効時間と実行時間の差が増えたら停止する。
3. 各試行で開始側を要求して30 ms負荷をかけ、要求前5ブロックを記録する。目標の書き込み開始・完了をCLOCK_MONOTONIC_RAWで記録し、**完了を0 µs**とする。書き込み中は観測できない。直後から終了時刻が20 ms以上になる最初のブロックまで連続測定する。到達時刻の検出・試行の採否判定・補充はしない。
4. 1ブロックで依存ADD 1,024回を100標本測る。実効MHzはコアサイクル増分÷スレッドCPU時間（µs）。読出し境界のずれを含む区間平均で、瞬間値やPLLの切替時刻は確定できない。各方向の全試行後にメモリから生データを書き出す。
5. ヘルパーが方向ごとに元の設定へ復元する。終了状態、復元ログ、設定差分、試行数、20 msの観測範囲を照合し、異常時は次の方向へ進まない。測定子の制限は各方向120秒。全体で30分経過後は次の方向を開始しない。両方向の復元確認後にオフライン作図する。

## 6. 出力の読み方

| 方向別ファイル | 内容 |
|---|---|
| `probe.csv` | 書き込み開始・完了とブロック開始・終了の絶対ns、スレッドCPU時間、サイクル数、生ΔTSC各100個。ブロック−5～−1は要求前 |
| `trace-blocks.csv` | 相対µs、隙間、実効MHz（`cycles_per_thread_us`）、平均実行時間、ΔTSC、ブロックの有効性 |
| `trace-trials.csv` | 各試行の書き込み時間、最初の観測時刻、最終時刻、最大の隙間、有効時間割合、開始・終盤の実効MHz中央値 |
| `trace-100us.csv` | 0～20 msの200区間。ブロック中点で分類し、各試行内の中央値から試行間中央値を求める。欠測は空欄 |
| `trace-frequency`、`trace-20ms`、`trace-ticks` | 順に実効MHz、ADD列の平均実行時間（ns）、ΔTSC中央値。各図をPNG・SVGで保存 |

灰色は有効ブロック、橙は試行0、青は100 µs区間の中央値（本測定5試行以上、予備2試行）。`valid=1` はスレッドCPU時間と壁時計時間の比が0.90～1.05、サイクル数が正、長さ200 µs以下、終了が20 ms以内。境界をまたぐ最終ブロックも生データには残す。要求前に有効3ブロック以上、18～20 msに有効10ブロック以上あり、各中央値が対応する要求値の±5%内なら、それぞれ `start_ok`、`tail_ok` が1になる。いずれも診断用で試行の除外には使わない。再作図は `bash plot_results.sh --offline "$OUT/response"`。

## 7. 中断・異常時

エラー・中断・タイムアウト時もヘルパーの復元終了を待つ。最後の方向の `helper.log`、`before/cpufreq.txt`、方向別の `after/cpufreq.txt` を確認する。`Recovery needed` が出た場合に限り、該当ヘルパーの終了と保存状態を確認し、表示されたPIDで `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。次の比較で差が残る場合は測定を再開せず管理者に連絡する。

```bash
D="$OUT/pilot"  # 本測定時は "$OUT/response"
bash production_cpu_preflight.sh --cpu 2 --out "$OUT/recovered"
diff -u "$D/before/cpufreq.txt" "$OUT/recovered/cpufreq.txt"
```
