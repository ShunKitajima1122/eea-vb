# 障害対応

実行・復元コマンドは[OPERATIONS-ja.md](OPERATIONS-ja.md)、測定値の定義は[METHODS-ja.md](METHODS-ja.md)。この文書は症状ごとの切り分けだけを管理する。

| 症状 | 確認と対応 |
|---|---|
| frequency responseのRDPRU unavailable | 設定変更前の停止。CPUID未対応、命令実行制限、カウンター停止を確認。外部MSRへの自動切替はしない。--checkの出力を保存する |
| RESPONSE_CALIBRATIONで停止 | 1.5/2.8GHzの固定窓がnominal基準・品質を満たさない。helper.logとwindows.csvを保存し、基準や判定を緩めて先へ進まない |
| responseのobservedが0 | usable_trialsと品質除外件数を確認。品質合格で適合窓がなければ観測時間内に未観測。品質不足だけなら未到達とは結論しない。state=completeは取得完了の意味 |
| responseの最初の適合が約1窓後 | 同一周波数再要求では既に帯域内でも最初の窓の終了は約1窓後。0時間の遷移と比較する際、窓平均の観測時刻と物理的切替時刻を混同しない |
| offline contrastの事前条件で停止 | 初期オンライン0-15、CPU0/2の実行許可、SMT無効、専用ヘルパーの版/バイトを確認。手動でオフラインにしてから始めない |
| オフライン直後にcannot read active policy、attempted=0 | 初版の環境検査が非対象のオフラインpolicy属性を読んで停止した不備。2026-11-09修正版へ更新し、復元成功を確認したうえで新しい結果先で実行する。計測子の修正なので専用ヘルパーの再インストールは不要 |
| HOTPLUG_RESTORATIONが非0 | CPU構成復元が未完了。後続を実行せず、OPERATIONSに従い専用ftalat-hotplug-helper --recoverで復旧する。通常ヘルパーではVBSTATE3を復旧できない |
| fixed-pathが採用0件 | 固定2.8GHzでも検出/検証経路が校正と不一致という診断結果。target_first/target_mean/SD/CIを比較し、周波数遷移遅延の0件と混同しない |
| 依存性比較で高背景のcheckが失敗 | CPU2が非対象2.8GHz要求の下で1.5GHzへ追従しない可能性もある。該当blockのcheckログとMSRを保存し、定常不成立を無視して測定へ進まない |
| Background identity mismatch / Matching successful checkで停止 | --background-khzが確認・測定で違う。各条件専用のcheckを同じソースとbootで取り直す |
| dependency-statusがfailed / summary未作成 | 後続条件は停止。blockごとのcheck/comparison-console.logと復元ログを確認。未完了ブロックを補完して完成扱いにしない |
| contextの温度がnull/空配列 | センサー未提供または読取り不可。温度一定の証拠にはならない。読取り権限・提供センサーを確認する |
| ヘルパーの版・バイトが違う | 新パッケージでself-test後、v3をインストールする。旧ヘルパーで新条件を実行しない |
| install cannot stat / Permission denied | NFS root_squash等でrootがホームを読めない場合がある。ランナーのパイプ経由インストールを使う。権限を777にしない |
| background frequency exceeds current bounds/table | 非対象policyのどれかで1.5GHzを要求できない。変更前に停止するので、表・上下限・policyを確認する。上下限を勝手に広げない |
| Global Boost preflightで停止 | 各active policyのboost、global、driverを確認。global=0でlocal=1混在は不整合として拒否する |
| BOOST_HWCRが読めない、disabledでもcpb_dis=0 | 全CPUの禁止確認ができないため測定前に停止して復元する。MSRデバイス・権限とカーネル/ファームウェアを調べる。プログラムはmodprobeしない |
| CPU2 MSR monitor not ready | msr-monitor.logのエラーを読む。設定変更は開始されない |
| Background configuration changed | 他policyのgovernor/要求/Boost、またはglobal/オンラインpolicy構成が途中で変化した。競合する設定処理と実験専用時間を確認する |
| Delegated cycles counter did not advance | 有効な周波数測定ではない。helper→Pythonの直接execとFD4を確認する。外部timeout等を挟まない |
| STATIC_CHECK失敗、MSR_STATIC_CHECK成功 | static.csvのCPU時間割合・cycles・要求読み戻しを確認。PMUは多重化補正していないので、独立したカウンターの差を調べる |
| MSRの周波数が要求に追従しない | P-state要求と状態、Boost禁止、APERF/MPERFを区別する。sysfsの2800000だけで実周波数を判断しない |
| MSRのデータ不足・timestamp異常 | static.csvの30区間、monotonic_ns、monitor完了を確認。負荷区間外の行や復元後のラベルで代用しない |
| initial frequency did not settle / calibration timed out | 対象周波数を維持できない。DIAGNOSTICブロック、校正値、他policy設定を確認する。100試行や本測定を強行しない |
| invalid/overlapping calibration | 開始と目標の性能を区別できない、または校正分布が不適切。信頼区間の閾値を緩めず、負荷と制御条件を確認する |
| RETURN_FAILED | 開始周波数に戻る性能が得られない。最後のloop ticks、校正範囲、return_elapsed_usと復元前診断を読む |
| No samples passed the author filter | 採用0なので成功した分布ではない。全raw行が0なら実行ループですでに無効化されている。OPERATIONSの診断モードで理由を調べる |
| start_ci=100、return_limit=0 | 単発の復帰検出は通ったが直後の平均CIが不一致。OPERATIONSのv8校正比較・復帰後推移を行い、校正とbaselineの両方への回復を区別する |
| DIAGNOSTIC_REPORT_ERROR / state=failed | probe.csvの欠落・重複・計測区間・5ms cyclesとCPU時間、helper.logの完了/復元を確認する。欠けた診断をレイテンシや正常な定常周波数の証拠にしない |
| diagnostic_completeだがCI不一致 | 診断の収集完了と性能一致は別。diagnosis.txtの固定対照と復帰後オフセットを比較し、通常測定の閾値を広げない |
| reference_CI_matching=0だがbaseline_CI_matchingが後から増える | 性能が遷移直前へ戻っても校正に一致しない状態。校正平均・定常平均・生データの分布を確認し、全CI不一致を「性能が全く回復していない」と解釈しない |
| 校正生データの欠落・平均/SD/CI不整合 | 完了したv8診断ではない。calibration-samples.csvとprobe.csvを同じ実行の組で使う。手で補完・外れ値削除をしない |
| v9でno_samples / 終了コード2 | 100試行と復元は完了したが著者Notebook式の採用行が0。summaryとreason_maskのtarget/return不一致を比較する。成功した分布ではない |
| adapted sustained-return timeout | IQR到達後、平均IQR内＋校正CI一致が3回連続しなかった。trials.csvのguard_checks/guard_ci_failed/guard_mean_failedを確認する。継続確認の閾値を緩めて通さない |
| adapted control cycles/CPU-time/frequency gate failed | 独立5ms観測で実行時間・カウンター・要求追従が不適切。レイテンシ試行前に停止し復元する。probe.csvのcontrol-frequencyとhelper.logを確認 |
| ADAPTED_ANALYSIS_ERROR | 100試行、校正生データ、CI判定、raw/trace、継続判定や待機時間に不整合。条件を混ぜず、該当ディレクトリ全体を保存する。比較はここで停止する |
| BOOST_RESTORATION / HELPER_RESTORATIONが非0 | 通常利用へ戻す前に保存状態と現状を比較し、OPERATIONSの復旧手順を使う |
| --measureが成功した確認を拒否 | boot ID、ソース、ヘルパー、conditionsを比較。旧core-only実験や旧順序の確認では通らない |
| self-testのpthread_createエラー | 直後のcreation failureのPASSがあれば意図的な失敗経路。PASSがなければテスト失敗として調べる |

