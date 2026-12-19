# EPYC 9175FでΔTSCの刻みを考慮して遷移遅延を測る

3組・両方向の各100試行とqの仮説検証は[周波数差の実験手順](EPYC9175F-SWEEP-ja.md)を参照する。

CPU2で2.8 → 1.5 GHz、1.5 → 2.8 GHzを各10試行する。目標周波数を書き終えた時刻から20 msの全標本を保存し、取得後に遅延を判定する。目標付近で100 MHzごとに状態があると仮定する。物理的な制御幅やPLLの切替時刻はこの実験だけでは確定しない。従来のV-Bの判定と区別して記録する。

## 1. 準備と定常確認

**全16コアのpolicyを一時的にuserspaceにし、非対象CPUに1.5 GHzを要求して全体のBoostを無効にする。** 背景条件を従来の20 ms実験とそろえるため、これらが許可された実験枠だけで実施する。測定は通常優先度で行う。CPUのオフライン化、IRQやカーネル設定の変更は行わない。

1. [取得・更新手順](GIT-SERVER-ja.md)で対象リポジトリのmainを更新する。一般ユーザーのBashで、[20 ms共通手順書](EPYC-20MS-ja.md)で9175Fを選択して**手順1**を実行する。電圧を使わないため `export EPYC_VOLTAGE=auto` としてよい。CPU名、ベンダー、ファミリーとモデル番号、CPU2のaffinity、SMT相方、policy共有範囲、ドライバと周波数表、チェックサム、uvの作図、自己テスト、ヘルパーの一致を確認し、コミットを `$OUT/git-commit.txt` に保存する。CPU設定に書き込まない。ヘルパー不一致時は同資料の手順1aで停止・確認する。
2. 許可された時間に下記の定常確認を実行し、新しい `$OUT/check` を作る。負荷上限25秒、MSR監視20秒。3段すべて9/10窓以上、STATIC_CHECKとMSR_STATIC_CHECKのpass=1、両復元エラー0、設定差分なしが必要。旧版や再起動前の結果は使わない。

```bash
(
  set -eu
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  bash experiment_background_low.sh --check "$OUT/check"
  grep -E 'STATIC_STAGE|STATIC_CHECK|RESTORATION' "$OUT/check/helper.log"
  cat "$OUT/check/msr-check.txt"
  diff -u "$OUT/check/"{before,after}/cpufreq.txt
)
```
3. 同じシェルで次節を実行する。通常の20 ms手順の手順2・3は不要。実験全体にsudoを付けない。特権操作は権限分離ヘルパーと事前のMSR読出しに限定する。

## 2. 測定

```bash
(
  set -eu
  python3 -I -B cpu_identity.py epyc9175f 2
  test -z "$(git status --porcelain)"
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  sha256sum --quiet -c SHA256SUMS
  bash plot_results.sh --offline --check
  dest="$OUT/grid"
  rc=0
  bash experiment_adapted.sh --grid-latency "$OUT/check" "$dest" || rc=$?
  if ((rc != 0 && rc != 2)); then exit "$rc"; fi
  grep -Ex 'state=(complete|no_samples)' "$dest/comparison-status.txt"
  for d in "$dest"/grid-latency/{forward,reverse}; do
    echo "$d"
    grep -E 'MEASUREMENT|TRACE_COMPLETE|RESTORATION' "$d/helper.log"
    diff -u "$dest/before/cpufreq.txt" "$d/after/cpufreq.txt"
    cat "$d/grid-reference.csv" "$d/grid-summary.csv" "$d/grid-trials.csv"
    test -s "$d/grid-latency.png"
    test -s "$d/trace-20ms.svg"
    test -s "$d/trace-frequency.png"
  done
  diff -u "$dest/before/cpufreq.txt" "$dest/after/cpufreq.txt"
  exit "$rc"
)
```

