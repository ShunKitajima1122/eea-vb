# EPYC 9175F の優先度比較実験

## 目的と範囲

上昇方向の採用数が以前の適応版で0件だった原因を調べる。v9 の復帰方式を `wait-5ms` にそろえ、CPU2で1.5 GHzと2.8 GHzの間を下降・上昇とも各100試行測る。1方向につき測定子プロセスの上限は120秒。RT0とFIFO 99で各1回実行し、それぞれ**同一の試行**を2通りに集計する。

| 条件 | 測定スレッド | 到達後と復帰後の検証 |
|---|---|---|
| A | SCHED_OTHER 0 | 平均の95%信頼区間（CI） |
| B | SCHED_FIFO 99 | 平均の95%信頼区間 |
| C | Aと共通 | ブロック中央値 |
| D | Bと共通 | ブロック中央値 |

- 初回到達は全条件で目標の四分位範囲への初回進入。復帰は開始側CIを±5%広げた範囲に入り、5 ms待った後に検証する。5 msを遷移遅延に加算しない。
- 200 msのウォームアップ後、100標本×100ブロックで校正。ブロック中央値の下から2番目と上から2番目を境界とし、到達時と復帰時の各100標本の中央値を検証する。B・Dにも同一CPU上の補助スレッドを追加しない。
- これは適応版の加算命令列の実験。APERF/MPERFで約13 msを観測した `frequency_response` は別の実験であり、今回の結果だけでカウンタ測定への優先度の影響は決まらない。

## 1. 使用版の準備

EPYC 9175Fで一般ユーザーのBashから実行する。以下の各節は同じシェルを使う。既存の作業に変更があれば更新前に停止する。ローカル結果はGitに追加しない。

```bash
cd "$(git rev-parse --show-toplevel)"
git status --short --branch
git remote
```

対象は このリポジトリの main。作業ツリーがクリーンなら以下を実行する。各節でエラーが出たら次の節に進まない。

```bash
(
  set -eu
  test "$(git branch --show-current)" = main
  test -z "$(git status --porcelain)"
  git pull --ff-only origin main
  python3 -I -B cpu_identity.py epyc9175f 2
  git rev-parse HEAD
  sha256sum --quiet -c SHA256SUMS
  bash -n experiment_adapted.sh
  grep -q -- '--compare-median' experiment_adapted.sh
)
```

## 2. 読み取り専用の事前確認と一般ユーザーでのビルド

この節ではCPU設定を変更しない。実行結果はリポジトリ外の新規ディレクトリに保存する。

```bash
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/epyc9175f-scheduling.XXXXXXXX")
printf 'Run=%s\n' "${OUT##*/}"
(
  set -eu
  test -n "$OUT" && test -d "$OUT"
  python3 -I -B cpu_identity.py epyc9175f 2
  git rev-parse HEAD > "$OUT/git-commit.txt"
  bash run_ftalat.sh --cpu 2 --out "$OUT/pre"
  cat "$OUT/pre/cpufreq.txt"
  taskset -pc $$
  python3 - <<'PY'
import os
from pathlib import Path
root = Path('/sys/devices/system/cpu')
policy = root/'cpufreq/policy2'
allowed = os.sched_getaffinity(0)
assert 2 in allowed and allowed - {2}, allowed
assert 'AMD EPYC 9175F' in Path('/proc/cpuinfo').read_text()
assert (root/'online').read_text().strip() == '0-15'
assert (root/'cpu2/cpufreq').resolve() == policy
assert (root/'cpu2/topology/thread_siblings_list').read_text().strip() == '2'
assert (policy/'freqdomain_cpus').read_text().strip() == '2'
for i in range(16):
    p = root/f'cpufreq/policy{i}'
    for key in ('affected_cpus', 'related_cpus'):
        assert (p/key).read_text().strip() == str(i), (p, key)
    assert (p/'scaling_driver').read_text().strip() == 'acpi-cpufreq'
    assert 'userspace' in (p/'scaling_available_governors').read_text().split()
    for f in ([1500000, 2800000] if i == 2 else [1500000]):
        assert str(f) in (p/'scaling_available_frequencies').read_text().split()
        assert int((p/'scaling_min_freq').read_text()) <= f <= int((p/'scaling_max_freq').read_text())
    assert Path(f'/dev/cpu/{i}/msr').is_char_device()
print('EPYC 9175F topology and frequencies OK')
PY
  cat /proc/sys/kernel/sched_rt_{runtime,period}_us
  bash run_ftalat.sh --self-test
  bash build_adapted_ftalat.sh
  sha256sum build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
)
```

## 3. ヘルパーの一致確認

```bash
cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
```

一致したら次の節へ。旧版でもバージョン文字列は同じ場合がある。不一致ならヘルパー更新が必要。共有ファイルのため、利用中の実験や未復元の状態がなく、管理者が更新を許可した時間に限って以下を実行する。既設版の復元用に更新前のファイルとハッシュを管理者が保管する。測定終了時にインストール済みバイナリは自動で戻らない。

```bash
bash run_ftalat.sh --install-helper &&
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
```

更新できない場合はここで停止する。バイナリ照合を外さない。

## 4. 定常確認（ここから全CPUに影響）

