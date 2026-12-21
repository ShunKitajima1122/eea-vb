# CPUコア周波数遷移の測定

R. Schöne et al., “Energy Efficiency Aspects of the AMD Zen 2 Architecture,” IEEE CLUSTER 2021（ [IEEE Xplore](https://ieeexplore.ieee.org/document/9556102) 、 [arXiv:2108.00808](https://arxiv.org/abs/2108.00808) ）のV-BをAMD・Intel環境で再評価する実験リポジトリです。測定コードは同論文の [著者コード](UPSTREAM.txt) を基にしています。到達後の性能検証を行うV-B系の測定と、周波数応答を連続観測する実験があります。

[取得・更新と結果の保存先](GIT-SERVER-ja.md) を確認し、対象ホストと実行範囲を確認してから、リポジトリ内で各手順を実行してください。

## 実験を選ぶ

| 目的 | 入口・手順 |
|---|---|
| Intel（ `intel_cpufreq` ）の実測 3 点で周波数要求遅延を測る | [6 方向・各 10,000 試行の手順](INTEL-TRANSITIONS-ja.md#4-周波数要求遅延測定) |
| Intel（ `intel_cpufreq` ）の実測 3 点で要求から 30 ms の推定周波数を記録する | [6 方向・各 10 試行と電圧の取得手順](INTEL-TRANSITIONS-ja.md#5-30-ms-周波数測定) |
| Intelで依存ADDのΔTSCを連続取得し、2 msの周波数変化を推定する | [PMU事前確認・100 MHz刻みの校正・TSCのみの測定（非対象800 MHz）](INTEL-TSC-ja.md) |
| Intel 3機種で周波数要求直後の2 msに中間段があるか調べる（全非対象CPUに800 MHzを要求） | [実効周波数とΔTSCの同時観測、固定対照、方向別の図](INTEL-RESPONSE-ja.md) |
| AMD CPU（acpi-cpufreq）で周波数要求直後から30 msの推定周波数・実行性能・CPU電源電圧（対応センサーが必要）を測る | [AMD共通手順。遅延測定と同じ2または6方向、全policy変更、Boost一時無効化](EPYC-30MS-ja.md) |
| AMD CPU（acpi-cpufreq）で周波数遷移遅延を測る | [復帰確認＋5 ms＋乱数待機、20標本の移動平均。各方向10,000試行、全policyを変更しBoostを一時無効化](EPYC-LATENCY-ja.md) |
| Xeon E-2136で1.5 ↔ 2.8 GHzの周期要求に対する追従性を測る | [高頻度要求の実験手順（PMU・短い命令列）](INTEL-PERIODIC-ja.md) |
| 著者版を移植した測定で、単発の遷移遅延を調べる | `run_ftalat.sh` 、 [運用手順](OPERATIONS-ja.md) |
| Intelで固定周波数要求と実効周波数を照合する | `experiment_intel_static.py` 、 [運用手順](OPERATIONS-ja.md) |
| EPYC 9175Fで周波数差と遷移遅延の関係を調べる | [3組・上下各100試行と校正時のΔTSCを使う推定周波数の図](EPYC9175F-SWEEP-ja.md) |
| EPYC 9175Fで100 MHz刻みを仮定し、ΔTSCの最小単位を使って遅延を測る | [判定条件・実験手順・結果の読み方](EPYC9175F-GRID-ja.md) |
| EPYC 9175Fで目標到達後の5 msを記録し、42 tick刻みの原因を調べる | [到達後の時系列とTSCの診断手順](EPYC9175F-POST-ja.md) |
| EPYC 9175Fで適応版を測る | [EPYC 9175Fで通常優先度とFIFO 99・CIと中央値を比較する手順](EPYC9175F-ja.md) |
| EPYC 9175Fで定常性・周波数応答・非対象CPUの影響を診断する | `experiment_settling.sh` 、 `experiment_frequency_response.sh` 、 `experiment_offline_contrast.sh` 、 `experiment_background_dependency.sh` |

## 測定対象の確認

Intel の [周波数要求遅延測定と 30 ms 測定](INTEL-TRANSITIONS-ja.md) は `python3 -I -B experiment_intel_transitions.py --check` で読み取り専用の確認を行います。CPU2 の `base_frequency` を探索上限とし、取得できない場合は `--fallback-max-khz` で上限を指定します。探索・予備・本測定では `--allow-all-policies` が必須です。全オンライン policy を制御し、非対象 CPU には各最低値を要求し、Turbo を一時的に無効化します。現在の policy の許可範囲内で 100 MHz 刻みに実効周波数を確認し、合格した最小・最大の要求値を選びます。両端の中点を 100 MHz 単位に四捨五入し、その値も実測で確認します。機種の指定は不要です。

AMDの遷移遅延測定と30 ms観測では、全CPUで共通の検査を行い、全policyの共通ACPI表から2点または3点を選びます。CPU2のSMT相方は実機から取得し、TSC増加率は実測します。SMT設定は変更しません。読み取り専用の事前確認は全機種で共通です。

```bash
bash experiment_adapted.sh --latency-only-check
bash experiment_adapted.sh --trace-30ms-check
```

予備・本測定では全ソケットのpolicyとBoostに影響するため、許可された専用時間帯に `--allow-global` を指定します。論理CPUごとに独立したpolicy、MSR、PMUなどの条件は各手順書を参照してください。

`python3 -I -B cpu_identity.py amd-acpi 2` でCPU2のAMDベンダーと必要な機能を検査し、識別情報を表示できます。旧来のIntel実験では `e2136` 、 `gold6326` または `intel-periodic` を指定します。2 msの観測ではCore i5-6200Uも対象に含める `intel-response` を使います。汎用V-Bは `x86` でAMD・Intelの識別情報を確認し、機種固有の実験には個別の制約があります。これは構成の誤りを検出するための照合です。同型の個体は区別できません。実行前にCPUFreq policy、SMT、affinityと許可された実験範囲も確認してください。

## 遷移遅延の自動作図

V-B遅延測定と自己テストにはPython 3とuv（PATHまたは `~/.local/bin/uv` ）を使います。初回はネットワークに接続して `bash plot_results.sh --check` を実行します。uvがMatplotlibとNumPyを用意し、描画を確認します。測定と復元の後、条件ごとに分布 `latency` と試行順の散布図 `latency-trials` を別々のSVGとPNGで保存します。再作図は `bash plot_results.sh 結果ディレクトリ` です。 [採用基準とグラフの見方](OPERATIONS-ja.md#v-bの自動作図) も確認してください。

## 高頻度要求の入口

`experiment_intel_periodic.py` は別物理コアから周期要求を送り、 `--observer pmu` でコアサイクルの窓平均、 `--observer loop` で短い命令列のΔTSCを記録します。 `analyze_intel_periodic_loop.py` は固定対照を使って周波数を換算し、棒グラフと要求時刻つきの時系列図を生成します。

## 共通の準備と資料

- [取得・更新・サーバーへの配布](GIT-SERVER-ja.md)
- [準備、実行、復元](OPERATIONS-ja.md) · [測定方法と出力](METHODS-ja.md) · [トラブル時の確認](TROUBLESHOOTING-ja.md)
- [変更履歴・実機結果](CHANGELOG-ja.md) · [既存の検証記録](VALIDATION.txt)

対象CPUの機種と変更範囲を確認してから実行します。共有サーバーでは対象CPUと制御CPUの使用枠を確保します。全policy、Boost、アイドル状態、CPUのオンライン状態を変更するEPYC向けの条件では、その影響範囲を含む実験枠が必要です。測定後は実行ログの復元結果を確認してください。

`upstream/` は [著者原本](UPSTREAM.txt) 、 `patched/` は [移植版](CHANGES.patch) です。周波数設定の監督と復元には `ftalat_cpufreq_helper.c` を使います。既存テストの入口は `bash run_ftalat.sh --self-test` です。ライセンスは [GPL-3.0-or-later](LICENSE) です。
