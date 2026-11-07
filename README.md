# EPYC 9175F：著者版V-B・診断・復帰方式比較（v9）

CPU2以外の全オンラインpolicyをuserspace・1.5GHz要求に揃え、全体Boostをオフにする。CPU2の2.8→1.5→2.8GHzへの追従を確認し、通過した場合だけ著者版ftalatで両方向を各100試行する。対象は現在のepychost / EPYC 9175F・CPU2・SMT無効構成。

v8の実機では新校正と2.8GHz固定対照が30/30、復帰5ms/10ms後が10/10で一致した。v9はその校正を使う別の測定プログラムで、IQR到達後の継続確認と、従来の緩い検出後に5ms待つ方式を比較する。各方式で2.8→1.5GHzと逆方向を各100試行し、棄却理由・採用率・遷移時間・復元を別々に保存する。著者版そのものと同一条件とは主張しない。

新しいソースで`--check`を取り直し、`experiment_adapted.sh --compare`を使う。操作はOPERATIONS、測定の定義と違いはMETHODSを参照。既存の著者版ランナーとv8診断も引き続き同梱する。

**全サーバーのgovernor・周波数要求・Boostを変更するため、サーバー全体の実験時間を確保する。** 初期状態を保存して復元する。手動で設定済みの全体Boostオフ・全コアuserspace状態からも開始できる。

## 読む順番

GitHubリポジトリは[ShunKitajima1122/eea-vb](https://github.com/ShunKitajima1122/eea-vb)（非公開）。研究室サーバーでのclone・pull、認証、更新後の確認は[GIT-SERVER-ja.md](GIT-SERVER-ja.md)を参照する。Git bundleによる転送も使用できる。

| 文書 | 内容の管理先 |
|---|---|
| [OPERATIONS-ja.md](OPERATIONS-ja.md) | 初回準備、ヘルパー更新、実行コマンド、復元、結果の確認 |
| [METHODS-ja.md](METHODS-ja.md) | プログラムが行う操作、著者コードとの違い、測定値・出力の解釈 |
| [TROUBLESHOOTING-ja.md](TROUBLESHOOTING-ja.md) | エラーからの切り分けと必要なログ |
| [CHANGELOG-ja.md](CHANGELOG-ja.md) | 旧版の修正・実機観測の履歴 |
| [VALIDATION.txt](VALIDATION.txt) | ローカルで実行した検証と未検証事項 |

操作手順はOPERATIONSだけに記載する。旧GLOBAL-BOOST-ja.mdと本番サーバー実行手順.mdには統合先へのリンクを残した。

## コードの配置

- `experiment_background_low.sh`：今回の条件を固定した入口。`--check`、通常の`--measure`、無効理由を調べる`--diagnose`。
- `experiment_adapted.sh` / `adapted_ftalat.c`：v9の適応版測定。`--compare`で2方式×2方向の計400試行、`--iqr-stable` / `--wait-5ms`で1方式の両方向を実行する。`paper_equivalent=0`として保存する。
- `analyze_adapted.py`：完全な100試行・校正生データ・継続判定・raw/traceの整合性を確認し、両解釈の採用数とヒストグラムを出力する。採用0は成功にしない。
- `experiment_settling.sh` / `settling_probe.c`：v8の共通採取校正、固定周波数対照、復帰後推移。`--run`で両方、`--control` / `--settling`で個別に実行する。全4組40,000個の校正生データを保存する。手順はOPERATIONS、仕様はMETHODS。
- `summarize_settling.py`：校正生データから平均・SD・CIを再計算して整合性を検証し、校正と遷移直前の両方への一致、平均値の推移、5ms cycles観測を表示する。v7 CSVの再解析も可能。通常測定の採否は変更しない。
- `global_boost_probe.py`：CPU2の定常負荷とcycles計測。他policyの要求値も確認。
- `monitor_cpu2_control_state.sh` / `check_global_boost_msr.py`：独立したMSR記録と負荷時間区間の照合。
- `run_ftalat.sh`：一般的なビルド・インストール・著者版測定ランナー。
- `ftalat_cpufreq_helper.c`：設定、PMU FD、監督、全policyとBoostの復元を担当するrootヘルパー。
- `upstream/`：固定コミットの著者原本。`patched/`：通常測定に使う移植版。v9でも両ディレクトリ、通常ランナー、rootヘルパーをv6.1/v7/v8から変更していない。v8診断の共有処理は、既定動作を保つ条件付きの取り込み口を追加してv9からも利用する。

原本・測定コードと追加コードはGPL-3.0-or-later。出典は[UPSTREAM.txt](UPSTREAM.txt)、ライセンスは[LICENSE](LICENSE)、著者コードとの差分は[CHANGES.patch](CHANGES.patch)。旧版ZIPは比較用に残してある。
