# EPYC 9175F：周波数遷移遅延の再評価（v9）

[GitHubリポジトリ](https://github.com/ShunKitajima1122/eea-vb)（非公開）。論文「Energy Efficiency Aspects of the AMD Zen 2 Architecture」V-Bを、epychost / AMD EPYC 9175F・CPU2・acpi-cpufreq・SMT無効の構成で再評価する実験プログラム。

CPU全体のBoostを無効にし、非対象policyへ1.5GHzを要求して、CPU2の2.8↔1.5GHzを調べる。**全オンラインpolicyの設定に影響するため、サーバー全体の実験時間を確保する。**

## 最初に読む文書

| 目的 | 文書 |
|---|---|
| 研究室サーバーへ取得・更新する | [GIT-SERVER-ja.md](GIT-SERVER-ja.md) |
| 準備、定常確認、測定、結果保存、復旧を行う | [OPERATIONS-ja.md](OPERATIONS-ja.md) |
| アルゴリズム、出力、論文・著者コードからの変更を調べる | [METHODS-ja.md](METHODS-ja.md) |
| エラーや採用0件を調べる | [TROUBLESHOOTING-ja.md](TROUBLESHOOTING-ja.md) |
| これまでの対策・実機結果を調べる | [CHANGELOG-ja.md](CHANGELOG-ja.md) |
| ローカルの模擬テスト証跡を調べる | [VALIDATION.txt](VALIDATION.txt) |

取得・更新 → 準備とself-test → 定常確認 → 測定 → 採用数と復元の確認、の順に進む。ソース更新・再起動後は新しい定常確認が必要。

## 同梱する3つの実験

| 入口 | 役割 | 論文との関係 |
|---|---|---|
| `experiment_adapted.sh` | v9：校正と復帰処理を変更した2方式×2方向の比較 | 適応版、`paper_equivalent=0` |
| `experiment_settling.sh` | v8：固定周波数対照、校正比較、復帰後の性能推移 | 診断専用、`latency_validated=0` |
| `experiment_background_low.sh` | 定常確認と、著者版移植の測定・試行診断 | 移植修正を含む。変更点はMETHODS参照 |

v9の降下方向では採用サンプルが得られたが、上昇方向は採用0件。数値と解釈の限界はCHANGELOG冒頭を参照する。診断の完了、設定の復元、遅延測定の成功は別々に確認する。

## ソースと出典

- `upstream/`：固定コミットの著者原本。出典は[UPSTREAM.txt](UPSTREAM.txt)。
- `patched/`：著者版の移植コード。原本との差分は[CHANGES.patch](CHANGES.patch)。
- `adapted_ftalat.c` / `settling_probe.c`：適応版測定と診断。
- `ftalat_cpufreq_helper.c`：設定変更、PMU FDの準備、監督、復元。
- `tests/`：模擬テスト。通常の入口は`run_ftalat.sh --self-test`。

ライセンスは[GPL-3.0-or-later](LICENSE)。ビルド生成物と測定結果はGitへ含めない。旧ZIP・bundleはGitHub上の同梱物ではない。旧文書名のGLOBAL-BOOST-ja.mdと本番サーバー実行手順.mdは統合先への案内として残す。