各方向の測定子の上限は120秒。方向ごとに設定を復元する。scheduler=0、priority=0、BOOST_RESTORATIONとHELPER_RESTORATIONのerrors=0、child_status=0、設定差分なしを確認する。中断やタイムアウト後も復元を待つ。復元不明・失敗時は後続を止め、該当方向のhelper.logとbefore、afterを照合する。`Recovery needed` があれば当該ヘルパーの終了と保存ファイルを確認し、表示されたPIDに限り `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を使う。`bash run_ftalat.sh --cpu 2 --out "$OUT/recovered"` で再確認し、差が残れば管理者に連絡する。

## 3. 到達判定と検証

- **校正**　各方向の測定前に1.5 GHzと2.8 GHzを固定要求し、それぞれ200 ms負荷をかけて100ブロックを採取する。各ブロックは1024回の依存加算の計時を100標本含む。20 ms測定と同じ命令列と計時処理を用いる。
  - 生の整数ΔTSCの最大公約数を観測した刻み q とする。両固定条件で同じ q > 1 が得られ、時系列の全標本もその倍数であることを確認する。これは観測上の単位で、内部クロックの仕様を示すものではない。
  - 各固定条件で有効ブロックが90以上、サイクル数／スレッドCPU時間の中央値が要求値の±5%以内であることを確認する。有効ブロックごとのΔTSC中央値の中央値を M とし、閉区間 [M−q, M+q] に有効ブロックの80%以上が入ること、両端の帯が重ならないことを要求する。
- **取得**　開始要求後に30 msと疑似乱数による0〜999 µsの追加待機を置く。追加時間はhelper.logのGRID_WAITに記録する。要求前5ブロックを記録し、要求書き込み完了を0として20 msまで測る。スレッド時間／壁時計時間が0.90〜1.05、サイクル数が正、長さ200 µs以下のブロックを使う。20 msを越える最終ブロックを除く。
- **判定範囲**　ブロック中央値が目標の [M−q, M+q] にあり、かつ校正した実効周波数が目標から50 MHz未満の範囲にあることを求める。開始側の検証には開始側の帯を使う。
  - 例として M = 1638、q = 42 なら1596〜1680 tickが対象になる。1680 tickは一段手前でも出現し得る。そこで固定対照のサイクル数／スレッドCPU時間の中央値を L、H、観測値を C とし、1500 + 1300 × (C−L)/(H−L) MHz で二点校正する。100 MHz刻みを仮定した隣との中点ちょうどは棄却する。線形近似は仮説であり、推定値を100 MHzに丸めてはいない。
  - 事前5ブロック中4以上で開始側を確認する。目標側の条件を満たす有効ブロックが3連続し、間の隙間が各100 µs以下となる最初の組を探す。**1番目の終了時刻を到達遅延、3番目の終了時刻を確認時刻**とする。ブロック終了基準なので、実際の変化からブロック内の観測時間を含む。
  - 直後の5ブロックが20 msに収まり、隙間が各100 µs以下で4以上が目標側、さらに18〜20 msに有効10ブロック以上あり80%以上が目標側なら採用する。検証失敗後に次の候補を探し直さない。未確認や棄却を0 µsに置き換えない。

## 4. 結果の読み方

各方向は `$OUT/grid/grid-latency/{forward,reverse}` に保存される。終了コード2でstate=no_samplesなら、少なくとも一方向の採用数が0件。測定の失敗や復元失敗とは区別する。

| 出力 | 内容 |
|---|---|
| grid-control.csv / probe.csv | 固定対照と20 ms時系列の生データ |
| grid-reference.csv | 実測した刻み、帯の下限・中心・上限、サイクル数／スレッドCPU時間 |
| grid-trials.csv | ΔTSC中央値のみの初回進入、到達、3連続確認、検証完了の各時刻（µs）と採否・理由 |
| grid-summary.csv | 試行数、採用数、採用した到達遅延の最小値・中央値・最大値 |
| grid-latency.png / .svg | 試行ごとの候補と確認時刻。中央値だけを使う場合との時間差は別図 grid-latency-lag |
| trace-20ms.png / .svg | 1組当たりの平均実行時間（平均ΔTSC ÷ 4.2、単位ns）。未補正のサイクル数／スレッドCPU時間とΔTSC中央値は別図 trace-cycles、trace-ticks |
| trace-frequency.png / .svg | 固定対照のブロック平均ΔTSCの中央値で ΔTSC = a + b/f を二点校正した周波数。係数はtick-model.csv、推定値はtrace-blocks.csvとtrace-100us.csvのestimated_mhz。固定対照がない再生には出力しない |

reasonのbaselineは開始側、no_confirmationは3連続未確認、validationは後続5ブロック、tailは終盤の検証に対応する。再集計・再作図には `bash plot_results.sh --offline "$OUT/grid"` を使う。取得後の作図にはuvのMatplotlibとNumPyを使用する。

## 5. 固定対照がない過去の20 ms記録で判定を試す

```bash
# OLD は旧結果の response/trace-20ms ディレクトリ。保存先は新規指定。
bash plot_results.sh --replay "$OUT/replay" "$OLD"
```

各試行番号を両方向から除外し、ほかの9試行の要求前5ブロックを各開始周波数の参考値とする。有効40/45ブロック以上を要する。参考値以外の判定式は同じ。結果はreplay-で始まるCSV・図と新しい時系列図として別ディレクトリに保存する。新規実験の固定対照を用いた結果とは分けて扱う。この再解析はCPU設定に触れない。
