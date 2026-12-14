# EPYC 9175Fで周波数遷移の到達遅延だけを測る

実行入口は `bash experiment_adapted.sh` の `--latency-only-check`、`--latency-only-pilot`、`--latency-only`。測定方法の識別子は `latency_only_v1`。CPU2で1.5、2.8、4.2 GHzの全6方向を1巡する。予備は各10回、本測定は各100回。棄却分は補充しない。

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

```bash
(
  set -eu
  test "$(cat "$OUT/git-commit.txt")" = "$(git rev-parse HEAD)"
  test -z "$(git status --porcelain)"
  dest="$OUT/main"
  bash experiment_adapted.sh --latency-only "$OUT/pilot" "$dest"
  grep -qx 'state=complete' "$dest/comparison-status.txt"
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

## 4. 到達時刻の意味

1. TSC増加率が4,200 tick/µsの±0.5%以内であることを確認する。旧方式のサイクル数を使う安定待ちや別途のMSR定常試験の代わりに、各バッチ内で両端を別々に200 ms負荷後、各100ブロック校正する。sysfsの全体と各policyの設定も照合する。
2. 1ブロックは依存関係のあるADD 1,024命令を100回計時したもの。壁時計が200 µsを超えたブロックは不一致。生ΔTSCは正の42 tickの倍数を要求し、固定校正で42 tick離れた値の組も確認する。ブロック中央値の2倍を超える標本を除いて平均を取り、除外11件以上は不一致。処理後は個々の標本を残さない。
3. 各端点の使えるブロックが90以上必要。平均の中央値をDとして両端から D(f) = a + b/f を校正する。周波数fの単位はMHz。固定要求の取り違えを検出する補助条件として、D × f が4,536,000 tick·MHzの±5%以内であることを要求する。これは既存の1,024 ADD計時で約1,080サイクル相当 × 4,200 MHzとした機種固有の目安。実周波数の独立測定ではない。
4. D(f) と D(f ± 100) の各中点を境界とし、境界を含む範囲に校正100個中80個以上が入ることを確認する。両端の帯が重なる場合は停止する。
5. 開始側に40 msと0〜999 µsの追加負荷をかけ、5個中4個以上の一致を確認する。目標の書き込み完了を時刻0とし、目標に連続3個一致した先頭の終了時刻を採る。直後5個中4個以上が一致すれば即終了。連続判定の隙間は100 µs以下。検証に失敗した場合は再探索しない。40 msは検証完了までの上限。時刻は CLOCK_MONOTONIC_RAW を使用する。
6. 検証後はすぐ次の試行に移る。スレッドCPU時間による実行割合の確認、サイクル数による周波数照合、38〜40 msでの持続確認は行わない。従って短期的なADD性能の到達遅延を測る。割り込みや他タスクの影響の切り分け、段数や終盤の再検証には[時系列測定](EPYC9175F-SWEEP-ja.md)を使用する。

## 5. 保存内容

- 各方向の `batch-0/latency.csv` は1試行1行。試行番号、採否、到達遅延（µs）、理由、開始側・直後の一致数をバッチ終了後に出力。棄却時の遅延は空欄。理由は `baseline`（開始側不一致）、`timeout`（未確認）、`validation`（確認後の検証失敗・時間切れ・ブロック間隔超過）。
- 生ΔTSC、ブロック時系列、サイクル数、スレッドCPU時間は保存しない。校正の帯と一致数、実行条件、復元確認、再現に必要な版の情報は残す。
- uvのNumPy・Matplotlibで測定後に集計し、方向別の試行順とヒストグラム、全体の周波数差と遅延の図をPNGとSVGで保存する。分布は採用試行のみ。再作図は `bash plot_results.sh --offline "$OUT/main"`。

## 6. 従来の結果との比較

保存済みの40 ms測定2回分（6方向 × 100試行 × 2）に対し、記録されたブロック時刻とΔTSCで新しい判定を再現した。比較対象は両データとも従来のモデル帯方式（50e50ec）。新旧とも採用した1,199件中1,180件で到達時刻が一致し、19件では新方式が最大147.171 µs早かった。従来は38〜40 msに有効ブロックがなかった1件も、直後の検証に合格したため新方式では採用された。

この比較で評価したのは判定条件の違いだけである。計測処理を減らすとブロック間隔や次の試行の開始時刻も変わるため、実機での遅延分布への影響は新たに測定する必要がある。従来方式と新方式の試行を混ぜて集計しない。
