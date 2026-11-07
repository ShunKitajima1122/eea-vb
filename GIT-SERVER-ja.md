# Gitによる取得・更新と研究室サーバーでの実行

このリポジトリは最新版v9のftalat_privsep一式を管理する。著者原本はupstream/、移植差分はCHANGES.patch、出典・ライセンスはUPSTREAM.txtとLICENSE。測定コード・判定はGit移行に伴って変更していない。旧ZIP、論文PDF、過去の測定結果、旧vb_privsepは初回コミットに含めない。

## GitHubからの取得（通常はこちらを使用）

リポジトリ：https://github.com/ShunKitajima1122/eea-vb （非公開）。研究室サーバーの一般ユーザーで実行する。GitHubへの読取り認証が必要で、以下は読取り権限を持つSSH鍵を設定済みの場合。鍵はそのサーバーで生成したものを使い、秘密鍵をGitへ登録しない。

```bash
ssh -T git@github.com
mkdir -p ~/eea/v-b
git clone git@github.com:ShunKitajima1122/eea-vb.git ~/eea/v-b/eea-vb
cd ~/eea/v-b/eea-vb
git log -1 --oneline
sha256sum -c SHA256SUMS
bash run_ftalat.sh --self-test
```

初回SSH接続のホスト鍵はGitHubの公式情報と照合する。ssh -Tは認証成功メッセージでも終了コード1となるため、cloneとは別に実行する。SSH鍵未設定なら、GitHubで本リポジトリへの読取り権限を設定する。HTTPS認証を使用する場合は次のURLでcloneし、パスワードではなく適切なトークン・資格情報管理を使用する。

```bash
git clone https://github.com/ShunKitajima1122/eea-vb.git ~/eea/v-b/eea-vb
```

更新は、実験を停止し、git status --shortで変更がないことを確認してから行う。

```bash
cd ~/eea/v-b/eea-vb
git status --short
git pull --ff-only
sha256sum -c SHA256SUMS
bash run_ftalat.sh --self-test
```

以下の節でftalat-gitと記した作業先は、GitHubからcloneした場合はeea-vbへ読み替える。ヘルパー更新が必要な場合は手順2に従い、更新後は新しい結果先で定常確認を取り直す。研究室サーバーでソースを編集しなければ、以後のソース取得はgit pull --ff-onlyで行える。Codex側では修正・テスト・commit・GitHubへのpushを完了してからサーバーを更新する。

## 1. 公開先未定の場合：Git bundleで移す

同梱のftalat-experiment.bundleはGit履歴を含むファイルで、GitサーバーやGitHubアカウントなしでcloneできる。バイナリは含めず、実行先でビルドする。

Windows PowerShellから転送する。bundleの場所は実際の保存先に読み替える。

```powershell
scp ftalat-experiment.bundle user@epychost:~/
```

epychostへSSH接続し、一般ユーザーで実行する。既存の実験ディレクトリと異なる、未作成の名前へcloneする。

```bash
mkdir -p ~/eea/v-b
git clone --branch main ~/ftalat-experiment.bundle ~/eea/v-b/ftalat-git
cd ~/eea/v-b/ftalat-git
git bundle verify ~/ftalat-experiment.bundle
git status --short
git log -1 --oneline
sha256sum -c SHA256SUMS
bash run_ftalat.sh --self-test
```

git、gcc、make、bash、python3、sha256sum、sudoが必要。Ubuntuで不足する場合は管理者と調整してgit/build-essential/python3を導入する。clone・チェックサム確認・self-testではCPUFreq/Boost設定を変更しない。self-testは実機の周波数追従成功を保証しない。

初回スナップショットには実在の著者を推測せず、技術的な記録者Experiment archiveを用いる。以降のコミットは各開発者が自身のuser.name/user.emailを設定して行う。

## 2. 実験準備・実行

**以降の実験は全オンラインpolicyのgovernor・周波数要求・CPU全体のBoostを変更する。サーバー全体の実験時間を確保し、他の周波数制御や外部モニターを同時に動かさない。** 詳細と異常終了後の復旧はOPERATIONS-ja.mdを参照する。

