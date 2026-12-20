# 実行と復元の手順

Intel の `intel_cpufreq` を使う周波数要求遅延測定と 30 ms 周波数測定は [専用の実行・復元手順](INTEL-TRANSITIONS-ja.md) を参照してください。

対象：EPYC 9175F、CPU2、acpi-cpufreq、SMTをUEFIで無効にした構成。ヘルパーの先頭行は `ftalat-privsep-3-background` 。既存のv3ヘルパーが今回のビルドと一致すれば、v9での再インストールは不要。

## 1. 実験時間と初期状態

今回は全オンラインpolicyのgovernorと周波数要求、および全体Boostを変更する。サーバー全体の利用を調整し、他のCPUFreq操作・CPU hotplug・ドライバー変更を同時に行わない。プログラムによるサービス停止やBIOS変更はない。開始時の設定を「元の状態」として復元するため、手動で全コア2.8GHz・Boostオフにしてある場合は、その状態へ戻る。

カーネルとUEFIの設定は現在のまま比較する。初期global Boostは0でも1でもよい。global=0なのにactive policyのboostに1が混在する状態は、変更前に拒否する。既存のMSRデバイスが必要で、モジュールは自動ロードしない。

## 2. ソースの準備（設定変更なし）

[GIT-SERVER-ja.md](GIT-SERVER-ja.md) に従って取得・更新し、リポジトリのルートへ移動する。git、gcc、make、bash、python3、sha256sum、sudoが必要。不足するパッケージは管理者と調整して導入する。以下は実験ユーザーとして実行する。

```bash
sha256sum -c SHA256SUMS
bash run_ftalat.sh --self-test
# 初回、または導入済みヘルパーが現在のビルドと異なる場合だけ実行
bash run_ftalat.sh --install-helper
/usr/local/libexec/ftalat-cpufreq-helper --version
```

ビルド・テストは一般ユーザー、インストールだけsudoで行う。インストールは一般ユーザーがバイナリを読み、パイプ経由でsudo installへ渡すので、rootがNFSホームを直接読めない環境にも対応する。ヘルパーだけroot所有で `/usr/local/libexec/ftalat-cpufreq-helper` へ置く。プログラム全体に `sudo bash` を付けない。

`--self-test` は模擬データ・模擬APIのテストであり、CPUFreqやBoostを変更しない。開発用の `tests/privsep_root_test.sh` を共有サーバーで実行する必要はない。

### EPYCの共有ヘルパー更新

30 ms観測と遷移遅延測定の手順1では `bash run_ftalat.sh --amd-tools --install-helper` を一般ユーザーで実行する。このコマンドでは監督ヘルパーとTSC校正ツールだけをビルドする。ヘルパーの自己テスト成功後、ビルドしたヘルパーと既設版のバイト列を比較する。一致時は通知だけで終了する。更新時は他の実験が動いていない時間帯を確保する。未復元の `/run/vb-cpufreq-*.state` が残る場合や比較エラー時はインストールを中止する。

既設版の更新では旧版を表示された `build/helper-backup.XXXXXXXX/` に退避し、内容を照合する。表示された旧版のSHA256を管理者が別途保管する。その後、未設置時と同じくヘルパーだけを `sudo install` で導入し、所有者・権限・バイト列を再検査する。実験終了時のCPU設定の復元ではヘルパーは戻らない。

旧版へ戻す場合は、他の測定や未復元状態がないことを確認し、管理者が退避したバイナリのSHA256と別途保管した値を照合する。管理者が確認済みの旧版を `/usr/local/libexec/ftalat-cpufreq-helper` にroot所有・モード0755で再設置し、設置したファイルのSHA256を再確認する。測定を再開する場合はその版と対応するソースを使用し、手順1からやり直す。

## 3. 実行単位の保存先と定常確認

測定結果はソースの外へ保存する。以下はbashで実行し、このシェルのRESULTを後続のv9測定で使う。git statusに変更がある場合は内容を確認してから進む。

```bash
cd "$(git rev-parse --show-toplevel)"
git diff --exit-code HEAD --
git status --short
RUN=$(date +%Y%m%d-%H%M%S)-$(git rev-parse --short HEAD)
RESULT="${RESULTS_DIR:-$(dirname "$PWD")/results}/$RUN"
mkdir -p "$RESULT"
git rev-parse HEAD > "$RESULT/git-commit.txt"
git status --porcelain=v1 > "$RESULT/git-status.txt"
```

定常確認は全policyを変更する。

```bash
bash experiment_background_low.sh --check "$RESULT/check"
```

結果ディレクトリは未作成の名前を使う。プログラムは全policyの設定を保存し、他policyへの要求を1500000kHzに揃え、CPU2だけを2800000→1500000→2800000kHzへ切り替える。負荷はCPU2だけに掛ける。他コアの実周波数を連続測定する処理はなく、「1.5GHzに保つ」は要求値を保つ意味である。

各段階で約1秒負荷を掛けて待ち、その後約300msの負荷を10回実行する。負荷は合計約12秒、Python自身の時間制限は25秒。別プロセスがCPU2のMSRを20秒記録する。ビルド等を含む全所要時間の上限ではない。

完了後、次を確認する。

```bash
cat "$RESULT/check/helper.log"
cat "$RESULT/check/msr-check.txt"
cat "$RESULT/check/exit-status.txt"
```

以下がすべて必要。

```text
STATIC_CHECK pass=1; ...
MSR_STATIC_CHECK pass=1 reference_khz=4200000
BOOST_RESTORATION errors=0
HELPER_RESTORATION errors=0 child_status=0
```

さらに `exit-status.txt` が0であることを確認する。失敗ならV-Bへ進まない。判定窓を緩めて成功扱いにしない。 `before/cpufreq.txt` と `after/cpufreq.txt` は実験全体の前後の状態。スナップショットの「No CPU settings ...」という表示は読み取り処理の説明で、後続の負荷や設定変更を否定するものではない。

## 4. v9：復帰方式を比較する100試行パイロット

これは新しい校正と復帰処理を導入した適応版測定で、既存の著者版とは別に保存する。全体Boost禁止、他policyの1.5GHz要求、CPU2・RT0はこれまでと同じ。全サーバーの実験時間を確保し、他のCPUFreq操作・外部MSRモニターを止めておく。手順2の準備と手順3の定常確認を成功させた後に実行する。旧ソースの確認結果は使えない。

```bash
bash experiment_adapted.sh --compare "$RESULT/check" "$RESULT/comparison"
```

既定はiqr-stable、wait-5msの順で、それぞれforward（2.8→1.5GHz）、reverse（1.5→2.8GHz）を100試行ずつ、計400試行する。1方式だけなら `--compare` を `--iqr-stable` または `--wait-5ms` へ置き換え、新しい出力先を使う。各条件の測定子上限は120秒で、ビルドや全条件の合計時間の上限ではない。各条件で設定を作り直し、終了時に復元する。

