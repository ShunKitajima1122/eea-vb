# EPYC 9175F搭載の共有サーバでの実験手順

研究室の共有サーバ（AMD EPYC 9175F、16コア、SMT無効、acpi-cpufreq）で、[周波数差と遷移遅延の実験](EPYC9175F-SWEEP-ja.md)を準備から終了確認まで行う手順。判定条件と出力の定義はSWEEPの資料、症状別の対応は[TROUBLESHOOTING-ja.md](TROUBLESHOOTING-ja.md)にある。この資料は、共有サーバで他の利用者とサーバの状態を損なわずに実行する順序と確認項目をまとめる。

## 出典と位置づけ

- 対象論文：R. Schöne et al., “Energy Efficiency Aspects of the AMD Zen 2 Architecture,” IEEE CLUSTER 2021（[IEEE Xplore](https://ieeexplore.ieee.org/document/9556102)、DOI 10.1109/Cluster48925.2021.00087、[arXiv:2108.00808](https://arxiv.org/abs/2108.00808)）。V-Bの周波数遷移遅延の測定を再評価する。
- 著者コード：[tud-zih-energy/2021-rome-ee のftalat](https://github.com/tud-zih-energy/2021-rome-ee/tree/ee736c39894fada887200103d84ded9c5883fae1/ftalat)（commit `ee736c3`）。原本は `upstream/`、移植版は `patched/`、差分は [CHANGES.patch](CHANGES.patch)、移植の内容は [METHODS-ja.md](METHODS-ja.md#著者コードと移植範囲)。
- この手順の測定子 `adapted_ftalat.c` は、著者の依存ADD命令列とRDTSCの計時を残し、到達判定を独自に変えた別測定である。結果は `paper_equivalent=0` と記録され、論文の数値と同じ方法の再現ではない。

## 1. 共有サーバでの原則

### 実験中だけ変わるもの（自動で復元される）

| 対象 | 実験中の状態 | 復元 |
|---|---|---|
| 全16 policyのgovernor | userspace | 実験前の値（2026-12-13時点はschedutil） |
| 非対象CPU（0, 1, 3〜15）の周波数要求 | 1.5 GHz | governorの復元に伴い元の制御へ戻る |
| CPU2の周波数要求 | 1.5 / 2.8 / 4.2 GHzを切り替え | 同上 |
| 全体と各policyのBoost | 無効 | 実験前の値（2026-12-13時点は1） |
| CPU2の負荷 | 測定中は100% | 測定子の終了で解消 |
| MSR | rootのヘルパーが読み取るだけ | 書き込みなし |

ヘルパー `/usr/local/libexec/ftalat-cpufreq-helper` が開始時の設定を保存し、正常終了、Ctrl+C、子プロセスの失敗、呼び出し元の消失、INT/TERM/HUPのいずれでも元へ戻す。同時に1つの実験しか動かないよう排他ロックを取る。設定を変える時間は、2026-12-13の実測で定常確認約20秒、予備約15秒、本測定約80秒、合計約2分。その間、他の利用者のジョブはBoostなし・1.5 GHz要求で動くため遅くなる。

### 変えないもの・してはいけないこと

- CPUのオフライン化、IRQの割り当て、`scaling_min_freq`/`scaling_max_freq` の変更（上下限を広げない）、UEFI/BIOS、カーネルモジュール（`modprobe` しない）、サービス、パッケージ、再起動。
- スクリプト全体を `sudo bash` で実行すること。sudoを使うのはヘルパーの内部と、管理者が許可した場合のヘルパー更新・復旧だけ。
- `/sys` への手動書き込み、`cpupower` による設定。実験と競合し、ヘルパーが保存した「元の状態」と食い違う。
- ヘルパーを `kill -9` すること、復元前に端末を閉じること。SIGKILLでは自動復元できない（第6節）。
- `/run/vb-*.state` の削除。未復元の設定を戻す唯一の記録である。
- 判定条件や時間制限を緩めて完了扱いにすること、復元エラーのまま次の測定へ進むこと。
- サーバ上のソースの編集、`git reset --hard` や強制pull。更新は `git pull --ff-only` だけを使う。
- 開発用の `tests/privsep_root_test.sh` の実行（共有サーバでは不要）。

## 2. 事前調整（実験日の前）

1. 管理者と利用者に、日時、所要時間（作業全体で1時間程度の枠、うちCPU設定の変更は約2分）、影響（全コアのBoost無効と1.5 GHz要求、CPU2の占有）を知らせ、実験枠の許可を得る。
2. 既設ヘルパーが現在のビルドと一致するかを第3節の最後の `cmp` で確かめる。一致しなければ測定できない。ヘルパーの更新は共有ファイルの変更なので、[20 msの手順1a](EPYC9175F-20MS-ja.md#1a-既設ヘルパーと一致しない場合)に従い、管理者の許可と旧版の保管を済ませてから行う。
3. 保存先に約350 MB（2026-12-13の1回分）を含め、2 GiB以上の空きとクォータを確保する。
4. 接続が切れるとHUPで実験が中断される（復元はされる）。`tmux` か `screen` が既にあれば、その中で作業する。無ければ導入せず、安定した回線で端末を閉じずに作業する。

## 3. 読み取りだけの準備（CPU設定を変えない。いつでも実行してよい）

一般ユーザーのBashで順に実行し、エラーが出たら止める。取得・更新の詳細は[GIT-SERVER-ja.md](GIT-SERVER-ja.md)。

```bash
cd ~/eea/v-b/eea-vb
git status --short          # 何も表示されないことを確認してから次へ
git pull --ff-only
git log -1 --oneline
mkdir -p "$HOME/eea/v-b/results"
OUT=$(mktemp -d "$HOME/eea/v-b/results/epyc9175f-response.XXXXXXXX")
printf 'OUT=%s\n' "$OUT"
```

`OUT` は後の節でも使う。端末を開き直した場合は、表示されたパスを `OUT=...` で設定し直す。

```bash
(
  set -eu
  test -z "$(git status --porcelain)"
  git rev-parse HEAD > "$OUT/git-commit.txt"
  sha256sum --quiet -c SHA256SUMS
  python3 -I -B cpu_identity.py epyc9175f 2
  python3 -I -B grid_sweep.py preflight /sys/devices/system/cpu
  bash plot_results.sh --check
  bash plot_results.sh --offline --check
  bash run_ftalat.sh --self-test
  bash build_adapted_ftalat.sh
  cmp build/ftalat_cpufreq_helper /usr/local/libexec/ftalat-cpufreq-helper
  df -h "$OUT"
  taskset -pc $$
)
```

`plot_results.sh --check` は初回だけネットワークに接続し、uvでMatplotlibとNumPyを取得する。`--self-test` は模擬データのテストで、CPU設定を変えない。

## 4. 開始直前の確認（実験枠の中で、まだ設定は変えない）

他の実験や利用者と重ならないこと、サーバが通常状態であることを確かめる。

```bash
who
uptime
ps -eo psr,user,pid,pcpu,etime,comm --sort=-pcpu | awk 'NR==1 || $1==2' | head -20
pgrep -a -f 'ftalat|adapted_ftalat|settling_probe|experiment_' || echo 'no running experiment'
ls -l /run/vb-*.state 2>/dev/null || echo 'no recovery state'
bash run_ftalat.sh --cpu 2 --out "$OUT/pre"
grep -h '^scaling_governor=' "$OUT/pre/cpufreq.txt" | sort | uniq -c
grep -h 'boost=' "$OUT/pre/cpufreq.txt" | sort | uniq -c
```

`run_ftalat.sh --cpu 2 --out` は設定を読むだけのスナップショット。次のいずれかに当たれば開始しない。

| 状況 | 対応 |
|---|---|
| CPU2で他の利用者の重い処理が動いている | 終わるまで待つか、日程を調整する |
| 実験プロセスが動いている、`/run/vb-*.state` がある | 他の実験中か、前回の実験が未復元。所有者と管理者に連絡する。状態ファイルを消さない |
| governorがuserspace、Boostが0など、通常と違う | 前回の実験が未復元の可能性がある。ヘルパーは開始時の状態を「元の状態」として保存するため、そのまま始めると異常な状態を復元してしまう。管理者に通常状態を確認する。2026-12-13の通常状態は、全16 policyがschedutil、Boost=1、下限1.5 GHz、上限4.2 GHz |

## 5. 測定（ここから全16コアに影響する）

各ステップの後に復元を確認し、満たさなければ後続へ進まない。どのステップも、異常時は第6節に従う。

### 5.1 定常確認（約20秒）

2.8 → 1.5 → 2.8 GHzの要求に、CPU2が負荷中に追従するかをMSRと性能カウンタで確かめる。

```bash
(
  set -eu
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  bash experiment_background_low.sh --check "$OUT/check"
  grep -E 'STATIC_CHECK|RESTORATION' "$OUT/check/helper.log"
  cat "$OUT/check/msr-check.txt" "$OUT/check/exit-status.txt"
  diff -u "$OUT/check/before/cpufreq.txt" "$OUT/check/after/cpufreq.txt"
)
```

`STATIC_CHECK pass=1`、`MSR_STATIC_CHECK pass=1`、`BOOST_RESTORATION errors=0`、`HELPER_RESTORATION errors=0 child_status=0`、`exit-status.txt` が0、差分なしを確認する。

### 5.2 予備測定（約15秒、6方向×10試行）

```bash
(
  set -eu
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  sha256sum --quiet -c SHA256SUMS
  bash experiment_adapted.sh --grid-sweep-pilot "$OUT/check" "$OUT/sweep-pilot"
  python3 -I -B grid_sweep.py pilot "$OUT/sweep-pilot"
  cat "$OUT/sweep-pilot/difference-summary.csv"
  diff -u "$OUT/sweep-pilot/"{before,after}/cpufreq.txt
)
```

全方向で10試行中8件以上の採用が本測定の条件（`grid_sweep.py pilot` が検査する）。各方向の `batch-0/grid-reference.csv`、`batch-0/tick-band.csv`、`trace-frequency.png` を見て、4.2 GHzの校正不能、qの不一致、終盤の未到達が目立てば本測定を保留する。

### 5.3 本測定（約80秒、6方向×100試行）

```bash
(
  set -eu
  test "$(git rev-parse HEAD)" = "$(cat "$OUT/git-commit.txt")"
  sha256sum --quiet -c SHA256SUMS
  dest="$OUT/sweep"
  bash experiment_adapted.sh --grid-sweep "$OUT/check" "$dest" "$OUT/sweep-pilot"
  grep -qx 'state=complete' "$dest/comparison-status.txt"
  diff -u "$dest/"{before,after}/cpufreq.txt
  cat "$dest/difference-summary.csv" "$dest/difference-fit.csv"
  for d in "$dest"/*-to-*/batch-*; do
    grep -qx 'BOOST_RESTORATION errors=0' "$d/helper.log"
    grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$d/helper.log"
    diff -u "$dest/before/cpufreq.txt" "$d/after/cpufreq.txt"
  done
)
```

方向ごとに1バッチ取得し、そのたびに設定を復元する。各測定子の上限は120秒で、開始から30分を過ぎると新しいバッチを始めない。

## 6. 中断・異常時

- **自分で止めるとき：** Ctrl+Cを1回押し、ヘルパーの復元ログが出てプロンプトに戻るまで待つ。何度も押したり、`kill -9` したりしない。
- **エラーで止まったとき：** 後続の測定を始めない。復元結果を確認する。

```bash
find "$OUT" -name helper.log -exec grep -HE 'HELPER pid=|RESTORATION|Recovery needed|ERROR' {} +
ls -l /run/vb-*.state 2>/dev/null || echo 'no recovery state'
```

- **`Recovery needed` が出た、または状態ファイルが残っている：** そのヘルパーと測定プロセスが終了していることを `pgrep -a -f ftalat` で確かめてから、ログに表示されたPIDだけを指定して復旧する。

```bash
sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID
bash run_ftalat.sh --cpu 2 --out "$OUT/recovered"
diff -u "$OUT/pre/cpufreq.txt" "$OUT/recovered/cpufreq.txt"
```

- **差分が残る、状態ファイルが無いのに設定が戻っていない、復旧を拒否された：** 再測定や手動の書き込みをせず、`$OUT` 一式（特に `helper.log`、`pre/`、`recovered/`）を管理者に渡して判断を仰ぐ。再起動で直そうとしない（`/run` の状態ファイルが消える）。
- **電源断・OS停止の後：** 自動復元は保証されない。起動後に第4節のスナップショットを取り、通常状態と比べて管理者に報告する。
- 再測定する場合は、新しい `OUT` を作って第3節からやり直す。中断した出力先は上書きせず残す。

## 7. 終了確認（必ず行う）

測定の成否にかかわらず、実験前の状態に戻っていることを確かめてから実験枠を終える。

```bash
bash run_ftalat.sh --cpu 2 --out "$OUT/post"
diff -u "$OUT/pre/cpufreq.txt" "$OUT/post/cpufreq.txt" && echo 'restored to pre-experiment state'
ls -l /run/vb-*.state 2>/dev/null || echo 'no recovery state'
pgrep -a -f 'ftalat|adapted_ftalat|experiment_' || echo 'no running experiment'
```

差分なし、状態ファイルなし、実験プロセスなしの3点がそろえば終了。管理者と利用者に終了を知らせる。差分が残れば第6節に従う。

## 8. 結果の確認と後処理（CPU設定を変えない）

- 結果の読み方は[SWEEPの資料](EPYC9175F-SWEEP-ja.md#5-推定式と出力)を参照する。`difference-latency.png`、各方向の `trace-frequency.png`、`grid-histogram.png` を確認する。
- 作図だけの再実行は `bash plot_results.sh --offline "$OUT/sweep"`。判定を変えた版で再集計する場合は、出力先をコピーしてから各バッチに `python3 -I -B grid_sweep.py batch "$d"` を実行する。元の出力は残す。
- 結果はホームの `~/eea/v-b/results` に置き、`/tmp` や共有領域に残さない。手元へ転送した後も、サーバ上の生データは研究室の方針に従って保管または削除する。
- 共有する最小セットは、`git-commit.txt`、`pre/`、`post/`、`check/`、`sweep*/` の各 `helper.log` と集計CSV。