ヘルパー未導入、またはビルドと導入済みヘルパーが異なる場合だけ更新する。rootが共有ホームを読めない場合も、既存の標準入力経由のインストールを使用する。

```bash
bash run_ftalat.sh --install-helper
/usr/local/libexec/ftalat-cpufreq-helper --version
```

ビルド・測定・解析全体にsudoを付けない。ヘルパーの配置と設定変更部分だけがsudoを使用する。元の設定は正常終了・処理できる異常終了時に復元する。電源断や監督プロセスのSIGKILLでは自動復元を保証できないため、OPERATIONSの復旧手順を使う。

結果はソースと分け、毎回新しいディレクトリを使う。以下はbashで実行する。

```bash
cd ~/eea/v-b/ftalat-git
git diff --exit-code HEAD --
git status --short
RUN=$(date +%Y%m%d-%H%M%S)-$(git rev-parse --short HEAD)
RESULT="$HOME/eea/v-b/results/$RUN"
mkdir -p "$RESULT"
git rev-parse HEAD > "$RESULT/git-commit.txt"
git status --porcelain=v1 > "$RESULT/git-status.txt"
bash experiment_background_low.sh --check "$RESULT/check"
```

checkが成功し、STATIC_CHECK/MSR_STATIC_CHECKのpass=1と両復元errors=0を確認してから進む。

```bash
bash experiment_adapted.sh --compare "$RESULT/check" "$RESULT/comparison"
```

v9は著者版とは異なる適応版（paper_equivalent=0）。比較全体の終了コード2/no_samplesは、一部条件で採用0件という意味であり、成功した遅延測定とは扱わない。結果の解釈はMETHODS-ja.md、確認・復旧はOPERATIONS-ja.mdに従う。

## 3. bundleで更新する

開発側で変更をコミットし、未使用の新しい名前で全履歴bundleを作成・転送する。

```bash
git bundle create ../ftalat-experiment-next.bundle --all
```

サーバーでは実験停止中に更新する。変更がある作業ツリーにはそのまま更新せず、退避または別cloneする。reset --hardやgit cleanは不要。

```bash
cd ~/eea/v-b/ftalat-git
git status --short
git bundle verify ~/ftalat-experiment-next.bundle
git fetch ~/ftalat-experiment-next.bundle main
git merge --ff-only FETCH_HEAD
sha256sum -c SHA256SUMS
bash run_ftalat.sh --self-test
```

更新後は新しい結果先でcheckを取り直す。同一bootでも旧ソースのcheck結果を再利用しない。SHA256SUMSも実験のソース識別に使用される。

## 4. 後からGitHub等へ登録する

公開先が決まったら、履歴・README・ライセンスを自動生成しない空のリポジトリを作る。公開範囲を決め、接続情報を確認した上で開発側から登録する。以下のURLは実際のURLへ置き換える。

```bash
git remote add origin https://github.com/ShunKitajima1122/eea-vb.git
git push -u origin main
```

bundleからcloneしたサーバーには既にoriginがあるため、追加ではなく変更する。

```bash
git remote set-url origin https://github.com/ShunKitajima1122/eea-vb.git
git fetch origin
git branch --set-upstream-to=origin/main main
git pull --ff-only
```

以降の初回取得はgit clone、更新はgit pull --ff-onlyを使える。取得自体にsudoは不要。SSH方式はサーバー側の鍵・リポジトリ読取り権限、HTTPS方式の非公開リポジトリは適切な認証が必要。秘密鍵やトークンをコード・URLへ埋め込まない。

Git追跡対象の内容を編集した開発版ではSHA256SUMSも再生成・コミットする必要がある。Gitへ追加した管理ファイルも対象に含め、SHA256SUMS自身と.git内部、ビルド・結果は含めない。改行変換で原本やハッシュを変えないよう、.gitattributesでバイト列を保持している。