各条件は従来型/新型校正と生データ保存、両周波数30ブロックの対照を行う。独立5ms cycles観測が進まない、CPU時間不足、推定周波数が要求±5%外なら、レイテンシ試行の開始前に失敗して復元する。対照のCI一致件数を無理に100%へ調整する処理はない。

確認するファイル：

```bash
cat "$RESULT/comparison/comparison-status.txt"
cat "$RESULT/comparison/comparison.csv"
cat "$RESULT/comparison/iqr-stable/forward/analysis.txt"
cat "$RESULT/comparison/iqr-stable/forward/summary.csv"
grep -E 'ADAPTED_|RESTORATION|ERROR' "$RESULT/comparison/iqr-stable/forward/helper.log"
```

各 `STRATEGY/DIRECTION/` に `raw.txt` 、 `trials.csv` 、 `probe.csv` 、 `calibration-samples.csv` 、 `summary.csv` 、 `converted.csv` 、2解釈の25µsヒストグラム、 `analysis-status.txt` 、 `measurement-status.txt` 、 `helper.log` 、終了後スナップショットを保存する。TSC校正・バイナリ・ソース・compiler・条件・実験全体前後のスナップショットはトップ階層にある。

全条件で完全な100試行と採用行、復元成功が確認できれば `state=complete` 。完了・復元は成功したが著者Notebook式の採用行が0なら、その条件は `state=no_samples` として次の比較条件へ進む。全体の終了コードは2とし、成功したレイテンシとは扱わない。子の失敗、到達/復帰不能、復元失敗、不正・欠損データは次の条件を開始せず `state=failed` で止まる。途中の結果があっても、完了した100試行の分布として扱わない。

共有する最小セットはトップ階層の `comparison-status.txt` 、 `comparison.csv` 、 `tsc.txt` 、各条件の `analysis.txt` 、 `summary.csv` 、 `trials.csv` と復元ログ。異常があれば該当条件の `probe.csv` 、 `calibration-samples.csv` も添付する。40,000行の校正生データは貼り付けずファイル添付にする。

## APERF/MPERFによる実効周波数応答（V-Bとは別実験）

**全CPUのpolicyとBoostを操作するため、サーバー全体を実験用に確保する。** 測定対象はCPU2、背景要求は1.5GHz、全体Boost禁止、RT0。既定は全16 CPUオンライン。SMT無効のEPYC 9175F、初期オンライン0-15、CPPC nominal_freq=4200MHzを確認する。外部MSRモニターは重ねない。

専用のftalat-hotplug-helperを使う。未導入、または実行時にヘルパーのバイト不一致が報告された場合は、本書の専用ヘルパー導入手順を実行する。

```bash
cd "$(git rev-parse --show-toplevel)"
git pull --ff-only
sha256sum -c SHA256SUMS
bash run_ftalat.sh --self-test
bash experiment_frequency_response.sh --check
```

--checkはビルドと一般ユーザーによるRDPRU読み取りだけで、sudo・周波数変更・オフライン化は行わない。CPUID未対応、CR4.TSD等による実行不可、カウンター停止では実験を開始しない。SIGILL時のcore dumpも抑止する。この版に外部MSR読み取りへの自動フォールバックはない。

全オンラインでの実行：

```bash
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
RESPONSE_OUT="${RESULTS_DIR:-$(dirname "$PWD")/results}/frequency-response-$(date +%Y%m%d-%H%M%S)-$(git rev-parse --short HEAD)"
bash experiment_frequency_response.sh --run "$RESPONSE_OUT"
```

固定順で1.5→1.5、2.8→2.8、2.8→1.5、1.5→2.8GHzを各20試行、計80試行する。最初の2条件でもsysfsへ同じ周波数を再要求する。V-Bの「書込みをしない固定対照」とは異なる。各条件で1.5/2.8GHzの固定周波数校正を行うため、以前のV-B用check結果は流用しない。

各試行では開始周波数を要求して100ms能動ウォームアップし、5ms相当の開始状態を記録。その後、目標要求前後を時刻記録し、要求終了後に約100µsごとの窓平均を50ms相当まで取得する。試行中のCSV出力・sysfs読戻しは避け、記録はメモリーに保持して終了時に出力する。実際の窓幅・読取り時間・スレッドCPU時間も保存し、遅延窓を解析で除外する。実験全体ではなく、各測定子に120秒の上限を設ける。

オフライン構成を比較する場合は新しい出力先と--topology bothを使う。全オンライン4条件の後にCPU0/CPU2だけの4条件、計160試行。--topology offlineなら後者だけを実行する。CPU1,3-15の停止・再オンライン化と復元の注意は次節と共通。

```bash
bash experiment_frequency_response.sh --plan --topology both
# サーバー全体を確保した状態で、新しい結果先を指定
bash experiment_frequency_response.sh --run NEW_RESPONSE_DIRECTORY --topology both
```

--window-usは25/50/100/250/500/1000（既定100）、--trialsは1～50（20）、--post-msは10～200（50）。総窓数は各条件100000以下に制限する。窓幅を変える比較は新しい結果先で行う。要求値と窓平均周波数の対応は固定校正で確認する。短い窓でゼロ増分や読取りコストの比率が増す場合、時間分解能が足りているとはみなさない。

```bash
cat "$RESPONSE_OUT/response-status.txt"
cat "$RESPONSE_OUT/response-summary.csv"
```

state=completeは全条件の取得・復元・解析が完了した意味。適合窓0件でも、正しく取得できた観測結果ならcompleteとなる。summaryのusable_trials、observed、not_observed_in_window、baseline_unusable、post_quality_unusableを併読する。読取り品質不足は「遷移未到達」と区別する。V-Bの採用数・no_samplesとは別の状態定義。

--tolerance-pct（既定2%）は各条件の固定校正中央値に対する帯域、--hold-us（既定1000µs）はその帯域内の窓が連続したと確認する期間。これらは工学的な判定条件で、論文のCIやハードウェア整定保証ではない。summaryのfirst_window_end_usは最初の適合窓の終了、sustained_confirmation_usは連続適合を確認できた終了時刻であり、継続適合開始時刻とは異なる。時刻の基準はsysfs要求処理から戻った時点。要求前基準と要求処理時間も試行CSVへ残す。

共有するファイルは全体のresponse-status.txt・response-summary.csvと、各NN-TOPOLOGY-START-to-TARGET/のresponse-trials.csv・calibration.json・quality.json・helper.log。詳細が必要ならwaveform.csvと生のwindows.csvも添付する。全体に実行条件・boot/source/helper/binaryのハッシュ・コミット・コンパイラー・元のコア/L3構成を保存し、各条件前後に温度とCPU活動量を記録する。温度一定化や測定中の全コア周波数観測は行わない。

