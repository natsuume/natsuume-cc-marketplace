# natsuume-writing プラグイン

執筆ルールを 2 層で提供します。

| 層 | ルールファイル | 適用対象 |
|---|---|---|
| 文章作成一般のルール | `rules/general-writing.md` | 成果物として書く日本語の文章すべて (ドキュメント・README・コードコメント・PR や issue の本文・コミットメッセージ・メール・記事など)。チャットでの応答は対象外 |
| natsuume 名義の技術文書のルール | `rules/writing-rules.md` | natsuume 名義の技術文書 (テックブログ・技術書・社内技術文書) の地の文。文章作成一般のルールを前提とし、natsuume の過去執筆物から抽象化した文体コアと媒体別プロファイル (書籍 / ブログ / 社内技術文書) を加える |

文章作成一般のルールは、生成 AI の普及前後の技術記事の比較から得た傾向 (論理を整えて見せる型・読解体験の過剰設計・太字や直訳的な言い回しの多用) を、文体や分野に依存しない形で定めたものです。文体・人称・表記の基準は定めず、既存文書の書式やプロジェクトの規約を優先します。

Markdown の技術記事・技術書・社内技術文書については、outline、draft、review の 3 フェーズを Skill で支援します。review は技術文書以外の文章も扱い、その場合は文章作成一般のルールで判定します。

社内技術文書プロファイルは、社内向けの設計資料・手順書・調査メモなどに使います。文末は常体 (「〜する」「〜した」) と体言止めで書き、箇条書きを中心にします。名詞で終わる文には、過去の状態を区別する場合を除いて「〜だった」を付けません。動詞・形容詞で終わる文も、意味が同じ平易な名詞に置き換えられ、時が文脈から明らかなら名詞で終えます。動詞の否定は、結果の報告と決定事項の記録では「〜せず」「〜ず」で終え、手順の指示・仕様の説明・今後の方針では「〜しない」の形で終えます。「〜ておらず」(「まだ〜できておらず」を除く) と「〜なく」では終えません。存在は「〜なし」「〜あり」の形で終えます (時が文脈から明らかな場合に限ります)。一人称・読者への働きかけ・シグネチャ表現は使わず、構成とコードの定型は求めません。既存文書のテンプレートや社内の規約が定めている事項 (構成・文体など) は、そちらを優先します。記事タイプは省略できます。

文書ファイル (Markdown やプレーンテキストのドキュメント・README・記事など) と PR・issue の本文の地の文を書いた・書き換えたときは、完了とする前に review を 1 回実行し、指摘を反映するよう文章作成一般のルールで定めています。PR・issue の本文は投稿前の下書きを一時ディレクトリのファイルに書き出してレビューします。コードコメントとコミットメッセージ、地の文を変えない編集、作業用のファイルは対象外です。このレビューでは、Codex による事実の独立調査を、リポジトリの外の事実を述べた主張がある場合に限って行います。文書ファイルのうち `.md` などのテキスト系文書については、review を実行すると hook が記録を付け、記録の無い文書を追加・変更した branch の `git push` を deny します (「review の記録と push gate」の節)。

## バージョン

v0.14.0

## 構成

| Skill | 役割 |
|---|---|
| `outline` | 壁打ちで構成を確定し、見出しと HTML コメントのスケルトンを作る |
| `draft` | 未執筆セクションを一括で本文化し、未検証事項を TODO として残す |
| `review` | 文体・構成・技術的/事実の正確さ・表記の 4 観点で読み取り専用レビューを行う。技術文書以外の文章も対象にする |

`rules/expression-watchlist.md` は、生成 AI の普及後に増えた直訳調・比喩的な語と抽象的な漢語・評価語を見直し候補として列挙した参照ファイルです。技術記事での増え方と、人間の文章 (普及前の技術記事と小説) での使われ方から、語を 4 区分 (強く抑制 / 適度に抑制 / 物語では自然 / 技術文書では自然) に分け、区分ごとに扱いを変えています。文章作成一般のルールから参照し、draft と review も読み込みます。強く抑制する語は SessionStart で注入する要点にも載せています。

`hooks/hooks.json` の SessionStart hook から、2 層の要点をまとめた `rules/core-summary.md` を追加 context として注入します。注入本文の末尾には `rules/` ディレクトリの絶対パスを `(参照パス)` 行として付け足し、Skill の外でまとまった文章を書くときにも `general-writing.md` と `expression-watchlist.md` の全文を読めるようにしています。技術文書の詳細な執筆規則は、各 Skill が必要時に `rules/writing-rules.md` から読み込みます。

