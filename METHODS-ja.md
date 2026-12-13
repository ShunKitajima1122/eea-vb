# V-B：測定方法と実装

実行コマンド、共有サーバーへの影響、復旧手順は[OPERATIONS-ja.md](OPERATIONS-ja.md)に集約した。この文書は測定方法と出力の定義を管理する。

## 著者コードと移植範囲

対象論文はR. Schöne et al., “Energy Efficiency Aspects of the AMD Zen 2 Architecture,” IEEE CLUSTER 2021（[IEEE Xplore](https://ieeexplore.ieee.org/document/9556102)、DOI 10.1109/Cluster48925.2021.00087）。著者コードの出典は[tud-zih-energy/2021-rome-ee のftalat](https://github.com/tud-zih-energy/2021-rome-ee/tree/ee736c39894fada887200103d84ded9c5883fae1/ftalat)、固定commit `ee736c39894fada887200103d84ded9c5883fae1`。未変更の20ファイルはupstream/、Git blob SHAはUPSTREAM.txt、移植版はpatched/、差分はCHANGES.patch。

v6ではupstream/とpatched/の測定コードをv5.1から変更していない。変更対象は全policyの設定・復元、定常診断、実験入口、文書整理。旧独自ループのvb_transition.cは使わない。

v6.1はpatched/main.cへ条件付きの試行診断を追加した。通常ビルドでは無効で、`--trial-diagnostics`を指定した診断ビルドだけ、各判定で既に求めた値を記録する。upstream原本、rootヘルパー、短命令列、校正・判定の式は変えていない。

v7/v8は`settling_probe.c`という別の診断実行ファイルを使う。v8では診断の校正をウォームアップ後の共通ブロック採取に変更し、起動直後の校正も比較用に残す。v6.1のupstream/・patched/・run_ftalat.sh・rootヘルパーは変更しない。通常V-Bの判定緩和や全コア同時遷移の実験は含めない。実行手順はOPERATIONSに集約する。

v9は`adapted_ftalat.c`の別測定プログラムを追加する。v8の校正・採取・環境診断・出力を条件付きで再利用し、既存の著者版測定とv8診断の既定動作を保つ。新しい復帰処理と校正を採用するため、出力は`method=adapted_v9 paper_equivalent=0`と明示する。

著者の依存add命令列（loop.h）とCPUID/RDTSC/RDTSCP（rdtsc.h）は保持する。10,000回の校正、目標性能の四分位範囲への初回到達、100個の短命令列サンプル・95%信頼区間による検証を使う。原本に対する移植修正は次のとおり。

- CPU番号・周波数表・既存上下限を実機から取得し、表がない場合は明示した2値を受け付ける。userspace/scaling_setspeedがないモードへの置き換えは行わない。
- rootで設定・PMU FD・監督・復元を準備し、測定はUID/GID/capabilityを落とした一般ユーザーで実行する。周波数要求はIPCを挟まず、委譲FDへの著者と同じfprintf/fflushで行う。
- 校正周波数をcycles差分×1000/実測経過usで換算する。50us固定を仮定した原本のcycles×20は、経過時間が延びた場合に過大評価するため変更した。
- 待機時計をCLOCK_MONOTONIC_RAWにし、到達・復帰の反復上限を1,000,000回、周波数校正待ちを5秒に制限する。遷移時間のTSC読取マクロは保持する。
- 開始周波数の検証時にtimes[0]を取り直す。qsort比較を実際のunsigned longへ合わせ、負の信頼区間下限のunsigned変換を防ぐ。95%信頼区間の式は保持し、下限0・逆転・重なりがある校正は失敗扱いにする。
- RT0では同一CPUの空回りスレッドを作らず、自己競合を避ける。FIFO指定時は著者のSCHED_BATCH補助スレッドを使う。
- 全試行無効や採用行0、未完了の部分出力を成功扱いにしない。失敗が決まった後だけ、復元前の読み取り診断を追加する。

## 今回の定常確認

1. ヘルパーが全active policyの元のgovernor、上下限、userspace要求、global/各policyのBoostを保存する。上限・下限は広げない。
2. 全体Boostをオフにし、全オンラインCPUのHWCR.CPB_DISが1であることを読む。全policyをuserspaceにし、非対象policyへ明示的に1500000kHzを要求する。
3. ヘルパーは対象周波数の書き込みFD3と、同じ子プロセスのhardware cycles FD4を用意して権限を落とし、Pythonを直接execする。外部timeout等によるforkを間に置かない。時間制限はPython自身のSIGALRM。
4. 診断はCPU2に固定し、2800000→1500000→2800000kHzを要求する。各段階の約1秒のウォームアップ後、約300ms×10区間を計る。他policyのgovernor・要求・Boostとglobal Boostを各段階と各計測区間の後で読み、変更があれば停止する。
5. cycles差分/スレッドCPU時間から負荷中の周波数を求める。CPU時間割合90～101%、要求値±5%、読み戻し一致を満たす区間が各段階9/10以上必要。進まないcyclesカウンターは無効データとして停止する。PMUの多重化補正はしていない。
6. 独立モニターがCPU2のHWCR、P-state要求/状態、CPPC_ENABLE、APERF、MPERFを約100ms間隔で読む。`f_est=4200000×ΔAPERF/ΔMPERF`（kHz）。公称4.2GHzを参照したC0活動中の区間平均の推定であり、アイドル込みの平均や全瞬間の物理クロックを保証する値ではない。
7. MSR区間の両端がstatic.csvに記録した定常負荷時間内に入るものだけを照合する。ラベルが同じでも、復元後のアイドル区間を含めない。各段階15区間以上、その90%以上が要求値±5%、Boost禁止、期待するP-state要求/状態（2.8GHz=P1、1.5GHz=P2）、MPERFから推定した活動割合90～105%を満たす必要がある。

他コアは要求値の読み戻しで確認する。その実周波数を連続して測定するものではない。MSR読み取りはCPU2を割り込ませるので、この確認実験を遷移レイテンシとして扱わない。

## 著者版による遷移時間測定

TSC校正は一般ユーザーでCPU2に固定し、CLOCK_MONOTONIC_RAWと約200ms×5回比較する。中央値tick/usを使い、ばらつき1%超で停止する。要求周波数や9175Fの公称周波数をTSC周波数に代入しない。

ヘルパーが定常確認と同じ全policy・Boost条件を準備し、著者版測定を一般ユーザーで起動する。継承cycles FDは測定プロセス自身のもの。監督用CPUは対象の物理コア外に置く。

測定コードは目標周波数を要求してcyclesで±5%への到達を確認し、短命令列を10,000回校正する。開始周波数でも同様に校正する。著者のsync()を1回呼ぶため、システムの未書き込みデータのフラッシュ要求によるI/Oが発生し得る。

各試行は、要求前TSC→目標周波数のfprintf/fflush→要求後TSC→短命令列の反復→校正した目標四分位範囲への初回到達TSC、の順に行う。検出時の1個＋追加99個を95%信頼区間で検証し、開始周波数へ戻して同様に到達と100個の検証を行う。失敗した試行は無効。

開始周波数のまま既定[0,10000)usを能動待機し、次の試行へ進む。sleepによる待機ではなく、PRNGは著者の固定seed。各方向100試行を別々に保存する。計測するのは要求経路と性能到達を含む遅延で、電圧・PLLの整定時間を直接測るものではない。

校正待ち・復帰で失敗すると、現在CPU、FD3/4参照先、CPUFreq属性等と約5msのcycles/壁時計/CPU時間を復元前に追加観測する。部分出力は診断用と明記し、採用できた一部の行があっても完了した100試行の分布と主張しない。

## 出力と採否

| ファイル・列 | 定義 |
|---|---|
| static.csv | 診断のstage、要求kHz、cycles、壁時計/CPU時間、推定周波数、採否、定常区間のmonotonic開始/終了ns、background_ok |
| msr.csv | 独立したCPU2のMSR生値・差分、P-stateとBoost、APERF/MPERF換算周波数 |
| raw.txt / time-long | 周波数要求の呼び出し前から目標性能検出までのTSC差分 |
| raw.txt / time-short | 要求が返った後から目標性能検出までのTSC差分。要求中に進んだ遷移を含まない |
| raw.txt / abs. time | 最初の記録からのTSC相対時刻。無効行は著者式で前値をコピーする |
| tsc.csv / tsc.txt | 実機TSC校正。時間us=TSC差分/tick_per_us |
| converted.csv | long/short/時刻のus換算、raw_valid、author_filter、paper_next_filter |
| summary.csv | raw有効行、著者Notebook式、本文式ごとの件数・最小・平均・最大 |
| histogram-25us.csv | 著者Notebook式採用行の25us刻み度数。0件binは省略 |
| histogram-paper-25us.csv | 論文本文式採用行の25us刻み度数 |
| measurement-status.txt | completeまたはfailed。失敗時のpartial-analysisは診断専用 |
| trial-diagnostics.csv | 診断ビルドのみ。各試行の無効理由、到達反復、最初の命令列時間、検証平均/SD/CI、比較先の校正CI、無効化前のlong/short ticks |

診断のreason_maskはビットの和で、1=目標検出上限、2=目標側CI不一致、4=開始側CI不一致、8=復帰上限。たとえば6は目標側・開始側の両方が不一致。target_checked/start_checkedが0の側は未検証なので、その平均・CIを解釈しない。acceptedは実行ループ内の判定であり、解析側の前後行除外後の採用数とは異なる。最大先頭256試行を詳記し、全試行の件数はTRIAL_SUMMARYへ集計する。棄却理由が複数ある場合、理由別件数の和は棄却試行数を超え得る。無効化前のlong/shortを保存していても、有効レイテンシとして採用しない。

著者Notebookはshift(-1)>0により無効行の直前側と最終行を除外する。論文本文の記述は無効試行と次の試行を除外するため、両方を別集計する。解釈を混ぜない。2000usを超える値は切り捨てず、速い遷移はconverted.csvの値で調べる。25us binは図との比較用であり、内部周期を証明する分解能ではない。

## v8の共通採取校正・対照実験・復帰後推移

既存v3ヘルパーが同じ全policy・Boost条件を作り、FD3/4を継承した一般ユーザーのCプログラムを直接execする。外部timeoutや測定用子プロセスは挟まない。ソース・boot・カーネル・ヘルパーが一致した定常確認を前提とし、開始/終了スナップショットと復元結果を保存する。環境は校正後、各対照段階後、各復帰診断後に、全policyのgovernor・要求・BoostとCPU2実行位置を読む。途中の外部操作を全瞬間検出する保証はない。

最初に1.5GHz、続いて2.8GHzを要求し、既存のcycles/経過時間による±5%確認直後、それぞれ10,000回を連続採取する。これを`startup-reference`として比較用に保存する。続いて同じ順で各周波数を要求し、確認後に200msの能動ウォームアップを行い、100サンプル×100ブロックを採取する。ブロック間の能動待機は1ms、周波数の再要求はしない。全10,000個を集約した平均・SD・95%CI・IQRを新しい`reference`として検出と検証に使う。このCIが非正・逆転・重複なら停止する。

校正ブロック・固定対照・baseline・復帰後検証は、`noinline,noclone`を指定した同じ`collect_samples()`を呼ぶ。著者のloop.h、rdtsc.h、既存のConfInterval.cは変更しない。起動直後の校正は従来型の連続採取なので、共有化の対象外として比較する。検出時の1個を含む検証だけは追加採取が99個で、それ以外のブロックは同じ100個を採取する。直前処理・コード配置・測定対象CPUの状態まで完全一致すると主張するものではない。

起動直後と新校正の全4組40,000個を、並べ替え・外れ値除外前の順でメモリーに保存する。`calibration-samples.csv`の列は`reference_kind,requested_khz,sample_index,block_index,ticks`。各組のsample_indexは0～9999、startupのblock_indexは-1、新校正は0～99。出力は測定後にまとめて行い、書込み失敗も実行失敗とする。

固定周波数対照は2.8GHz、1.5GHzの順。各段階の要求・cycles確認後、200msの能動ウォームアップを行い、100サンプル×30ブロックを1msの能動待機を挟んで比較する。ブロック間では周波数要求を出さない。各段階の最後に5msの独立cycles/スレッドCPU時間観測を追加する。

復帰後推移は10試行。各試行の開始で2.8GHzを要求し20ms能動待機、100サンプルのbaselineを記録する。1.5GHzを要求して校正IQRへ初回到達するまで反復し、その1個＋99個を検証する。続いて2.8GHzを要求し、校正CIの下限×0.95～上限×1.05へ初回到達するまで反復する。検出上限は両方1,000,000回で、到達しなければ診断を失敗として止める。

復帰検出の1個＋99個の検証後、検出から100/500/1000/5000/10000µs以降で各100個を測る。待機はCLOCK_MONOTONIC_RAWによる能動待機。オフセットは「この時刻より前には開始しない」指定であり、前ブロック・OSの中断等で遅れた場合も実開始/終了nsを記録する。最後に5ms cycles観測を行う。集計行は上限512行、校正生データは40,000個をメモリーに保存する。通常終了時は出力を完了してからPROBE_COMPLETEを出す。通常のエラー終了では部分データを出力するが、SIGALRM等の強制中断では保証しない。完了マーカーと完全な生データがない結果は完成した診断とは扱わない。

`probe.csv`の`mean_ticks`・`sd_ticks`・`ci_low/high`は命令列所要時間。`ref_low/high`は比較先の新校正CI、`ci_overlap`は重なり（1/0、対象外-1）。startup-reference/referenceは10000個、calibration-blockと検証ブロックは100個。新校正のreference行のstart/endは100ブロック全体の範囲で、間の1ms待機も含む。calibration-block行は各採取区間そのもの。`request_done_ns`は要求処理から戻った後、`detection_ns`は初回検出を記録した時刻、`block_start/end_ns`は実ブロック区間。checkpoint_us=0は検出した最初の1個を含み、残る99個の区間をblock_start/endで記録する。検出した1個はその区間より前なので、短いブロックのcycles窓と100個の検証窓は完全一致しない。

`thread_cpu_khz = cycles × 1000000 / thread_cpu_ns`。短い検証ブロックにはカウンター/時計読み取りの相対誤差もあるため、独立周波数の判断は主に`control-frequency` / `return-frequency`の5ms観測を使う。cyclesは多重化補正なし。5ms観測はcycles進行とCPU時間割合90～105%を確認し、条件を満たさないデータから診断の完了を宣言しない。要求周波数との一致自体は原因調査の観測対象で、周波数不一致を隠して停止する判定にはしない。

`diagnosis.txt`はブロック件数・各試行/オフセットの欠落・重複・早すぎる実行・不正なcycles等を検証する。v8は校正生データ4組×10000個の番号とブロック対応を検証し、全体および各100サンプルの平均・SD・CI・最初の値を独立に再計算して照合する。中央値・IQR・最大・Q3+1.5IQRを超える件数を補助表示するが、サンプルを除外しない。

固定対照は新校正/起動直後の両CIと比較し、平均値の中央値や一致したブロックのSDも表示する。復帰後は新校正CIと各試行のbaseline CIの両方に対する一致数、平均値の中央値、実測オフセットを併記する。校正に一致しなくてもbaselineへ戻るケースを見落とさない。v7 CSVも再解析できるが、校正生データがないことや同じ集計条件でないことを区別する。どの版も、CI一致を物理的整定の証明や統計的同等性検定とは扱わない。

集計行数は--runで356、--controlで266、--settlingで294。モード・行数・完全な生データ・両復元成功が揃えば、CI不一致でも`diagnostic_complete`とする。常に`latency_validated=0`で、通常の採用率やヒストグラムは生成しない。

この診断は別バイナリなので、同じloop.hでも命令配置・呼出元・直前の処理が元のrunTestと完全に同じではない。検証区間にも時計・cycles読み取りを追加している。v6.1の挙動を必ず再現する計測器とは主張せず、固定対照と復帰後推移をこの診断内で比較する。診断だけを根拠に通常測定のCIを広げたり、待機変更後の結果を著者版と同一視したりしない。

## v9の適応版レイテンシ測定

実行・復元コマンドはOPERATIONSのv9節。ヘルパーv3が同じ全policy/Boost条件を作り、一般ユーザーのCプログラムを直接execする。CPU2のみ周波数を往復させ、他policyへの要求は1.5GHz。RT0。全体設定は条件ごとに復元する。

各条件でv8と同じ起動直後校正、新校正（200msウォームアップ、100個×100ブロック、1ms間隔）、全40,000サンプルの保存を行う。新校正は両周波数で独立に取得し、正常で分離したCIを要求する。両周波数の30ブロック固定対照と独立5ms cycles/CPU時間を記録する。後者のカウンター進行、CPU時間割合90～105%、要求±5%を確認してから試行を始める。固定対照のCI一致率は記録し、任意の割合へ強制しない。

最初の開始周波数を準備した後、各試行で100個のbaselineを観測する。baselineは追加の採否条件ではない。要求前TSC→目標周波数のfprintf/fflush→要求後TSC→目標IQRへの初回到達→終了TSCの順で計測する。`long_ticks`は要求前から、`short_ticks`は要求処理から戻った後から目標性能検出まで。目標側の検証は検出の1個＋追加99個の平均95%CIを新校正と比較する。著者版の開始前sync()と専用warmup_cpuid()呼出しはこの適応版では行わず、校正・固定対照で命令列を反復した後に計時する。

その後、開始周波数へ戻す処理を次の2方式で比較する。

| 方式 | 復帰の初回検出 | その後 |
|---|---|---|
| iqr-stable | 開始周波数の新校正IQRに1個が入るまで待つ | 100個の平均がIQR内かつ95%CIが新校正と重なるブロックを3回連続で確認。ブロック間100µs能動待機。不一致で連続数をリセット |
| wait-5ms | 開始周波数の新校正CIを上下5%広げた範囲へ1個が入るまで待つ | 検出から5ms能動待機 |

両方式とも最後に新たな100個を共通採取処理で測り、平均95%CIを開始側新校正と比較する。iqr-stableの最後の3個の継続確認ブロックと、この最終検証は別のサンプル。CIは広げず、校正サンプルも外れ値として除外しない。平均がIQR内という追加条件は、広いCIだけで継続確認が通るのを抑える工学的な条件で、物理的整定や統計的同等性の証明ではない。

復帰の上限は要求処理が返った後から100ms。復帰検出中は256反復ごとにも時計を確認し、継続確認と最終検証でも期限を確認する。目標検出は最大1,000,000回で、タイムアウト時計は計時ループ内に追加しない。到達/復帰不能は現在試行を無効として途中終了し、ヘルパーが復元する。測定子全体は120秒の内部alarmを持つ。

目標側CIまたは最終復帰CIが不一致ならその試行を棄却し、次へ進む。両方が一致したものだけraw有効。復帰処理や追加検証は既に取得した目標レイテンシへ加算しないが、次の試行の初期状態や採用率へは影響する。各試行後に環境の読み戻しを確認し、開始周波数のまま著者と同じ固定seedのPRNGで[0,10000)µs能動待機する。通常著者版と異なり、baselineや環境読み戻し、共通採取のカウンター/時計観測もある。

各方式・方向は100試行。逆方向でもstart/targetを交換し、同じ復帰方式を使う。比較の実行順は固定で、校正も各条件で取り直すため、方式単独の因果効果を確定する比較ではない。方式間では初回検出条件も違う。結果は条件を明記したパイロットとして評価し、論文と同一条件の再現とは混ぜない。

`raw.txt`は著者互換の3列で、無効なlong/shortを0にし、無効時刻は前の値を保持する。`trials.csv`は41列。無効化前の候補long/short・絶対TSC、最初に検出したticks、反復数、target/baseline/returnの平均/SD/CI、継続確認回数・最終連続数・CI/平均による拒否数、最後の3個の継続確認統計、復帰経過時間、最終検証開始までの時間、ランダム待機を残す。reason_maskは1=目標検出上限、2=目標CI、4=最終復帰CI、8=復帰上限。1/8は途中終了となる。各理由の和を使い、採用0をゼロレイテンシとは解釈しない。

`probe.csv`は校正・対照・各試行の検証を合わせて566行の補助診断。形式はv8と共通だが、v8専用の行数・段階構成ではないので`analyze_adapted.py`で解析する。`calibration-samples.csv`はv8と同じ40,000個で、全体/各ブロックの平均・SD・CIを再計算して照合する。通常のレイテンシ候補とは別の補助診断として扱う。

`analyze_adapted.py`は100試行・段階構成・raw/trace・各CI・検出範囲・継続条件・待機時間・生データを照合した上で、converted/summary/ヒストグラムを生成する。著者Notebook式と本文式の前後行除外を別々に集計する。summaryのレイテンシ統計とヒストグラムはtime-shortを用い、2000µs超も保存する。採用数が0の条件は`no_samples`、子や復元の異常・不正データは`failed`。完全な100試行と復元が揃うno_samplesだけは次の比較条件へ進めるが、全体の終了コードは非0（2）とする。

試行の測定値はメモリーへ保持し、測定後にまとめて書く。設定・校正等のログは計時区間外で出力する。通常のエラーでは部分データを残すが、alarm等の強制中断時は完全な書込みを保証しない。ADAPTED_COMPLETE、100行のtrial/raw、566行のprobe、40,000個の校正生データと復元成功が揃わない結果は、完成した測定ではない。

## 対応範囲と検証限界

一般ランナーはLinux x86-64、pidfd（Linux 5.3以降）、GCC、Bash、Python3、RDTSCP/constant_tsc/nonstop_tsc、hardware cycles、userspace/scaling_setspeedを前提とする。表がないドライバーには明示した2値を使うが、active/guidedモードを自動で切り替えたり、EPPへ置換したりしない。共有policyが物理コアをまたぐ場合は停止する。

今回の入口とMSRモニターはEPYC 9175F・CPU2・SMT無効の既知構成に限定する。UEFIで無効なCPUを有効化しない。ソフトウェアの模擬テスト通過と実機の到達性・採用率を区別する。既存の実機結果と新条件の未検証部分はCHANGELOG、テスト証跡はVALIDATIONを参照。

参考：[Linux CPUFreq](https://www.kernel.org/doc/html/v6.11/admin-guide/pm/cpufreq.html)、[acpi-cpufreq Boost](https://github.com/torvalds/linux/blob/v6.11/drivers/cpufreq/acpi-cpufreq.c#L89-L134)、[global/per-policy Boost](https://github.com/torvalds/linux/blob/v6.11/drivers/cpufreq/cpufreq.c#L566-L624)。独自カーネルの追加変更が同一であるとは仮定せず、実機の読み戻し・MSR・性能を確認する。

## 非対象コア要求への依存性比較（background_request_dependency_v1）

v9の計測経路を維持し、非対象policy要求値だけを1.5／2.8GHzへ切り替える対照。入口・保存先はOPERATIONSを参照。ABBA/BAABの4ブロックで実行順の影響を観察するが、温度・履歴・校正の影響が消えたと仮定しない。

experiment_background_low.shとexperiment_adapted.shの先頭に任意の`--background-khz`を追加した。省略時は従来の1500000。条件識別へ背景値を記録し、定常確認のPython負荷とv9の環境読み戻しも選択値を検証する。適応版バイナリは末尾の任意引数BACKGROUND_KHZを受け付ける。ヘルパーのCLI・権限・設定保存/復元は変更しない。著者原本・patched/・短命令列・TSCマクロ・判定式は変更しない。通常v8は既定の1.5GHz条件を保持する。

同じバイナリを両背景で使い、校正・対照は条件ごとに取り直す。追加した背景確認は既存verify_environmentの位置で行い、計時ループ内へ処理を追加しない。バイナリの機械語配置が旧配布v9と完全一致するとは主張しない。過去の約13msとの比較に加え、必ず今回の1.5GHz対照と2.8GHzを比較する。

各比較前後に一般ユーザーで温度・CPU累積活動カウンターを読む。計測中の追加監視、追加負荷、C-state操作、全コア同時変更、温度フィードバック制御は行わない。これは背景要求条件への依存性を調べる第一段階で、Zen 5内部の制御アルゴリズムや物理的整定を直接証明するものではない。paper_equivalent=0を維持する。

## オンライン/オフライン対照（offline_contrast_v1）

offline_probe.cはadapted_ftalat.cを取り込み、同じrun_pilotをオンライン・オフライン・固定・遷移の4条件で使う。fixed-pathでは目標/復帰の周波数書込みだけを抑止し、開始/目標の参照を2.8GHzへ揃える。校正と対照は両周波数で先に取得する。固定対照は遷移遅延の測定ではない。transitionは上昇方向の適応版測定。採取・TSCマクロ・IQR/CI・復帰・ランダム待機は維持するが、同じELF内の条件分岐を追加するため旧バイナリと同一機械語配置とは主張しない。既存v9/v8ではフックが元の処理へ展開される。

専用ftalat_hotplug_helper.cは既存ヘルパーを条件付きで拡張する。hotplug_support.hは専用ビルドだけに含め、通常ビルドはCPU onlineへの操作やVBSTATE3復旧を受け付けない。--offline-backgroundはCPU2、scope all、RT0、background 1500000、全体Boost禁止、初期0-15・単独policy/SMT無効に限定する。設定保存後にCPU0/2を残し、子が停止してからCPU構成・policy・Boostを復元する。root復旧状態はVBSTATE3。通常のVBSTATE1/2も読める。

同じ基準の校正生データ40,000個、補助566行、100試行の完全性を解析する。固定対照だけは開始/目標がともに2.8GHzであることを許可し、校正参照は従来どおり1.5/2.8GHzの両方を検証する。固定対照のanalysis-statusはfixed_path_v1、rawはoffline_probe_v1として区別する。採用0件を0遅延としない。paper_equivalent=0。

境界で温度とCPU累積活動を観測し、元のCPU0/2のL3共有関係も記録する。C-state滞在率、測定中の温度一定、IRQ排除や完全な物理的単一コア動作を保証しない。まず固定対照のtarget_first/target_mean/CIと対照値を比較し、遷移の有効サンプル分布とは分けて評価する。

## 実効周波数応答（frequency_response_v1、別実験）

frequency_response.cは著者のloop/IQR/CIを使用しない。CPU2へ固定した一般ユーザーの取得子が、RDPRUのECX=0でMPERF、ECX=1でAPERFを逐次読み取る。前後にLFENCEとコンパイラのmemory clobberを置き、CLOCK_MONOTONIC_RAWの読取り前後時刻を保存する。2カウンターは同時読取りではなく、短い窓の誤差・更新粒度をゼロとは仮定しない。仕様は[AMD APM Volume 3のRDPRU](https://www.amd.com/content/dam/amd/en/documents/processor-tech-docs/programmer-references/24594.pdf)を参照。CPUID Fn8000_0008 EBX[4]とRDPRUの最大選択番号を確認し、一般ユーザーで命令実行・カウンター進行を試してからrootヘルパーへ進む。

制御は既存の専用ヘルパーから渡されたFD3のpolicy2/scaling_setspeedに、lseek(0)とwriteで周波数値を送る。V-Bのfprintf/fflush計時経路とは別。FD4のperfカウンターはヘルパーの共通インターフェースとして渡されるが、この取得子は読まない。rootコード・MSR・IRQ・C-state設定は変更しない。FD3の実体、UID、CPU2 affinityと、取得区間外でglobal/active policyのBoost・governor・要求値・affected_cpus・オンライン構成を検証する。非対象のオフラインpolicy属性は読まない。

各条件の固定校正は1.5GHz、2.8GHzの順。各200ms能動ウォームアップ後に1ms窓を30個記録し、両周波数それぞれ27窓以上が要求±5%かつ品質条件内でなければ試行前に停止する。nominal基準はCPPC nominal_freq=4200MHzを事前確認した4200000kHz。窓の実効周波数は`4200000 * delta_APERF / delta_MPERF`。これは非停止期間の平均実効周波数であり、瞬間クロックではない。[AMD uProfの定義](https://docs.amd.com/r/en-US/57368-uProf-user-guide/4.6.3.-Performance-Metrics-for-AMD-EPYC-Zen-4-and-later-Core-Architecture-Processors)に基づく。固定校正の帯域内・品質合格窓の中央値を各周波数の参照値にする。不合格窓も生データから削除しない。

各試行で開始要求→100ms能動ウォームアップ→5ms相当のbaseline窓→目標要求→post窓と進む。取得時の能動負荷はCLOCK_MONOTONIC_RAWをポーリングする同一のbusy loop。開始準備・校正・同一周波数対照でも同じ窓取得関数を使う。要求前後も同じclockで記録し、TSCのMHz換算は不要。要求終了後に改めて最初のカウンター対を取得するため、要求処理中の遷移は観測できない。その区間を到達遅延の下限と誤解しない。

生CSVは各窓の両端について、APERF/MPERF累積値、読取り前後の実時刻、スレッドCPU時刻を保存する。差分と窓幅は解析で再計算する。読取り区間の中点同士を窓の開始/終了とし、実際の窓幅が予定の80～150%、スレッドCPU時間/実時間が90～105%、各読取り区間が窓幅の10%以下を品質条件とする。カウンター増分が0以下、または推定周波数がnominalの2倍を超える場合も不正窓として記録する。符号なしのリセットを桁あふれとして正の巨大増分へ補正しない。欠落/重複/順序違い・不連続な窓端点・不正時刻は解析エラー。品質不足は推定到達時間に混ぜない。

試行のbaselineは90%以上が開始参照の帯域内で、最後の1ms相当の窓が全て品質・帯域内であることを求める。postは90%以上が品質合格でなければ、その試行を到達時間の集計から除外する。除外した試行の観測値もresponse-trials.csvとwaveform.csvに残す。baseline_unusableとpost_quality_unusableは重複し得る件数で、usable_trialsは両条件を満たす試行数。初回適合がない品質合格試行はnot_observed_in_windowで、遅延0や観測上限値に置き換えない。

目標参照中央値±tolerance_pctに入る窓を適合とする。first_window_begin/end_usは最初の適合窓の開始/終了。連続した適合窓がhold_usを満たした最初の系列について、sustained_run_begin_usに系列開始、sustained_confirmation_usに確認完了時刻を残す。既定は±2%・1000µs。継続時間を到達開始時刻へ加算した値と、系列開始時刻は別物。確認後の再逸脱もあり得るためpost全体と最後5msの適合数を保存し、永続的整定とは呼ばない。帯域・保持時間は研究用の定義であり、統計的同等性や物理的PLL lockを保証しない。

summaryの時刻は要求処理終了後基準の「適合窓の終了時刻」。初回の適合窓を観測した時間であって、周波数が切り替わった瞬間の厳密な上下限ではない。試行CSVには要求前基準の初回終了時刻と要求処理時間も併記する。窓幅が時間分解能を制限し、読取り順序・カウンター更新・負荷が影響する。25/50/100µs等の別実験で窓幅依存性とquality.jsonを確認してから解釈する。V-Bの単発命令列の性能到達時間、sysfs要求時間、物理的なPLL/電圧遷移と混同しない。