実機のRDPRU利用可否・更新粒度・遷移波形は未検証。窓平均が帯域に入るまでの応答時間を測る別実験であり、PLL lockや瞬間クロック、電圧遷移を直接測らない。負荷・読取り命令・判定がV-Bと異なるため、両者の差をそのままハードウェア内部遅延と断定しない。子・校正・復元・解析の失敗では後続条件を停止し、ログを保存する。復旧は既存の専用ヘルパーの手順を使う。

## 非対象CPUのC2利用による実効周波数応答の比較

サーバー全体の実験時間を確保する。全16 CPUをオンラインに保ち、CPU2で測定し、CPU0を制御用として残す。CPU1・3〜15で、C2を許可する条件と禁止して浅いアイドルを使う条件を比較する。既存のACPI CPUIdle経路を使い、C2より後に列挙される深い状態は両条件で無効化する。割込みや実行可能なタスクがある間は各CPUが起床する。設定はハードウェアの連続C2滞在を強制するものではない。 [Linux CPUIdle](https://docs.kernel.org/admin-guide/pm/cpuidle.html)

更新後に専用ヘルパーを再インストールする。

```bash
cd "$(git rev-parse --show-toplevel)"
git pull --ff-only
sha256sum -c SHA256SUMS
bash build_offline_probe.sh --install-helper
bash experiment_frequency_response.sh --check
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
C2_OUT="${RESULTS_DIR:-$(dirname "$PWD")/results}/c2-1500-$(date +%Y%m%d-%H%M%S)"
bash experiment_frequency_response.sh --run "$C2_OUT" --background-idle compare
```

compareは浅い条件の4ケース、C2許可条件の4ケースを順に実行する。compare-reverseは逆順、c2またはshallowは指定条件だけ。既定の非対象周波数要求は1.5GHz。2.8GHzも調べるときは、新しい結果先で--background-khz 2800000を指定する。高背景でCPU2の固定校正が成立しない場合は、helper.logとwindows.csvを保存する。到達時間の比較には両条件の固定校正が必要。

測定子の開始前と終了後に、ヘルパーがCPU1・3〜15へ順に移動して各CPUを起床させ、そのCPU上でCPUIdle統計を読む。こうして切替前から続いていた滞在を開始時に精算し、末尾の滞在も終了時に記録する。idle-deltas.csvにはCPUごとの観測時間・差分・記録時間割合を保存する。観測区間には校正と試行間の期間も含む。

idle-evidence.jsonとresponse-summary.csvのidle_evidence_okは、浅い条件で全CPUのC2増分がゼロ、またはC2許可条件で全14 CPUにC2記録時間の増分があり、C2記録時間が各CPUの観測時間を超えていない場合に1となる（時刻の丸めに1µsの余裕を設ける）。1でも連続滞在を示すものではないため、CPUごとの記録時間割合も確認する。0の条件は応答値を保存し、C2利用の比較には採用しない。

ヘルパーは元のdisable値と周波数設定を保存し、測定終了・中断時に復元する。IDLE_RESTORATION、BOOST_RESTORATION、HELPER_RESTORATIONのerrors=0を確認する。ヘルパー自身が強制終了した場合は、実験プロセスが終了したことを確認してから、ログのPIDで `sudo /usr/local/libexec/ftalat-hotplug-helper --recover PID` を実行する。CPUIdleを含む復旧状態はVBSTATE4。

## CPU0・CPU2だけを残す対照

**14 CPUをOSからオフライン化する。サーバー全体を実験用に確保し、他のジョブを終了・退避した状態で実行する。** CPU2を測定用、CPU0をOS・監督用として残す。CPU0へのOS処理やCPU2への割込みの影響は完全には排除できない。全コア同時変更より先に、非対象コアの活動を減らす対照として行う。

対象はSMT無効のEPYC 9175F、初期オンラインCPUが0-15、各CPUが独立したacpi-cpufreq policyを持つ構成。CPUを手動でオフライン化してから開始しない。CPU0/CPU2への実行許可も必要。ユーザー側と専用ヘルパーが事前条件を検証する。

準備（一般ユーザー）：

```bash
cd "$(git rev-parse --show-toplevel)"
git pull --ff-only
sha256sum -c SHA256SUMS
bash run_ftalat.sh --self-test
bash build_offline_probe.sh --install-helper
/usr/local/libexec/ftalat-hotplug-helper --version
```

専用ヘルパーの先頭行はftalat-hotplug-1。新たに/usr/local/libexec/ftalat-hotplug-helperだけをroot所有で配置する。NFSホームは一般ユーザーが読み、パイプ経由で配置する。既存の通常ヘルパーとは別のバイナリ。通常入口のヘルパー一致検査が失敗する場合は従来どおりrun_ftalat.sh --install-helperで通常ヘルパーも更新する。

実行順だけの表示はCPU設定を変更しない。

```bash
bash experiment_offline_contrast.sh --plan
```

実験の実行：

```bash
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
OFFLINE_OUT="${RESULTS_DIR:-$(dirname "$PWD")/results}/offline-$(date +%Y%m%d-%H%M%S)-$(git rev-parse --short HEAD)"
bash experiment_offline_contrast.sh --run "$OFFLINE_OUT"
```

既定はwait-5msで、全オンライン固定対照→2 CPU固定対照→全オンライン遷移→2 CPU遷移の4条件を各100試行、計400試行。--offline-firstで各モード内のオンライン/オフライン順を逆転できる。iqr-stableを比較する場合は--strategy iqr-stableと新しい結果先を使う。測定子の上限は各条件120秒で、ビルド等を含む全体の時間上限ではない。

各条件の準備・校正ではCPU2を1.5/2.8GHzへ変更し、固定周波数対照と5ms cycles/CPU時間の追従検査を行う。 **fixed-pathの計測対象100試行では2.8GHzを維持し、目標要求と復帰要求の書込みを抑止する。** 検出・検証・待機はtransitionと同じrun_pilot関数を通る。fixed-pathの時刻差は検出経路の診断値であり、周波数遷移遅延として扱わない。transitionではCPU2だけ1.5→2.8→1.5GHzを往復させる。非対象policyへの要求は両構成で1.5GHz。

オフライン条件では、元の全16 policy・Boostを保存し、Boost禁止と周波数要求を設定してからCPU1,3-15をオフラインにする。計測中は構成を変更せず、子の終了後に再オンライン→保存したpolicy設定→Boostの順で復元する。再オンラインで初期化された非対象policyの上下限も保存値へ戻す。測定目的で上下限を広げる処理はない。既存v9入口のmin/max操作は変えない。

```bash
cat "$OFFLINE_OUT/contrast-status.txt"
cat "$OFFLINE_OUT/contrast-summary.csv"
```

各NN-MODE-TOPOLOGY/にhelper.log、analysis.txt、summary.csv、probe.csv、trials.csv、calibration-samples.csv、raw.txt、TSC校正、前後のcontext.jsonlを保存する。全体にコミットID・元のL3共有関係を含むtopology.json・ソース/バイナリのハッシュ・コンパイラーを保存する。summaryのmetricとdiagnostic_onlyで固定対照と遷移を区別する。個別の固定対照を読む際もmode/fixed_path_v1とanalysis.txtを確認する。

採用0件でも100試行と復元が完了した条件は保存して後続へ進み、全体はno_samples・終了コード2。子の異常、校正・追従検査・解析の失敗、オンライン復元失敗では後続条件へ進まない。HOTPLUG_RESTORATION、BOOST_RESTORATION、HELPER_RESTORATIONのerrors=0と、/sys/devices/system/cpu/onlineが0-15へ戻ったことを確認する。

Ctrl+C・TERM・呼出元消失では専用ヘルパーが子を停止して復元する。ヘルパー自身のSIGKILL等ではCPUがオフラインのまま残り得る。実験プロセスが停止したことを確認し、ログに記載された実際のPIDで専用ヘルパーを使って復旧する。

```bash
sudo /usr/local/libexec/ftalat-hotplug-helper --recover PID
```

VBSTATE3の復旧は専用ヘルパーで行う。通常v3ヘルパーへ渡さない。再オンライン等に失敗した場合は復旧ファイルを残し、成功扱いにしない。/runは再起動で消えるため、電源断・再起動後は実際のオンライン構成と設定を確認する。未完了の実験中に手動hotplugや別の周波数操作を重ねない。両ヘルパーは同じ排他ロックを使う。

オフライン化は物理的な切離しではなく、残ったCPUへのタスク・割込み移動や温度変化も起こり得る。結果が改善しても、非対象コアの特定の内部制御アルゴリズムと断定しない。今回は温度一定化やIRQの自動再配置は行わない。実機のオフライン動作は未検証で、模擬テスト結果とは区別する。

## 非対象コア要求への依存性比較

計測器を大きく変更する前の対照実験。手順1・2の実験時間確保、checksum/self-test、必要なヘルパー導入を済ませてから、一般ユーザーで実行する。通常ヘルパーv3では従来のCPUFreq操作を維持する。全オンラインpolicyとBoostを操作する。

```bash
cd "$(git rev-parse --show-toplevel)"
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
DEPENDENCY="${RESULTS_DIR:-$(dirname "$PWD")/results}/dependency-$(date +%Y%m%d-%H%M%S)-$(git rev-parse --short HEAD)"
bash experiment_background_dependency.sh --run "$DEPENDENCY"
```

非対象policyへの要求をA=1.5GHz、B=2.8GHzとして、既定はA→B→B→Aの4ブロック。逆順の独立実験は `--run NEW_DIRECTORY --order baab` を使う。各ブロックで専用の定常確認（CPU2の2.8→1.5→2.8GHz）と、v9の2方式×2方向×100試行を実行する。合計1600試行に加えて校正・固定対照・4回の定常確認がある。測定子の上限120秒は各条件についての値で、実験全体の上限ではない。

周波数を往復させる対象はCPU2だけ。他policyは全てuserspace、指定周波数要求、Boost禁止に揃える。各条件終了時には既存ヘルパーが元の設定へ復元する。計時・検出・校正・採否・復帰方式はv9と同じ。境界の温度取得は測定子が終了した後または開始前に行い、継続MSRモニターや追加負荷を測定へ重ねない。

```bash
cat "$DEPENDENCY/dependency-status.txt"
cat "$DEPENDENCY/dependency-summary.csv"
```

`block-NN-bg-KHZ/` ごとにcheck/とcomparison/を保存する。check条件と測定条件は背景要求値まで一致する必要があり、他背景のcheckは流用できない。ソース更新・再起動を含め、異なるソース/boot/helperのブロックは集計時に拒否する。

`dependency-summary.csv` はブロック・背景要求・方式・方向・フィルター別の48行。採用数、最小/平均/最大us、目標/復帰CI不一致数を併記する。異なるブロックの校正や方式を混ぜて平均を取らず、まず同じ方式・方向・フィルターの行同士を比較する。

採用0件でも100試行と全条件の復元が正常なら残りのブロックを実行し、全体はno_samples・終了コード2とする。定常確認失敗・測定子異常・復元失敗では後続ブロックへ進まずfailedとなる。定常確認に失敗した背景条件自体も調査結果として保存し、判定を緩めて遅延測定へ進まない。残る背景を単独で確認したい場合は、別の結果先で次を実行できる。

```bash
bash experiment_background_low.sh --background-khz 2800000 --check NEW_CHECK_DIRECTORY
# 上が成功した場合だけ実行
bash experiment_adapted.sh --background-khz 2800000 --compare NEW_CHECK_DIRECTORY NEW_COMPARISON_DIRECTORY
```

既定背景は1500000kHz。選択できる値は1500000と2800000だけで、ヘルパーは各policyの既存表・上下限も検証する。通常のv8診断入口は背景1.5GHzのままなので、高背景checkを流用しない。

各ブロックのcontext.jsonlはcheck/比較の前後で得たhwmon温度・ラベル・chip名・/proc/stat・時刻を保存する。温度センサーが読めなければnull/空配列で記録する。全コアの実周波数、C-state滞在率、測定中の温度一定を保証するデータではない。追加の熱ウォームアップや活動度制御はなく、既存v9のウォームアップを維持する。温度差・背景活動量の違いが大きければ要求値単独の因果効果と断定しない。

完了した結果の集計だけを作り直す場合（CPU設定変更なし）：

```bash
bash experiment_background_dependency.sh --report "$DEPENDENCY"
```

新しい生データが欠落・不整合ならreportは失敗する。途中終了の出力を完成した依存性比較として扱わない。summaryの原データに対する完全な検証は、各条件で既存analyze_adapted.pyが行う。

## 5. 別の目的で使う測定・診断

以下はv9とは別の結果先で実行する。例のpilot-*は各コマンド用の未作成の名前に読み替え、可能なら手順3のRESULT配下へ保存する。各目的のcheckが失敗したら後段を実行しない。

### v8：校正・復帰性能診断

現在の全試行棄却を調べる場合、通常V-Bを繰り返す前に次を実行する。旧版の確認結果はソース整合性が異なるので使用できない。新しい未作成の結果名を使う。全サーバーの実験時間を確保し、外部のMSRモニターは終了しておく。

```bash
bash experiment_background_low.sh --check pilot-background-low-check-v8
# 上が成功した場合のみ実行
bash experiment_settling.sh --run \
  pilot-background-low-check-v8 pilot-settling-v8
```

`--run` はCPU2の両周波数で固定周波数の対照を実行し、その後2.8→1.5→2.8GHzの診断を10回行う。他policyへの要求は1.5GHz、全体Boostオフ、RT0のまま。CPU2の要求だけが各段階で変わる。全コアを一斉に往復させる実験ではない。測定子の上限は120秒。ビルド・TSC校正・スナップショットを含む全所要時間の上限ではない。

個別に行う場合は `--run` を `--control` または `--settling` へ置き換え、それぞれ新しい出力先を使う。どのモードでも、最初に従来型の起動直後校正と、200msウォームアップ後に共通採取処理を使う校正を両周波数で行う。後者を以後の診断基準とする。固定対照は各周波数200msウォームアップ後に100サンプル×30ブロックを測る。復帰診断は初回検出直後と100/500/1000/5000/10000µs以降のブロックを記録する。各ブロックを計測しているため、指定オフセットより遅れることがある。実際の時刻はCSVに残る。

完了後に確認するファイル：

```bash
cat pilot-settling-v8/diagnostic-status.txt
cat pilot-settling-v8/diagnosis.txt
grep -E 'PROBE_|RESTORATION|ERROR' pilot-settling-v8/helper.log
```

`state=diagnostic_complete` 、 `latency_validated=0` 、両復元エラー0が必要。CI不一致でも、原因調査データを収集し終えれば診断は完了する。CI不一致を正常な遷移と認める意味ではなく、通常V-Bを自動起動する処理もない。カウンター不正、未完了データ、実行失敗、復元失敗は非0終了し、 `state=failed` になる。

要約の `REFERENCE` で起動直後と共通採取校正の平均を、 `CONTROL` で両基準との一致と実際のブロック平均を比較する。 `RETURN` は `reference_CI_matching` と `baseline_CI_matching` の両方を読む。前者が0でも、後者と平均値が回復することがある。CIの重なりは大きなSDで起きる場合があるので、 `CONTROL_MATCH_SD` や校正生データも確認する。独立5ms cycles観測でも周波数が要求に届かないなら、周波数制御や他コア条件の比較へ進む。いずれも物理原因を断定せず、判定範囲を広げて通常V-Bを強行しない。

共有するファイルは `probe.csv` 、 `calibration-samples.csv` 、 `diagnosis.txt` 、 `helper.log` 、 `tsc.txt` 、 `probe-settings.txt` 、 `diagnostic-status.txt` 、 `before/cpufreq.txt` 、 `after/cpufreq.txt` 。校正生データは4組で40,000行あるため、チャットにはファイルとして添付する。 `compiler.txt` 、バイナリSHA、可能なら逆アセンブルも自動保存する。

保存済みデータの再解析は設定を変更しない。v8では `python3 -I -B summarize_settling.py RESULTS/probe.csv RESULTS/calibration-samples.csv` 、v7では `python3 -I -B summarize_settling.py RESULTS/probe.csv` を使う。 `RESULTS` は実際の結果ディレクトリへ読み替える。

### 著者版移植のV-Bパイロット（成功した確認結果が必要）

```bash
bash experiment_background_low.sh --measure \
  "$RESULT/check" "$RESULT/author-vb"
```

同じboot ID、カーネル、ヘルパー、ソース一式、実験条件で成功した確認だけを受け付ける。旧v5のCPU2だけを設定した確認や、手動で全コア2.8GHzにしたCSVは、この前提を満たさない。コード更新・再起動後は手順3からやり直す。

forwardで2.8→1.5GHz、reverseで1.5→2.8GHzを各100試行する。RT優先度0、ランダム待機[0,10000)us、測定子の上限は各方向120秒。片方が失敗したら、後続方向を開始しない。各方向の開始時に全policyを実験条件へ設定し、終了時に復元する。連続MSRモニターは起動しない。他端末で動かしているMSRモニターも終了してから実行する。

結果は `forward/2800000-to-1500000/` と `reverse/1500000-to-2800000/` 。各 `log.txt` で両復元成功、 `measurement-status.txt` で `state=complete` 、 `summary.csv` で採用数を確認する。100は試行数で、有効な100サンプルを保証しない。

### 著者版移植の試行別診断

raw.txtの全行が0でも、校正の失敗とは限らない。著者ループ内で無効判定された行も0になる。通常版は試行ごとの理由を残さないため、v6.1の診断モードを使う。

手順2の準備を済ませ、現在のソースで新しい名前の確認を取り直す。旧ソースの確認結果は使わない。

```bash
bash experiment_background_low.sh --check pilot-background-low-check-v61
bash experiment_background_low.sh --diagnose \
  pilot-background-low-check-v61 pilot-background-low-diagnostic-v61
```

確認が失敗した場合は後段を実行しない。診断は同じBoost・他policy・RT0条件でforwardを100試行だけ行い、 `forward/2800000-to-1500000/trial-diagnostics.csv` とlog.txtの `TRIAL_SUMMARY` を保存する。無効のままなら、これまでどおり非0終了する。診断CSVが生成されることと、成功した遷移時間分布が得られることは別である。

データはメモリーに保存し、全試行後（または復帰不能で停止するとき）にまとめて出力する。検出・検証の条件、待機時間、スケジューリングは変えない。通常の `--measure` ではこの記録処理をビルド時に無効化する。診断ビルドによる命令配置・後続試行への微小な影響までゼロとは保証できないため、診断値と通常測定の値は混ぜない。

### Intelの校正前ウォームアップ比較

`--calibration-warmup-us N` は各周波数の校正で `waitCurFreq()` が戻った直後に、著者の測定ループを指定時間だけ回す。単位はµs、既定は0、範囲は0～1000000。ウォームアップの値は校正に含めず、その後の連続10,000サンプルを従来の式で集計する。本試行の計時、100サンプルの検証、試行間のランダム待機は従来どおり。

`Xeon Gold 6326` のCPU2で、実験枠内に背景1.5 GHz要求、RT0、下降100試行を比較する。例では各条件を3回ずつ、順序を変えて実行する。既存の通常ヘルパーがビルドと一致している場合、再設置は不要。

```bash
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
python3 -I -B cpu_identity.py gold6326 2 || exit 1
OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/gold6326-cal-warmup.XXXXXX")
printf 'Run=%s\n' "${OUT##*/}"
git rev-parse HEAD > "$OUT/git-commit.txt"
i=0
for us in 0 5000 20000 5000 20000 0 20000 0 5000; do
  i=$((i+1))
  dir="$OUT/run-$(printf '%02d' "$i")-${us}us"
  pair="$dir/2800000-to-1500000"
  rc=0
  bash ./run_ftalat.sh --run --cpu 2 \
    --from-khz 2800000 --to-khz 1500000 \
    --scope all --background-khz 1500000 --rt-priority 0 \
    --samples 100 --wall-seconds 120 --min-wait-us 0 --max-wait-us 10000 \
    --calibration-warmup-us "$us" --calibration-samples --trial-diagnostics \
    --out "$dir" || rc=$?
  printf 'warmup_us=%s exit=%s\n' "$us" "$rc"
  after="$dir/after"
  if ((rc != 0)); then
    grep -Fx "failure_phase=analysis" "$pair/measurement-status.txt" || break
    after="$dir/after-analysis-failure"
  fi
  grep -Fx 'HELPER_RESTORATION errors=0 child_status=0' "$pair/log.txt" || break
  diff -u "$dir/before/cpufreq.txt" "$after/cpufreq.txt" || break
  grep -E '^CALIBRATION |^TRIAL_SUMMARY ' "$pair/log.txt"
  head -n 7 "$pair/raw.txt"
done
```

採用0件による解析失敗でも、子プロセスと復元が正常なら比較を続ける。その他の失敗では停止する。各条件の `calibration-samples.csv` は目標側・開始側各10,000行の取得順データ（ `sample_index` は0始まり）。失敗時は取得済みの分だけ残る場合がある。 `trial-diagnostics.csv` と突き合わせ、校正の冒頭と後半の分布、校正信頼区間、到達後のブロック平均、棄却数を比較する。採用率が安定した条件では `summary.csv` と `converted.csv` で遅延分布も確認する。ウォームアップありの結果には校正手順の変更を明記する。

### Xeon Gold 6326の固定1.5 GHz対照

背景1.5 GHz要求、CPU2、RT0で、測定側も1.5 GHzを一度だけ要求する。
`--from-khz 2800000` は既存ヘルパーと共通の入力検査用で、2.8 GHzを要求する処理には使わない。
周波数確認後に校正10,000サンプルと検証100サンプル×100ブロックを連続取得し、著者版と同じ平均・標準偏差・CI重なりで比較する。
`--fixed-timestamps` は既存のループが戻った直後にTSCを追加で読み取る。時刻採取の影響を判断するため、時刻あり・なしを両方実施する。

```bash
cd "$(git rev-parse --show-toplevel)"
git pull --ff-only
bash ./run_ftalat.sh --self-test
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
python3 -I -B cpu_identity.py gold6326 2 || exit 1
OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/gold6326-fixed1500.XXXXXX")
printf 'Run=%s\n' "${OUT##*/}"
git rev-parse HEAD > "$OUT/git-commit.txt"

i=0
for timing in off on on off off on; do
  i=$((i+1))
  extra=()
  if [[ "$timing" == on ]]; then extra+=(--fixed-timestamps); fi
  dir="$OUT/run-$(printf '%02d' "$i")-$timing"
  pair="$dir/2800000-to-1500000"
  bash ./run_ftalat.sh --run --fixed-control "${extra[@]}" \
    --cpu 2 --from-khz 2800000 --to-khz 1500000 \
    --scope all --background-khz 1500000 --rt-priority 0 \
    --samples 100 --calibration-warmup-us 0 --wall-seconds 120 \
    --out "$dir" || break
  grep -Fx 'state=diagnostic_complete' "$pair/diagnostic-status.txt" || break
  grep -Fx 'HELPER_RESTORATION errors=0 child_status=0' "$pair/log.txt" || break
  diff -u "$dir/before/cpufreq.txt" "$dir/after/cpufreq.txt" || break
  grep '^FIXED_CONTROL ' "$pair/log.txt"
done
```

全ポリシーに影響するため、承認済みの実験枠で行う。通常ヘルパーのソースは変えていないので、既存のバイナリが一致すれば再設置は不要。
各回の `fixed-reference.csv` に校正CIと採取区間全体のサイクル／スレッドCPU時間、 `fixed-blocks.csv` に検証ブロックのCIと重なり、 `fixed-samples.csv` に両段階の生値を保存する。
時刻ありでは大きな値の行間で `tsc_after` の差を取り、 `tsc.txt` の `tsc_ticks_per_us` で割って間隔をµsに換算する。ブロックの重なりが0件でも診断は完了であり、遷移遅延は出力しない。

### Xeon Gold 6326で著者式と中央値方式を同じ遷移試行で比較

`--compare-median` は2〜100,000試行に対応する。計時、周波数要求、最初の到達検出、復帰待ちを共通にし、到達後と復帰後に取得した各100サンプルから試行終了後に採否を比較する。測定中はΔTSCを原則16ビットで保持し、65,535 ticksを超える値を含むブロックは元の精度で保存する。測定後に各ブロックの中央2値を求め、両ブロックの中央2値、時刻差、著者判定の棄却理由を1試行1行で記録する。詳細な試行診断CSVは先頭256件で、比較CSVと判定別集計は全件を対象とする。

各周波数の校正10,000サンプルから連続100サンプル単位の中央値を100個取り、昇順の2番目と99番目を採否範囲とする。到達後・復帰後の両中央値がそれぞれの範囲に入れば中央値方式で有効。到達・復帰の試行上限は共通。復帰不能の試行で子が停止した場合は通常と同じく失敗として扱う。

```bash
cd "$(git rev-parse --show-toplevel)"
git pull --ff-only
bash ./run_ftalat.sh --self-test
mkdir -p "${RESULTS_DIR:-$(dirname "$PWD")/results}"
python3 -I -B cpu_identity.py gold6326 2 || exit 1
OUT=$(mktemp -d "${RESULTS_DIR:-$(dirname "$PWD")/results}/gold6326-median-pilot.XXXXXX")
git rev-parse HEAD > "$OUT/git-commit.txt"
printf 'Run=%s\n' "${OUT##*/}"

for start in 2800000 1500000; do
  if [[ "$start" == 2800000 ]]; then to=1500000; else to=2800000; fi
  dir="$OUT/${start}-to-${to}"
  pair="$dir/${start}-to-${to}"
  bash ./run_ftalat.sh --run --compare-median --cpu 2 \
    --from-khz "$start" --to-khz "$to" --scope all --background-khz 1500000 \
    --rt-priority 0 --samples 100 --wall-seconds 120 \
    --calibration-warmup-us 0 --min-wait-us 0 --max-wait-us 10000 --out "$dir" || break
  grep -Fx 'state=comparison_complete' "$pair/comparison-status.txt" || break
  grep -Fx 'HELPER_RESTORATION errors=0 child_status=0' "$pair/log.txt" || break
  diff -u "$dir/before/cpufreq.txt" "$dir/after/cpufreq.txt" || break
  cat "$pair/median-reference.csv" "$pair/median-summary.csv"
done
```

全ポリシーを変更できる実験枠で行う。既存の通常ヘルパーと再ビルドしたバイナリが一致すれば再設置は不要。
`median-comparison.csv` には試行別の候補時間、両方式の採否、各方式へ著者版の後続試行フィルターを適用した結果を保存する。 `median-summary.csv` の `both` と `median_only` は後続試行フィルター前の分類。後続試行フィルター同士を比べる場合は双方の `shift_minus_1` 行を使う。いずれかの方式が全件棄却でも対照診断として完了する。比較の採用数はそのまま本測定成功の判定に使わない。

10万試行を選ぶ場合は `--samples 100000 --wall-seconds 3600` を指定する。共有サーバーでの本測定に使う前に、同じCPU、周波数、RT優先度、試行数の通常実行と比較し、追加記録による遅延分布や長遅延の変化を確認する。

## 6. 復元・中止・障害

一般ユーザーの診断・測定が終了すると、ヘルパーが変更した全policyのgovernorと、元がuserspaceなら要求周波数を復元し、globalと各policyのBoostを戻す。初期Boost=0なら一時的にも1へ戻さない。通常ヘルパーは元の周波数上下限を変更しない。専用hotplugヘルパーは再オンラインで初期化された非対象policyの上下限も保存値に戻す。非userspace governorにおける無効なキャッシュ要求値まで元の数値へ戻すことはせず、そのgovernorを復元する。

Ctrl+Cによる中止では、rootヘルパーが子を停止してから復元する。子の失敗・SIGKILL、呼び出し元の消失、ヘルパーへのINT/TERM/HUPでも同じ復元処理を行う。

ヘルパー自身のSIGKILL・電源断・OS停止では自動復元を保証できない。ヘルパーSIGKILL時には子を停止し、root所有の `/run/vb-cpufreq-PID.state` を残す。実験プロセスが停止していることを確認して、ログに記載された実際のPIDで復旧する。

```bash
sudo /usr/local/libexec/ftalat-cpufreq-helper --recover PID
```

復旧は通常実験ではv3ヘルパーで行う。旧VBSTATE1/2形式も読める。オフライン対照のVBSTATE3は専用ftalat-hotplug-helperで復旧する。復旧PIDがまだ存在する、boot IDが異なる、保存値が不正な場合は拒否する。オンラインCPU構成が変わった場合はBoost自動復元を拒否し、状態ファイルを残す。 `/run` は再起動で消えるため、再起動後は実際の設定を確認する。

同じヘルパーの実験は排他ロックで競合を防ぐが、管理者による直接のsysfs/cpupower操作は防げない。復元エラーがあれば次の実験や通常利用へ進まず、保存状態と現在値を比較する。

## Intelの800 MHz要求を固定負荷で診断する

`experiment_intel_static.py` はXeon E-2136のCPU2で、3300→800→1000→1200→1500→3300 MHzを各段階の固定要求として調べる。背景の全active policyは800 MHz要求、測定スレッドはFIFO99。SMT相方も背景policyに含む。各段階は既存の通常ヘルパーが設定を保存・復元する。全サーバーの実験時間を確保し、他の測定を終了してから実行する。Turbo/HWP/RT帯域制限は事前の値を使い、Boost用のAMD MSRにはアクセスしない。

```bash
bash run_ftalat.sh --install-helper
python3 experiment_intel_static.py --check --turbostat /usr/sbin/turbostat
STATIC_OUT="${RESULTS_DIR:-$(dirname "$PWD")/results}/intel-static-$(date +%Y%m%d-%H%M%S)"
python3 experiment_intel_static.py --run "$STATIC_OUT" --turbostat /usr/sbin/turbostat
```

`--turbostat` には実機の絶対パスを指定する。 `command -v turbostat` や `/usr/lib/linux-tools/$(uname -r)/turbostat` を確認する。起動用ラッパーが警告を出す環境では対応する実体のパスを使う。 `--check` は一般ユーザーでのビルド・設定と実行ファイルの存在確認。カウンターへの実アクセスは `--run` で確認する。turbostatのアクセスに失敗するとログを残して停止する。

2秒間、著者と同じ `patched/loop.h` の命令列で能動ウォームアップし、その後500 ms窓を20個記録する。各窓の先頭1000回のΔTSCをすべて `tsc-samples.csv` に保存する。残りの時間も同じ命令列を実行し、窓全体のcycles、スレッドCPU時間、経過時間を測る。ファイル出力と分位数の計算は窓外で行う。各段階の上限は30秒。

固定要求が始まりウォームアップが終わった後、別プロセスのturbostatをCPU0に置き、CPU2のBusy%、Bzy_MHz、Avg_MHzを1秒間隔で6回保存する。turbostatはCPU2へのカウンター読取り等で観測負荷を与え得るため、この実験は定常動作の診断に使う。既存のFTaLaT校正とは採取条件が異なり、到達判定とCIによる採否は適用しない。長いΔTSC・CPU実行中断を含む窓も保存する。

各段階の `windows.csv` はcycles/経過時間とcycles/スレッドCPU時間をkHzで出力する。 `tsc_mean/median/q1/q3/min/max` はTSC ticks。medianは中央2点の平均、q1/q3はソート後の250番目/750番目の値。 `turbostat.txt` ではCPU番号2の行の `Bzy_MHz` を使い、システム集計行の `-` と区別する。 `monitor-interval.txt` はモニター起動・終了のMONOTONIC_RAW時刻を記録する。

`static-status.txt` の `diagnostic_complete` は全6段階の採取・復元完了を示す。要求と実効周波数の一致を合格条件にしていないため、800 MHz要求で約1200 MHzでも診断を完了できる。 `summary.csv` と各段階の `turbostat.txt` 、 `helper.log` 、 `windows.csv` を照合して判断する。復元未確認または途中失敗では後続段階を開始しない。Intel実機での動作は利用者の実行結果で確認する。

## 100 MHz刻みの仮説を検証する

[EPYC 9175F向けの追加実験](EPYC9175F-GRID-ja.md) では、固定対照と20 ms時系列を同じ命令列で採取する。 `--grid-latency` で初回到達、連続確認、後続検証を分けて保存する。従来のV-Bの採用条件は変えない。

## V-Bの自動作図

通常の遅延測定（ `run_ftalat.sh --run` ）、適応版（ `experiment_adapted.sh` ）、オンライン・オフライン比較の遷移条件では、最後に条件ごとのディレクトリへ `latency.svg` と `latency.png` を保存する。固定対照と部分取得の結果は対象外。 [AMDの遷移遅延測定](EPYC-LATENCY-ja.md) では方向別に `grid-latency` と `grid-histogram` を保存する。 [AMDの30 ms観測](EPYC-30MS-ja.md) は各方向で実行時間・推定周波数・ΔTSC中央値・外れ値除去後のΔTSC平均と、取得できた場合はCPU電源電圧を別図で保存する。 [周波数差と遅延の比較](EPYC9175F-SWEEP-ja.md) では校正から推定した周波数も描く。

- 実験前に一般ユーザーで `bash plot_results.sh --check` を実行する。PATHまたは `~/.local/bin/uv` のuvが、Python 3用のMatplotlib（3.7以上4未満）とNumPy（1.24以上3未満）を用意する。初回はパッケージ取得のためネットワークが必要。バージョンを表示し、画面を使わずにSVG・PNGを試し描きする。自己テストにも同じ環境を使う。
- NumPyでヒストグラムと時系列の中央値を集計し、Matplotlibで描画する。測定後の自動作図はuvのキャッシュをオフラインで使う。ネットワークを使えない環境では、事前に同じユーザー、Python、uvキャッシュで準備し、 `bash plot_results.sh --offline --check` を確認してから `export UV_OFFLINE=1` を設定する。
- `grid-histogram` は遅延0からの25 µs固定階級を使う。階級は左端を含み右端を含まない。 `difference-latency` は周波数差と遅延の関係を示す。どちらも横軸と縦軸の最小値は0。回帰直線の切片は固定しない。
- `latency.png` と `latency.svg` の横軸は書き込み後の検出遅延 short_us、縦軸は採用試行数。著者のshift(−1)フィルター（converted.csvのauthor_filter）を表示し、median-comparison.csvがあればauthor_shift_minus_1とmedian_shift_minus_1を並べる。ヒストグラムは左端を含み右端を含まない。幅は25 µsを基本に、範囲が広い場合は25 µsの整数倍にまとめて図に記載する。
- 別図 `latency-trials.svg` と `latency-trials.png` は保存されている正の検出時間を試行順に表示する。比較用データには棄却候補も含まれる。0に置換された値を遅延0として扱わない。採用0件では分布なしと表示し、測定の終了コードや元の集計は変えない。
- 図の再生成は `bash plot_results.sh "$OUT"` 。出力先から2階層下までを検索する。図だけの失敗では測定ログを保全し、復元状態と集計の確認後に再作図する。

## V-Bのヒストグラムを保存済み結果から作る

`plot_ftalat.py` は `converted.csv` を読み、横軸を遷移遅延µs、縦軸を試行数とするヒストグラムをPNG/SVGへ保存する。任意のbin幅を指定する場合もuv経由でMatplotlibとNumPyを使う。CPU設定を操作する権限は不要。図作成時は測定を終了しておく。

```bash
export PATH="$HOME/.local/bin:$PATH"

OUT="${RESULTS_DIR:-$(dirname "$PWD")/results}/intel-ftalat-e2136.XXXXXX"  # 実際の出力先に合わせる
for direction in down up; do
  if [ "$direction" = down ]; then
    pair=2800000-to-1500000
  else
    pair=1500000-to-2800000
  fi
  uv run --no-project --python "$(command -v python3)" --with 'matplotlib>=3.7,<4' --with 'numpy>=1.24,<3' python -I -B plot_ftalat.py "$OUT/$direction/$pair/converted.csv" \
    --out "$OUT/$direction/$pair/plot-paper-25us" --bin-us 25 \
    --zoom-max-us 100 --title "Xeon E-2136 $pair kHz"
  uv run --no-project --python "$(command -v python3)" --with 'matplotlib>=3.7,<4' --with 'numpy>=1.24,<3' python -I -B plot_ftalat.py "$OUT/$direction/$pair/converted.csv" \
    --out "$OUT/$direction/$pair/plot-detail-1us" --bin-us 1 \
    --zoom-max-us 100 --title "Xeon E-2136 $pair kHz"
done
```

新しい出力先を指定する。既存のディレクトリへの上書きは拒否する。スクリプトのあるソースディレクトリで実行し、結果のパスは実際の保存先へ読み替える。仮想環境の作成に失敗する場合は、利用するPythonのvenvサポートを確認する。

- `histogram-full.png` / `.svg` には採用された全試行の範囲と最小・最大を表示する。
- `histogram-zoom.png` / `.svg` は指定範囲を拡大し、範囲外の採用試行数を併記する。範囲は `0 <= latency < --zoom-max-us` 。境界をまたぐbinは表示範囲で切れるため、拡大上限にはbin幅の整数倍を推奨する。
- `histogram.csv` には全範囲の度数を保存する。binは0起点の左閉右開区間、度数0のbinは省略する。
- `plot-summary.csv` には選択したフィルター・時間列・採用数・全範囲の最小/平均/最大・bin幅を保存する。

既定は `--filter author_shift_minus_1 --metric short_us --bin-us 25` 。 `--filter paper_invalid_and_next` で論文本文式、 `--filter raw_valid` で測定ループ内の有効試行を選べる。 `--metric long_us` で周波数要求操作を含む時間を描く。図を比較するときは時間列、フィルター、bin幅を揃える。描画対象の選択はCSVの既存フラグに従う。

論文Fig. 3の25µs binと、Intelの20〜30µs/約54µsの分布を見る1µs binを両方作る。長い試行も全範囲図と集計に残す。ランダム待機を入れた測定では遅延の下端・上端と分布形状を確認する。観測最大は採取試行数とOS等の影響を受けるため、内部更新周期の推定には長い試行の原因と、待機条件を変えた分布も検証する。

## 7. 保存・共有するログ

| 確認実験 | 内容 |
|---|---|
| `conditions.txt` , `identity.txt` , `source-checksums.txt` | 目的の条件、同一実行環境、ソース整合性 |
| `helper.log` | 全policyの保存設定・実験時要求、Boost前/中/後、全CPUのHWCR、復元 |
| `static.csv` | cycles/CPU時間、要求読み戻し、負荷時間区間、他policy確認 |
| `msr.csv` , `msr-monitor.log` , `msr-check.txt` | APERF/MPERF、P-state、読み取り状況、負荷区間の判定 |
| `before/` , `after/` , `exit-status.txt` | 前後状態と全体の成功・失敗 |

V-Bでは各方向の `raw.txt` 、 `log.txt` 、 `measurement-status.txt` 、 `summary.csv` も保存する。診断時は `trial-diagnostics.csv` も含める。出力列の定義はMETHODS、エラー時の読み方はTROUBLESHOOTINGに記載する。

## 補足：一般ランナーの指定

通常は上記ラッパーを使う。一般ランナーの `--scope all --background-khz 1500000 --boost-off-all` が、他policyの1.5GHz要求と全体Boost禁止を表す。 `--background-khz` はscope allでのみ利用可能で、すべての非対象policyの既存上下限・周波数表で設定できなければ、変更前に停止する。

実機で通過した後に試行数やFIFO優先度を増やす場合は、別の実験条件として記録する。今回のRT0・100試行と著者コードのFIFO設定や論文の100000試行を混ぜない。