## review の記録と push gate

`/natsuume-writing:review` を実行すると、hook (`hooks/scripts/record-review.sh`) が対象のファイルについて記録を付けます。`git push` の前には、別の hook (`hooks/scripts/block-unreviewed-doc-push.sh`) が、branch で追加・変更した文書に記録があるかを確かめ、記録の無い文書があれば push を deny します。

### 検査する文書

origin の default branch (origin/HEAD が指す branch。無ければ origin/master か origin/main) と HEAD の merge-base から HEAD までの差分で、追加 (A) または変更 (M) されたテキスト系文書を検査します。テキスト系文書は、拡張子が `.md` / `.markdown` / `.rst` / `.adoc` (大文字小文字を区別しない) のファイルです。ただし、coding agent が指示として読む Markdown は含めません。`skills/`・`rules/`・`agents/`・`commands/`・`.claude/` などの directory の下にあるファイルと、`CLAUDE.md`・`AGENTS.md` などがこれに当たります。判定には pre-push-review と同じ `is_text_document_path` (`hooks/scripts/lib/text-paths.sh`) を使います。

次の変更は検査しません。

- 版数 (`1.2.3` のような X.Y.Z の形の数字) だけの変更。版数以外の箇所が 1 文字でも変われば、表の値だけの更新のように地の文を変えない編集でも検査します
- 内容を変えない rename。内容も変えた rename と、rename 元がテキスト系文書でない rename (`.txt` を `.md` にした、`rules/` から別の directory に移した等) は、新しい path の文書の追加として検査します
- 文書の削除
- HEAD で通常ファイルでない文書 (symlink や submodule)。中身が本文ではなく、記録も付けられないためです。symlink から通常ファイルに切り替えた文書は、変更として検査します

merge-base より後の差分だけを見るため、default branch を merge で取り込んだときに入った文書は検査しません。

### 記録の付き方

記録は次の 2 つの場面で付きます。

- Skill tool で `natsuume-writing:review` を起動したとき (PostToolUse)。args を読みます
- ユーザが `/natsuume-writing:review <引数>` を直接入力したとき (UserPromptExpansion)。引数を読みます

hook は、args や引数の中から既存の文書ファイルを指す path を取り出します。path を取り出す規則は次のとおりです。

- path 文字は ASCII の英数字と `.` `_` `/` `~` `-` です。path は、文字列の先頭か、path 文字以外の文字 (空白・日本語・引用符・バッククォート・括弧・`@`・`,` など) の直後から始まり、テキスト系文書の拡張子で終わる部分として探します。拡張子の直後に path 文字が続く部分 (`README.md.bak` や `README.mdx` の中の `README.md`) は取り出しません。ただし、文末の `.` のように、`.` の次が path 文字でない場合は区切りとみなします。同じ位置から始まる候補は長いものから試すため、空白を含むファイル名も取り出せます
- 相対 path は、Claude Code の作業ディレクトリ (hook の入力の `cwd`) を基準に解決します。`~/` で始まる path は home directory からの path として解決します
- 存在しないファイルを指す部分は取り出しません

記録するのは、作業ディレクトリが属する work tree の中のファイルだけです。記録は、その work tree の git-dir (`git rev-parse --absolute-git-dir` が返す directory。linked worktree では `.git/worktrees/<名前>/`) 直下の `.claude-natsuume-writing-reviewed` に追記します。1 行が 1 件の記録で、branch 名・その時点の HEAD の commit・repo 相対 path を TAB で区切って書きます。

次のファイルは記録しません。

- 作業ディレクトリの work tree の外のファイル (一時ディレクトリの PR 本文の下書きや、別の repo のファイル)
- work tree の中にある別の repo (入れ子の repo や、work tree の中に置いた linked worktree) のファイル
- detached HEAD の work tree のファイル

初めの 2 つを記録しないのは、hook が作業ディレクトリの work tree でだけ git を実行し、文書がある directory では git を起動しないためです。別の repo の設定によって、git が外部のプログラムを起動するのを防ぎます。

linked worktree の文書は、作業ディレクトリをその worktree に移してから review してください。

### 照合の規則

push gate は、検査する文書ごとに、次のどちらかに当たる記録があれば review 済みとみなします。

- 現在の branch で付けた記録
- default branch で付けた記録のうち、記録したときの HEAD が現在の merge-base と一致するもの