**占有・変更が許可された時間帯のみ実行する。** 過去の条件に合わせ、全オンラインpolicyを一時的にuserspaceへ切り替え、非対象15コアに1.5 GHzを要求し、全体のBoostを無効にする。CPU2以外のジョブにも影響する。hotplug、C-state設定、RT帯域、IRQの変更は行わない。ほかの実験と並走させない。

`--check` は実負荷をかける。RT0で2.8 → 1.5 → 2.8 GHzを要求し、各段階で1秒待ってから300 ms窓を10個取得する。9窓以上の合格とMSR照合、設定復元が必要。負荷の上限25秒、MSR監視20秒。sudoはヘルパーとMSR読み取りに使用し、測定本体は一般ユーザーで動く。

```bash
(
  set -eu
  python3 -I -B cpu_identity.py epyc9175f 2
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  bash experiment_background_low.sh --check "$OUT/check"
  grep -E 'STATIC_STAGE|STATIC_CHECK|RESTORATION' "$OUT/check/helper.log"
  cat "$OUT/check/msr-check.txt"
  diff -u "$OUT/check/before/cpufreq.txt" "$OUT/check/after/cpufreq.txt"
)
```

失敗、設定差分、再起動、ソースやヘルパーの変更があれば先へ進まない。原因を解消後に新しいOUTでやり直す。

## 5. 通常優先度の予備測定

```bash
run_epyc9175f_pilot() (
  set -eu
  python3 -I -B cpu_identity.py epyc9175f 2
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  local rt=$1 dest="$OUT/rt$1" rc=0
  bash experiment_adapted.sh --rt-priority "$rt" --compare-median --wait-5ms \
    "$OUT/check" "$dest" || rc=$?
  if ((rc != 0 && rc != 2)); then exit "$rc"; fi
  grep -Ex 'state=(complete|no_samples)' "$dest/comparison-status.txt"
  cat "$dest/comparison.csv"
  for d in "$dest"/wait-5ms/{forward,reverse}; do
    grep -E 'SCHEDULING|MEASUREMENT|PILOT_SWITCHES|RESTORATION' "$d/helper.log"
    diff -u "$dest/before/cpufreq.txt" "$d/after/cpufreq.txt"
    cat "$d/median-summary.csv"
  done
)
run_epyc9175f_pilot 0
```

両方向で `scheduler=0 priority=0`、`BOOST_RESTORATION errors=0`、`HELPER_RESTORATION errors=0 child_status=0` と設定差分なしを確認する。終了値2で `state=no_samples` はCI方式のフィルタ後の採用が0件の条件があることを表す。中央値方式の件数を別に見る。

## 6. FIFO 99の比較測定

前節の正常終了・復元と、CPU2でのFIFO 99使用許可を確認後に実行する。RT帯域を拡大しない。定常確認はRT0のまま共用し、測定だけを変更する。

```bash
run_epyc9175f_pilot 99
```

両方向で `scheduler=1 priority=99` と復元成功を確認する。ログが一致しない場合はスクリプトが停止する。出力先の再使用は不可。

## 7. 集計と解釈

```bash
for d in "$OUT"/rt{0,99}/wait-5ms/{forward,reverse}; do
  printf '\n%s\n' "$d"
  grep '^ADAPTED_RESULT' "$d/analysis.txt"
  grep -E '^(group|author_shift_minus_1|median_shift_minus_1),' "$d/median-summary.csv"
  grep '^PILOT_SWITCHES' "$d/helper.log"
done
```

- forwardは2.8 → 1.5 GHz、reverseは1.5 → 2.8 GHz。各方向でA対B、C対Dを比較する。A対C、B対Dは同一試行内の検証方式の差である。
- `median-summary.csv` は件数、最小、中央値、p95、最大（µs）を記録する。p95は昇順の切り上げ順位。主集計の `shift_minus_1` は無効試行とその直前および最終行を除くため、最大99/100件。除外前は `author_raw` と `median_raw`。0件は遅延0として扱わない。
- `median-comparison.csv` で個々の採否、`median-reference.csv` で判定範囲、`trials.csv` でCI不一致（reason_maskの2は到達、4は復帰、6は両方）を確認する。採用率の改善と周波数の安定は別に評価する。
- `PILOT_SWITCHES` は100試行区間全体の自発・非自発コンテキストスイッチ数。約50 msの長い値だけでRT制限を原因と断定しない。順序や温度の影響を調べる場合は別の許可枠で実行順を反転した組を取る。

## 中断・復旧

Ctrl+Cや測定子のタイムアウト後もヘルパーの復元処理を待つ。各 `helper.log` の末尾と `before/cpufreq.txt`、`after/cpufreq.txt` を照合する。復元失敗やログ欠落なら後続を停止し、対象policy、Boost、状態ファイルを確認する。

```bash
find "$OUT" -name helper.log -exec grep -HE 'HELPER pid=|RESTORATION|Recovery needed|ERROR' {} +
```

`Recovery needed` があれば、当該ヘルパーの終了と保存ファイルを確認し、表示された `sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID` を実行する。PIDは該当ログのヘルパーPID。再度 `bash run_ftalat.sh --cpu 2 --out "$OUT/recovered"` で取得し、該当実験のbeforeと比較する。状態ファイルがない、または差分が残る場合は、再測定せずログとスナップショットを管理者に渡す。
