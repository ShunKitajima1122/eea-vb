# 実験サーバーでの取得・更新

一般ユーザーで作業する。実験用サーバーと許可された利用範囲を端末上で確認する。ビルド、ヘルパーの導入と復旧は[運用手順](OPERATIONS-ja.md)に従う。実験手順のコマンドは取得したリポジトリ内で実行する。結果の保存先はリポジトリと同じ親にある `results`。別の場所を使う場合は、リポジトリ外の書き込み可能な絶対パスを `RESULTS_DIR` に設定する。

## 1. 初回取得

保存先の親ディレクトリで、リポジトリの画面からコピーしたHTTPSまたはSSHのclone URLを入力する。URLにユーザーの認証情報やトークンを埋め込まない。SSHの初回接続時にはホスト鍵を確認する。

```bash
read -r -p 'Clone URL: ' REPO_URL
git clone --branch main -- "$REPO_URL" eea-vb && cd eea-vb
git log -1 --oneline
git status --short
```

## 2. 更新

実験を停止し、作業ツリーに変更がないことを確認する。変更があれば更新前に内容を確認する。早送りできない場合は履歴を確認し、強制リセットで上書きしない。

```bash
(
  set -eu
  test "$(git branch --show-current)" = main
  test -z "$(git status --porcelain)"
  git pull --ff-only origin main
  git log -1 --oneline
  sha256sum --quiet -c SHA256SUMS
)
```

取得後は各実験の事前確認をやり直す。文書の更新でもチェックサムが変わるため、旧版の予備結果は流用できない。

## 3. bundleから取得した作業先をGitHubへ接続する

既存の作業ツリーがクリーンであることを確認してから、接続先を指定する。

```bash
read -r -p 'Clone URL: ' REPO_URL
if git remote | grep -qx origin; then
  git remote set-url origin "$REPO_URL"
else
  git remote add origin "$REPO_URL"
fi
git fetch origin
git branch --set-upstream-to=origin/main main
```

続いて手順2で更新する。

## 4. GitHubへ接続できない場合のbundle転送

開発側で必要な変更をmainに反映し、未使用のファイル名で作成する。bundleは履歴を含むため、共有先と過去の記録に注意する。

```bash
git bundle create ../eea-vb-transfer.bundle main
```

転送先のサーバーで転送済みbundleの絶対パスを入力する。初回は次の手順で取得する。

```bash
read -r -p 'Bundle: ' BUNDLE
git clone --branch main -- "$BUNDLE" eea-vb && cd eea-vb
git bundle verify "$BUNDLE"
```

更新は作業ツリーに変更がないことを確認し、新しいbundleを転送してから行う。

```bash
read -r -p 'Bundle: ' BUNDLE
git bundle verify "$BUNDLE" && git fetch "$BUNDLE" main && git merge --ff-only FETCH_HEAD
```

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
