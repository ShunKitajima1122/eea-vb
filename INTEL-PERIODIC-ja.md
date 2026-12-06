# Xeon E-2136の高頻度周波数要求

対象は `xeonhost` の Xeon E-2136です。低周波数1.5 GHzと高周波数2.8 GHzを交互に要求し、次の要求までに目標周波数帯へどれだけ追従するかを測ります。周波数設定の書き込みは別の物理コアで行い、対象CPU上ではPMUのコアサイクルを連続観測します。通常はCPU2が対象、CPU0が書き込み側で、CPU8はCPU2のSMT相方です。

## 準備

リポジトリを一般ユーザーで取得し、最新版でビルドします。対象・制御に使う物理コアの利用枠を確保してください。既定では対象の単一CPU policyを変更します。背景要求を指定すると選んだ非対象policyのgovernorと周波数要求も保存・変更・復元します。Boost、サービス、PMUのシステム設定には書き込みません。通常優先度から始めます。

```bash
cd "$HOME/eea/v-b/eea-vb"
git pull --ff-only
sha256sum -c --quiet SHA256SUMS
bash run_ftalat.sh --self-test
gcc -std=c11 -O2 -Wall -Wextra -Werror -pthread intel_periodic.c -o build/intel_periodic
python3 -B tests/intel_periodic_test.py
python3 -I -B experiment_intel_periodic.py --check --cpu 2
```

既設の監督ヘルパーがこの版と違う場合に限り、権限を持つ利用者が再設置します。実験中のsudoは1回の実行につき監督ヘルパーの起動だけです。測定子プロセスは一般ユーザーで動きます。

```bash
if ! cmp -s build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper; then
  bash run_ftalat.sh --install-helper
fi
sudo -v
mkdir -p "$HOME/eea/v-b/results"
OUT=$(mktemp -d "$HOME/eea/v-b/results/intel-periodic.XXXXXX")
printf '%s\n' "$OUT"
```

以下を **Bash** で実行します。実験入口は既存の空でない結果を上書きしません。

```bash
periodic() {
  local mode=$1 period=$2 window=$3 name=$4
  shift 4
  python3 -I -B experiment_intel_periodic.py --cpu 2 \
    --mode "$mode" --period-us "$period" --window-us "$window" \
    --rt-priority "${RT_PRIORITY:-0}" --run "$OUT/$name" "$@"
}
```

## 1. 固定周波数対照で観測窓を選ぶ

```bash
periodic fixed-low  200 5 fixed-low-w5 &&
periodic fixed-high 200 5 fixed-high-w5
```

各 `summary.json` の `quality_windows` と `fixed.in_band_windows` を確認します。目安は予定窓の95%以上が有効で、有効窓の95%以上が目標の±5%に入ることです。両周波数で外れる場合は10 µs窓で同じ対照を取り、採用した窓幅を機種・条件間でそろえます。10 µs窓を採用した場合、20 µs未満の要求間隔はこの入口の対象外です。5 µs窓でも10 µs間隔で有効窓がほとんど取れなければ、到達率は評価できません。

### 背景1.5 GHz要求との比較

まず5 µs窓と通常優先度を維持し、CPU2のSMT相方（通常CPU8）だけへの要求を追加します。非対象CPUを1.5 GHzで実行させる負荷は起動しません。--check が出す background_policies を確認してください。

```bash
python3 -I -B experiment_intel_periodic.py --check --cpu 2 --background-khz 1500000 &&
periodic fixed-low  200 5 fixed-low-w5-bg1500-sibling --background-khz 1500000 &&
periodic fixed-high 200 5 fixed-high-w5-bg1500-sibling --background-khz 1500000
```

過去の全非対象CPUへの1.5 GHz要求とそろえる場合は、CPU0を含む全オンラインpolicyへの変更が許可された実験枠で、各コマンドに --background-scope all を加えます。結果名の末尾は -bg1500-all に変えます。固定対照を通過した背景条件を、以降の反復書き込みと交互要求にも同じ引数で指定します。

## 2. 同一周波数を書き続けて送出間隔を確認する

長い間隔から順に、各候補を3回確認します。各 `summary.json` の `delivery` で、少なくとも99%の書き込みが次の予定時刻までに完了し、開始遅れのp99が要求間隔の10%以下であることを目安にします。最初にこの条件を満たさなくなったところで止め、その間隔と不足した指標を記録します。

```bash
W=5
P=200
for r in 1 2 3; do
  periodic repeat-low "$P" "$W" "repeat-low-p${P}-r${r}" || break
done
```

`P` を **100、50、40、25、20、10** の順に変更して同じ手順を繰り返します。必要に応じて `repeat-high` でも確認します。10 µs窓の場合は20 µsまでです。

## 3. 低・高を切り替える

送出条件を満たした間隔で実行します。以下は25 µsが通った場合の例です。交互要求では書き込み時間も変わり得るため、同じ送出基準を再確認します。

```bash
P=25
for r in 1 2 3; do
  periodic alternate "$P" "$W" "alternate-p${P}-r${r}" || break
done
```

優先度を変える必要がある場合はサーバーの運用条件を確認し、新しい結果ディレクトリで設定を分け、固定周波数と同一周波数書き込みの対照からやり直します。

## 記録と判定

- `settings.json` はGitコミット・CPU・policy・要求間隔・観測窓・優先度・背景要求とその対象policyを保持します。`helper.log` では `scope`、背景指定時の `BACKGROUND requested_khz=… policies=…`、`HELPER_RESTORATION errors=0 child_status=0` を確認します。復元が確認できるまで後続の条件を実行しません。異常時の復旧は[運用手順](OPERATIONS-ja.md)を参照してください。
- `capture.csv` は同じ単調時計上の予定時刻、設定処理（seekとwrite）の直前・直後、観測窓の両端、サイクル差、スレッドCPU時間、読み出し時間を保存します。100 msの連続取得中はファイルに書き込みません。期限を過ぎた要求はまとめて送らず、欠落として記録します。各実行には子プロセスと起動コマンドの時間上限があります。
- `tracking.csv` と `summary.json` は、要求の欠落、書き込んだが有効窓がなかった要求、有効窓があっても±5%の範囲に入らなかった要求、範囲に入った要求を集計します。到達率には方向に対応する要求値ごとの観測可能数と観測不能数を併記します。低・高の追従を比較する場合、先行する要求に追従していたかも時系列で確認します。
- 書き込み完了後から次の実書き込み開始までに完全に収まる有効窓を使います。窓幅、CPU実行時間、カウンタ読み出し時間、PMUの稼働時間で品質を判定します。コアサイクルを窓の実時間で割った平均から推定し、許可されていればRDPMC、利用できなければ継承したperf FDの読み出しを使います。
- 書き込み完了から最初の適合窓の終了までの時間は、この窓による検出時間です。書き込み中に進んだ遷移や窓より短い応答には時間分解能の限界があります。送出スケジュールの限界とCPUの周波数応答を別々に解釈します。