## 解釈上の注意

- 校正の区間が正で分離していても、各試行の到達・検証が通るとは限らない。校正は10,000個、各試行の検証は100個のサンプルの平均CIを使う。SDそのものを個々のループの許容範囲として使っているわけではない。
- rootの`child_status=0`は測定プロセスが正常終了したことを表す。全行無効なら解析は失敗であり、v6.1は`measurement-status.txt`にfailure_phase=analysisを残す。復元成功と測定成功を区別する。

- `scaling_cur_freq`や`cpuinfo_cur_freq`の値だけでは要求した低周波数の性能を保証しない。今回の独自カーネルでは、手動設定でも負荷中に要求P1・状態P0という観測があった。
- アイドル中にP2へ下がることと、CPU2負荷中に要求値へ追従しないことは分ける。判定対象は記録した定常負荷区間。
- 元がuserspace・Boostオフなら、復元後にも同じ要求ラベルが残る。v6のMSR判定は時刻で区切り、復元後のアイドル行を除外する。
- `cpuinfo_cur_freq`のPermission deniedは一般ユーザーの診断では起こり得る。ヘルパーから渡すFDの対象と、rootによる読み取り専用MSRモニターを確認する。
- 旧v5のmsr-monitor.log未作成grep警告、0cyclesの診断不具合はv5.1で修正済み。旧コードの問題と実機のP-state不追従を混同しない。詳細はCHANGELOG。

失敗時に共有する最小セットは、確認実験のhelper.log / static.csv / msr.csv / msr-check.txt / conditions.txt / identity.txt / before・afterのcpufreq.txt。V-Bに進んだ場合は該当方向のlog.txt / raw.txt / measurement-status.txtも含める。
