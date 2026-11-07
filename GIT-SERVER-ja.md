# 研究室サーバーでの取得・更新

取得・更新をこの文書、ビルド・ヘルパー導入・測定・復旧を[OPERATIONS-ja.md](OPERATIONS-ja.md)で管理する。リポジトリは[ShunKitajima1122/eea-vb](https://github.com/ShunKitajima1122/eea-vb)（非公開）。以下は研究室サーバー上の一般ユーザーで実行する。

## 1. 初回取得

gitが必要。HTTPS認証を準備し、未作成のディレクトリへcloneする。非公開リポジトリのHTTPS認証にはトークン等の資格情報を使い、トークンをURLやソースへ埋め込まない。

```bash
mkdir -p ~/eea/v-b
git clone https://github.com/ShunKitajima1122/eea-vb.git ~/eea/v-b/eea-vb
cd ~/eea/v-b/eea-vb
git log -1 --oneline
git status --short
```

SSH認証を設定済みなら、clone URLを`git@github.com:ShunKitajima1122/eea-vb.git`へ置き換える。初回接続のホスト鍵はGitHubの公式情報と照合する。秘密鍵はそのサーバーで管理し、Gitへ登録しない。

clone完了後は[OPERATIONSの準備](OPERATIONS-ja.md#2-ソースの準備設定変更なし)へ進む。clone自体にsudoは不要。

## 2. 更新

実験を停止し、作業ツリーを確認する。変更が表示された場合は内容を確認し、退避・コミットまたは別ディレクトリへのcloneを選ぶ。結果はリポジトリ外へ保存し、サーバー側でソースを編集しなければ更新しやすい。

```bash
cd ~/eea/v-b/eea-vb
git status --short
# 変更がないことを確認してから実行
git pull --ff-only
git log -1 --oneline
```

取得後はOPERATIONSの準備からやり直す。checksum/self-test、必要なヘルパー更新、新しい定常確認を行う。文書だけの更新でもSHA256SUMSが変わるため、旧ソースで取得したcheck結果を再利用しない。`--ff-only`が失敗した場合は履歴を確認し、強制リセットで上書きしない。

## 3. bundleから取得した作業先をGitHubへ接続する

既存作業先が`~/eea/v-b/ftalat-git`なら、その中で次を実行する。以後、OPERATIONSの`~/eea/v-b/eea-vb`をこの作業先へ読み替える。

```bash
cd ~/eea/v-b/ftalat-git
git status --short
# 変更がないことを確認してから実行
git remote set-url origin https://github.com/ShunKitajima1122/eea-vb.git
git fetch origin
git branch --set-upstream-to=origin/main main
git pull --ff-only
```

## 4. GitHubへ接続できない場合のbundle転送

bundleは別途作成するGit履歴ファイルで、リポジトリには同梱しない。開発側で変更をコミットした後、未使用のファイル名で作成する。

```bash
git bundle create ../eea-vb-transfer.bundle --all
```

scp等でサーバーのホームへ転送後、初回は次で取得できる。

```bash
git clone --branch main ~/eea-vb-transfer.bundle ~/eea/v-b/eea-vb
cd ~/eea/v-b/eea-vb
git bundle verify ~/eea-vb-transfer.bundle
```

更新は作業ツリーに変更がないことを確認し、新しいbundleを転送してから行う。

```bash
git bundle verify ~/eea-vb-transfer.bundle
git fetch ~/eea-vb-transfer.bundle main
git merge --ff-only FETCH_HEAD
```

取得後の準備・実験はOPERATIONSに従う。

## 開発側の更新規則

Codex側は修正・必要なテスト・commit・pushを完了してから、サーバー側を更新する。測定ソースの変更はMETHODS、履歴はCHANGELOG、テスト証跡はVALIDATIONへ記録する。著者原本や過去の結果を変更しない。

追跡対象の変更時はSHA256SUMSも再生成してコミットする。以下はリポジトリのルートで実行し、新規ファイルがある場合は先にgit addする。SHA256SUMS自身と未追跡のビルド・結果は含めない。

```bash
python3 - <<'PY'
import hashlib, pathlib, subprocess
root = pathlib.Path('.')
files = subprocess.check_output(['git', 'ls-files', '-z']).decode().split('\0')
rows = [hashlib.sha256((root / n).read_bytes()).hexdigest() + '  ' + n
        for n in sorted(files) if n and n != 'SHA256SUMS']
(root / 'SHA256SUMS').write_text('\n'.join(rows) + '\n', encoding='utf-8', newline='\n')
PY
sha256sum -c SHA256SUMS
git add SHA256SUMS
git diff --cached --stat
# 内容確認後、開発者自身のuser.name/user.emailでcommit・pushする
```

.gitattributesは改行変換を無効にし、原本とチェックサムのバイト列を保持する。初回Git移行の記録者Experiment archiveは技術的な記録名であり、測定コードの著者名を表すものではない。