2 つ目は、default branch の上で文書を書いて review し、`git switch -c` で作った branch で commit する手順を通すための規則です。

### 検査しない push

- `--help` / `-h` / `--dry-run` / `-n` を付けた push
- `--delete` / `-d` を付けた push と、refspec がすべて削除 (`:<branch>`) の push
- refspec がすべて既存の tag の push (`git push origin v1.0.0` など)
- detached HEAD の上と、`master` / `main` の上での push

### 判定できないとき

push gate は fail-closed です。次の場合は、文書の変更の有無にかかわらず push を deny します。

- jq が無い
- push 先の repository を解析できない形のコマンド (`pushd dir && git push` など) で push している
- hook の入力の `cwd` (Bash tool の作業ディレクトリ) が無いか、移れない directory を指している。push gate はこの directory を起点に push 先の repository を求める
- 1 回の Bash 呼び出しに `git push` が 2 つ以上ある
- 同じ Bash 呼び出しの中で、`git push` より前に HEAD や branch を動かす git コマンド (`git commit` / `git merge` / `git switch` など) を実行している。push gate は Bash 呼び出しを実行する前の HEAD で判定するため、push される内容を検査できない
- push 先が git の repository ではない
- default branch や merge-base を解決できない
- 差分の取得などの git の実行に失敗した

記録を付ける hook は fail-open です。記録に失敗しても skill の実行は止めず、記録が付かなかった文書は push の時点で deny されます。

### deny されたとき

deny の理由に、記録の無い文書の絶対 path と、実行する形 `/natsuume-writing:review <絶対 path>` が表示されます。この形で review を実行し、指摘を反映してから、もう一度 `git push` を実行してください。Skill tool で起動するときは、args に同じ path を書きます。作業ディレクトリが push 先の work tree の外 (別の worktree や別の repo) にあると記録が付かないため、先に push 先の work tree に `cd` してから review します。deny の理由にも、移る先の directory が表示されます。

## 既知の制約

- push gate の matcher は `Bash` です。PowerShell tool (`CLAUDE_CODE_USE_POWERSHELL_TOOL=1` で Linux / macOS でも有効にできます) や Monitor tool で実行した `git push` は、push gate が観測しないため検査されません
- 記録は review を始めた時点で付き、指摘を反映したことは示しません。Skill tool で起動したときの PostToolUse が、skill の読み込みの時点 (skill の手順より前) で発火するためです。この発火の時点は、2026-11-29 に Claude Code 2.1.332 の `claude -p` で確認しました。対話モードでは確認していません
- 同じ名前の branch を作り直すと、前の branch の記録が残っているため、review せずに push できます。default branch で付けた記録も、同じ commit から作った別の branch で数えられます
- default branch を取り込んだり rebase したりして merge-base が動くと、default branch の上で付けた記録は数えなくなります。その場合は branch の上で review し直してください
- args の path は、path 文字以外の文字で区切られた位置からだけ取り出します。path 文字に続けて書いた path (存在しない directory を付けた `nodir/README.md` の中の `README.md` など) は取り出しません。TAB や LF を含む path は記録できません
- args は先頭の 4096 byte だけを見て、1 つの path は 1024 byte までしか取り出しません。4096 byte より後ろに書いた path と、1024 byte より長い path は記録されません
- 大文字小文字を区別しない file system (macOS の既定など) で、実際のファイル名と大文字小文字が違う綴りの path を書くと、記録の path が一致せず deny されます。deny の理由に表示された path で review し直せば通ります
- push の解析は最小限で、検査するのは現在の branch の差分だけです。別の branch を明示する refspec や `--all` / `--mirror` / `--tags` で送られる別の branch の内容と、default branch や detached HEAD の上から別の branch を push したときの内容は検査しません。サブシェルや `bash -c` の中の `git push` は、push として検出しません。これらの push の拒否は pre-push-review の push gate に任せます
- 記録ファイルは消さないため、行が増え続けます (1 行は 100 byte 前後です)

## インストール

```bash
claude plugin install natsuume-writing@natsuume-plugins
```

本プラグインは Claude Code 専用で、Codex marketplace では配布していません。

各 Skill の SKILL.md はパス参照に `${CLAUDE_PLUGIN_ROOT}` を使うため、plugin 経由でのインストールでの利用のみをサポートします。SKILL.md を plugin 外 (`~/.claude/skills/` 等) へコピーした場合、`${CLAUDE_PLUGIN_ROOT}` は置換されません。
