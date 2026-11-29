# pre-merge-antigravity-review

merge 前に、current branch の PR の merge-base から HEAD までの差分を Antigravity CLI (`agy`) で read-only で review するプラグインです。`antigravity-reviewer` subagent が wrapper script を通じて agy を 1 回起動し、agy の回答を parent-safe な report に正規化して親セッションへ返します。

hook・skill・SessionStart の常時注入は持ちません。review の結果は記録に残さず、merge gate とは連携しません。

## バージョン

v0.1.0

## インストール

```bash
claude plugin marketplace add natsuume/natsuume-cc-marketplace
claude plugin install pre-merge-antigravity-review@natsuume-plugins
```

## 前提

- Antigravity CLI (`agy`) が PATH 上にあり、ログイン済みであること
- jq
- GitHub CLI (`gh`) が PATH 上にあり、認証済みであること (current branch の PR の解決に使う)
- git 2.31 以降 (PR の範囲の解決、base branch の fetch、差分の作成、working tree の変化の検知に使う)
- Linux (WSL2 含む) / macOS

## 動作

### 起動

親セッションは Agent tool で `subagent_type: "pre-merge-antigravity-review:antigravity-reviewer"`、`model: "sonnet"` を指定し、次の固定の起動 prompt を渡して runner を起動します。起動 mode は指定しません。runner の report は completion notification で届きます。

```
current branch の PR の merge-base..head 差分に対して、agent body の契約に従い agy による review を 1 回実行し、parent-safe な markdown report を返してください。
```

起動する前に、未コミットの変更と未追跡のファイルを片付け、ローカルの HEAD を PR の head (push 済みの commit) に揃えておきます。どちらかが満たされていない場合、wrapper は agy を起動しません。

### antigravity-reviewer

tools は `Bash, Read`、model は `sonnet` に固定しています。

1. `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run-pre-merge-antigravity-review.sh"` を foreground の Bash 1 回 (`timeout` 1800000) で、cwd を変えずに起動する。`${CLAUDE_PLUGIN_ROOT}` が空、または展開した path に wrapper が無い場合は、別の Bash で plugin cache を `find` で検索して version ディレクトリの semver が最も新しい wrapper の絶対 path を表示させ、その path を literal に書いた次の Bash で起動する
2. wrapper が exit 0 で終わった場合は、agy の回答に `Status:` で始まる行がちょうど 1 つあり、その行が `Status: pass` か `Status: findings` であることを確かめる。回答の全体 (先頭と末尾の空白・空行を除く) が `Status: pass` の 1 行だけなら `Status: pass` の report に、`findings` で `## Finding` の節が 1 つ以上あれば各節を正規化して `Status: findings` の report にする。それ以外の回答 (`Status: pass` の前後に他の文がある回答を含む) は `Status: execution-failed` (`Failure class: incomplete-response`) にする
3. finding を正規化する。agy の Severity が `P0` なら `Severity: P1`・`Source severity: P0`・`Disposition: must-fix-before-merge` にし、Severity が無いか不正なら `Source severity: unknown`・`Severity: P1`・`Disposition: must-fix-before-merge` にする。ID は `AGY`、Location、Cause class から決定的に作る
4. report を返す。`SubagentHandback` tool がある場合はその `message` として 1 回だけ渡す

wrapper は 1 回だけ実行し、失敗しても再実行しません。runner はファイルを書かず、Agent を起動せず、diff を自分で読んで review し直しません。report には実行できる command line・再利用できる payload・具体的な環境の値・再現の手順・wrapper と agy の raw stdout / stderr を含めず、agy が回答した finding を削除・格下げ・追加しません。

指摘が無い場合の report:

```
# Antigravity Review

Status: pass
Findings: 0
```

指摘がある場合の report (agy の finding 1 つにつき節を 1 つ書く):

```
# Antigravity Review

Status: findings

## Finding <ID>

- Severity: P1 | P2 | P3
- Source severity: P0 | P1 | P2 | P3 | unknown
- Confidence: high | medium | low
- Location: <path>:<line or range>
- Cause class: <conceptual cause>
- Violated invariant: <expected property>
- Impact: <decision-relevant impact>
- Verification: verified | partially-verified | unverified
- Fix direction: <conceptual remediation>
- Disposition: must-fix-before-merge | may-defer
```

失敗時の report:

```
# Antigravity Review

Status: execution-failed
Exit status: <数値 or unknown>
Failure class: invalid-request | tool-unavailable | agy-failed | workspace-modified | incomplete-response | pr-resolution | dirty-worktree | empty-diff | other
Recovery direction: <概念的な次の一手>
```

### wrapper (`scripts/run-pre-merge-antigravity-review.sh`)

引数は取りません。起動したときの cwd が属する git の work tree を review の対象とし、次の順に review の範囲を決めます。

1. HEAD が branch を指していることを確かめる
2. wrapper の cwd で `gh pr view --json number,baseRefName,headRefOid,baseRefOid` を実行し、current branch の PR の番号・base branch 名・head の commit・base の commit を得る。番号は数字だけでできていること、base branch 名は `-` で始まらず `git check-ref-format --branch` を満たすこと、2 つの commit は 40 桁の小文字の 16 進数であることを確かめる
3. ローカルの HEAD の commit (`git rev-parse --verify HEAD`) が PR の head の commit と一致することを確かめる
4. PR の base commit がローカルの `refs/remotes/origin/<base>` に含まれること (`git merge-base --is-ancestor` で ancestor であること) を確かめる。含まれない場合 (ref が無い場合を含む) は `git -c fetch.writeCommitGraph=false -c remote.origin.followRemoteHEAD=never fetch --no-tags --refmap= --no-write-fetch-head --no-prune --recurse-submodules=no --no-auto-maintenance origin +refs/heads/<base>:refs/remotes/origin/<base>` を 1 度だけ実行して判定し直す。option は、tag の自動追従・設定済みの fetch の refmap による他の ref の更新・FETCH_HEAD の書き込み・prune・submodule への再帰・fetch の後の自動メンテナンス・commit-graph の書き込み・remote の HEAD の追従 (git 2.48 以降で `refs/remotes/origin/HEAD` を作る) を止め、書き込むのを取得した object と base の remote-tracking ref だけにするために付ける
5. `git status --porcelain --untracked-files=all` の出力が空であること (未コミットの変更と未追跡のファイルが無いこと) を確かめる。利用者の `status.showUntrackedFiles` の設定によらず、未追跡のファイルを数える
6. `git merge-base <head> refs/remotes/origin/<base>` で merge-base を求め、merge-base から `<head>` までの差分が空でないことを確かめる。`<head>` は、3 で PR の head と照合した commit で、HEAD を名前で解決し直さない

差分は `git diff --no-ext-diff --no-textconv --no-color --ignore-submodules=none --src-prefix=a/ --dst-prefix=b/ <merge-base> <head> --` で作るため、利用者の external diff・textconv・色・submodule の変更を隠す設定・path の接頭辞の設定は差分のファイルに反映されません (6 の空の差分の判定も、同じ external diff・textconv・submodule の扱いで行います)。実行前の状態を記録した後に、HEAD の commit が照合した commit のままで、working tree が clean のままであることを確かめ直し、変わっていれば agy を起動せずに終わります (exit 7 または exit 8)。テキスト系文書だけの差分も review し、差分の大きさの上限は設けません。

wrapper 専用の一時ディレクトリを `${TMPDIR:-/tmp}` の直下に 2 つ作ります。1 つは agy の cwd にするディレクトリで、差分のファイル `changes.diff` だけを置きます。もう 1 つは agy の stdout / stderr と working tree の記録を置く、agy に渡さないものです。作ったディレクトリが git の work tree の中にある場合は `/tmp` の直下に作り直し、それでも中なら exit 1 にします。一時ディレクトリはどちらも終了時に削除します。

agy の cwd にするディレクトリへサブシェルの中で移って (wrapper 自身の cwd は変えません)、次のコマンドで agy を起動します。`--add-dir` は使いません。

```
agy --mode plan --output-format json [--model <model>] \
  --settings '{"allowNonWorkspaceAccess":true,"permissions":{"deny":["write_file(*)","command(*)","mcp(*)","read_url(*)","execute_url(*)","download_url(*)","read_file(<HOME>/.ssh)","read_file(<HOME>/.gnupg)","read_file(<HOME>/.aws)","read_file(<HOME>/.config)","read_file(<HOME>/.gemini)","read_file(<HOME>/.claude)","read_file(<HOME>/.netrc)","read_file(<HOME>/.git-credentials)","read_file(<HOME>/.docker)","read_file(<HOME>/.kube)"]}}' \
  --print-timeout 25m -p '<prompt>'
```

`<HOME>` は、実行時の `$HOME` から末尾の `/` を除いた論理的な path (symlink を解決しない path) で、wrapper が JSON の文字列として埋め込みます。wrapper は `cd "$HOME" && pwd -P` で物理的な path (symlink を解決した path。末尾の `/` は除く) も求め、論理的な path と違う場合は、物理的な path を `<HOME>` に置いた 10 規則を続けて渡します。認証情報の置き場所自体が symlink の場合 (`~/.aws` を別の場所への symlink にしている場合など) は、symlink をたどった先の path の `read_file(<path>)` も最後に加えます。`$HOME` が空、`/` で始まらない、または cd できない場合は、agy を起動せず exit 1 にします。

prompt は英語の固定文で、差分のファイルの絶対パス、PR 番号、base branch 名、merge-base と HEAD の commit、リポジトリのルートの絶対パスを含みます。agy に対して、次を指示します。

- read-only の code reviewer として振る舞う。shell コマンドを一切実行せず、ファイルの作成・編集・削除もしない。ローカルのファイルを読むツールだけを使う
- 差分のファイルを最後の行まで読む (長ければ範囲を分けて読む)
- 変更の前後の文脈が必要なら、リポジトリのファイルを絶対パスで読む (一覧・検索のツールは使えない可能性がある)
- この変更が持ち込む correctness のバグ、security の問題、テストの誤りを指摘する。スタイルの好みは指摘しない
- 次の形式だけで答える (前置き・締めの文を書かない)。Cause class・Violated invariant・Impact・Fix direction の値は日本語で書き、Status・Severity・Confidence・Verification・Disposition は示した英語の値の 1 つを訳さずに書く。Location はリポジトリの path と行 (範囲) で書く
- 計画の承認待ちをせず、実装計画の artifact を作らない

prompt に書く回答の形式は、指摘が無いときは `Status: pass` の 1 行、指摘があるときは次の形です。wrapper は回答の形式を検査せず、検査と正規化は runner が行います。

```
Status: findings

## Finding 1

- Severity: P0 | P1 | P2 | P3
- Confidence: high | medium | low
- Location: <path>:<line or range>
- Cause class: <conceptual cause>
- Violated invariant: <expected property>
- Impact: <what goes wrong, for which input or state>
- Verification: verified | partially-verified | unverified
- Fix direction: <conceptual remediation>
- Disposition: must-fix-before-merge | may-defer
```

agy の stdout (JSON 1 つ) を検査し、成功時は `.response` の本文だけを stdout に出します。成功の経路では stderr に何も出しません。失敗のときだけ、理由を stderr に日本語で出します。gh・git fetch・agy の出力はそのまま流さず、git fetch と agy が失敗したときだけ、その出力 (git fetch は stdout と stderr を合わせたもの、agy は stderr) の最初の空でない行 (200 文字まで) を要約として出します。

## wrapper の終了コード

| exit | runner の Failure class | 条件 |
|---|---|---|
| 0 | (成功) | 下のいずれにも該当しない。stdout に `.response` の本文だけを出す |
| 1 | other | 下の表に無い wrapper 内部の失敗 |
| 2 | invalid-request | 引数がある、または `ANTIGRAVITY_REVIEW_MODEL` が不正 |
| 3 | tool-unavailable | agy・jq・gh のどれかが PATH に無い (どれが無いかは stderr で区別する) |
| 4 | agy-failed | agy が非 0 で終了した (agy の cwd にするディレクトリに移れなかった場合を含む) |
| 5 | workspace-modified | agy の実行前後で `.git` の設定・hook・info、HEAD の branch とその commit、status、working tree の内容のいずれかが変わった、または実行後の状態を記録できなかった |
| 6 | incomplete-response | agy の stdout が JSON 1 つでない、`.status` が `SUCCESS` でない、`.denied_actions` が空でない、または `.response` が文字列でないか空 |
| 7 | pr-resolution | cwd が git の work tree の外、detached HEAD、gh で PR を解決できない、PR の番号・base branch 名・head と base の commit が不正、ローカルの HEAD の commit を得られないか PR の head と違う、base branch の fetch の失敗、fetch の後も `refs/remotes/origin/<base>` を解決できないか PR の base commit を含まない、merge-base を求められない、実行前の記録の後に HEAD の commit が照合した commit と違う |
| 8 | dirty-worktree | working tree に未コミットの変更か未追跡のファイルがある (実行前の記録の後にできた場合を含む) |
| 9 | empty-diff | merge-base から HEAD までの差分が空 |

agy の実行後に複数の条件が同時に成り立つ場合は、5 (workspace-modified) > 4 (agy-failed) > 6 (incomplete-response) の順に採用します。working tree の比較は agy の終了コードに関わらず必ず行います。exit 2・3・7・8・9 と、agy を起動する前の exit 1 では、agy を起動しません。HUP・INT・TERM を受けた場合は、それぞれ 129・130・143 で終了します。

exit 1 になる失敗は、`$HOME` が絶対パスでない・cd できない、cwd の祖先に `.git` があるのに git が work tree を判定できない、git status の失敗、一時ディレクトリの作成、git の work tree の外に一時ディレクトリを作れない、差分のファイルの書き出し、実行前の記録の失敗などです。0 以外で終了するときは stdout に何も出しません。

## `ANTIGRAVITY_REVIEW_MODEL`

| 値 | 動作 |
|---|---|
| 未設定または空 | agy に `--model` を渡さず、agy の既定の model を使う |
| `^[A-Za-z0-9._-]+$` に一致する | `--model <値>` として agy に渡す。agy が受け付けない model 名なら agy が非 0 で終了し、wrapper は exit 4 になる |
| 上記以外 | agy を起動せず exit 2 |

一致の判定はロケールの影響を受けないよう `LC_ALL=C` の下で行います。antigravity-advisor の `ANTIGRAVITY_ADVISOR_MODEL` は読みません。wrapper は runner の Bash の環境変数から値を読むため、Claude Code を起動するシェルか `settings.json` の `env` で設定します。

## read-only の保証の範囲

read-only は、agy を git の work tree の外のディレクトリで起動することと権限設定による拒否 (主)、working tree の事後の検知 (補) の 2 段で守ります。prompt でも shell を使わないことと、ファイルを作成・編集しないことを指示します。`--mode plan` は prompt に計画の指示を足すだけで、権限の境界ではありません。

方式は antigravity-advisor の wrapper と同じです。以下の agy の挙動は、[antigravity-advisor の README](../antigravity-advisor/README.md) の「read-only の保証の範囲」と「既知の制約」に記録された、2026-11-27 と 2026-11-28 の agy 1.5.18 (WSL2) での確認にもとづきます。

### work tree の外での起動と権限設定による拒否 (主)

agy をリポジトリの中で起動すると (cwd がリポジトリ、または `--add-dir` でリポジトリを加える)、そのリポジトリの `.agents/hooks.json` (別名の `.agent/`・`_agents/` を含む) と `.agents/plugins/` 配下の plugin の hook が agent の turn の中で shell で実行され、deny の規則では止まりません。`.agents/mcp_config.json` と plugin の MCP サーバーのプロセスも起動し、`AGENTS.md`・`GEMINI.md`・`.agents/rules/` は prompt に注入されます。

そのため wrapper は、git の work tree の外の一時ディレクトリを agy の cwd にし、`--add-dir` を使わず、リポジトリのファイルを絶対パスで読ませます。このディレクトリには差分のファイルだけを置きます。この方式では、review の対象のリポジトリの `.agents/` の hook・MCP・rules・skills は読み込まれません。

cwd の外にあるファイル (review の対象のリポジトリを含む) を読むには、`--settings` に `"allowNonWorkspaceAccess":true` が必要です。このキーが無いと、headless の実行では `read_file` が承認待ちになって自動で拒否され (soft-deny)、応答が空のまま終わります。

あわせて、agy の起動に上の `--settings` を必ず付けます。このセッションに限り、次の操作が権限のレベルで拒否されます。拒否の確認の列は、antigravity-advisor の README の記録です。

| deny の規則 | 拒否する操作 | 拒否の確認 |
|---|---|---|
| `write_file(*)` | ファイルの作成と編集 | 確認済み |
| `command(*)` | shell コマンドの実行 | 確認済み |
| `mcp(*)` | MCP の tool の呼び出し | 未確認 |
| `read_url(*)` | URL の取得 | 未確認 |
| `execute_url(*)` | URL の実行 (権限の種別の名前による) | 未確認 |
| `download_url(*)` | URL からの download (権限の種別の名前による) | 未確認 |
| `read_file(<HOME>/.ssh)` など 10 規則 | `$HOME` の下の認証情報の置き場所 (`.ssh` `.gnupg` `.aws` `.config` `.gemini` `.claude` `.netrc` `.git-credentials` `.docker` `.kube`) の読み取り | 確認済み (`read_file(<dir>)` の deny は前方一致で働く) |

wrapper が読み取りを拒否するのは、上の表の認証情報の置き場所だけです。それ以外のローカルのファイル (リポジトリと差分のファイルを含む) は agy が読めます。allow の規則で読み取りの範囲を絞ることはできません。agy が読んだファイルの内容は model の提供元に送られます。

deny の規則で拒否された tool の呼び出しは `denied_actions` に記録されず、transcript にだけ残ります。承認を求めずに拒否された呼び出し (soft-deny) は `denied_actions` に記録され、応答は空のまま `status` が `SUCCESS`・exit 0 で終わるため、wrapper は exit 6 にします。

### working tree の事後の検知 (補)

権限設定が働かない場合に備えて、wrapper は agy の実行前後に次を記録して比べます。どれかが変わっていれば、agy の終了コードに関わらず exit 5 で失敗にします。

| 比べるもの | 記録の方法 |
|---|---|
| `.git` の設定・hook・info | `<git-dir>/config`・`config.worktree`・`hooks/` 配下・`info/` 配下の各ファイルの path・内容のハッシュ・実行権 (symlink は path とリンク先の文字列。worktree では git-dir と common dir の両方)。`info/refs` は repack (auto gc を含む) が ref の一覧に書き直すため比べない |
| HEAD の branch とその commit | `git symbolic-ref -q HEAD` で得る branch 名と、`git rev-parse --verify -q <branch>` で得るその branch の commit。実行後に detached HEAD になっていれば、`git rev-parse --verify -q HEAD` で得る HEAD の commit |
| status | `git status --porcelain=v1 -z --untracked-files=all` |
| working tree の内容 | 一時的な index と object ディレクトリで `git read-tree HEAD` → `git update-index -q --refresh` → `git add -A` → `git write-tree` を実行して得る、working tree 全体 (ignore されていない未追跡のファイルを含む) の tree OID |

wrapper が実行する git コマンド (fetch を含む) にはすべて `GIT_OPTIONAL_LOCKS=0` と `-c core.fsmonitor=false` を付けます。agy が権限設定をすり抜けて `.git/config` に fsmonitor を仕込んでいても、事後の検査でそのコマンドが実行されないようにするためです。あわせて `-c core.hooksPath=/dev/null` を付け、hook を起動しません。実行後の記録では `.git` の設定・hook・info を最初に比べ、変わっていれば `git add` を実行する前に失敗にします。一時的な index と object ディレクトリは agy に渡さない一時ディレクトリに置き、リポジトリの object ディレクトリと本物の index には書き込みません。

この検知は事後のもので、変更を防いだり元に戻したりはしません。変更の主体も区別しないため、review 中に親セッションやユーザーが同じ work tree を変更した場合も exit 5 になります。ref は HEAD とその branch だけを比べるため、review 中に、review の対象の work tree の外にある別の worktree で commit しても、fetch で remote-tracking branch が更新されても、失敗にはしません。wrapper 自身の fetch は実行前の記録より先に行います。

## 既知の制約

- review の記録を残さず、merge gate ([pre-merge-cross-review](../pre-merge-cross-review/README.md)) とは連携しない。review の結果は runner の report として親セッションに返るだけで、merge gate はこの review の有無を見ない
- wrapper が base の remote-tracking ref を fetch で更新することがある。PR の base commit がローカルの `refs/remotes/origin/<base>` に含まれないとき (ref が無いときを含む)、上の option を付けた `git fetch` を 1 度だけ実行し、ref を remote の base branch に強制的に合わせる。fetch は `GIT_TERMINAL_PROMPT=0` と空の標準入力で実行するため、対話的な認証を求める remote では失敗し、exit 7 になる
- fetch するのは PR の base commit がローカルの ref に含まれないときだけで、含まれていれば ref を remote の最新に合わせない
- base の remote は `origin` に固定している。PR の base repository を `origin` 以外の名前で登録している clone (fork の clone で base を `upstream` にしている場合など) では、PR の base commit を確かめられず exit 7 になることがある
- agy が差分を最後まで読んだかを wrapper は確かめない
- 差分の大きさの上限は無い。2026-11-29 に agy 1.5.20 (WSL2) で、4516 行・232 KB の差分の review が 443 秒で終わり、151 行・9 KB の差分は 114 秒だった。agy の応答は `--print-timeout 25m` で 25 分に制限され、runner の Bash の timeout は 30 分
- テキスト系文書だけの差分も review する
- agy の読み取りは review の対象のリポジトリに限られず、`$HOME` の下の認証情報の置き場所を除くローカルのどのファイルにも及ぶ。読んだ内容は model の提供元に送られる
- review の対象のリポジトリや `TMPDIR` が `$HOME` の下の認証情報の置き場所 (`~/.config` や `~/.claude` 等) の下にあると、agy はそのファイルや差分のファイルを読めない
- global の `~/.gemini/config` の設定 (hook を含む) は、work tree の外で起動しても反映される
- 権限の種別が分からない tool (ブラウザー系・web 検索・subagent 等) は、deny の規則の対象外になりうる
- `execute_url(*)`・`download_url(*)`・`mcp(*)`・`read_url(*)` が実際に拒否するかは未確認。`$HOME` や認証情報の置き場所が symlink のときに規則を加えた設定を agy が受理するかも未確認。agy の更新で設定が受け付けられなくなった場合は、すべての review が exit 4 になる。設定全体が無視されるようになった場合は、権限による拒否が働かず、working tree の事後の検知だけが残る
- agy はディレクトリの一覧や検索のツールを使えない可能性がある (model の自己申告による)。prompt は差分のファイルとリポジトリのルートを絶対パスで示す
- 事後の検知は次の変更を見ない: `.gitignore` などで ignore されたファイル、リポジトリの外 (wrapper の一時ディレクトリを含む)、`.git` のうち設定・hook・info (`info/refs` を除く) と HEAD の branch 以外の部分 (他の branch・tag・stash・remote-tracking branch の ref、object ディレクトリ、logs など)、`core.hooksPath` で `.git` の外に置いた hook
- 事後の検知の `git add -A` は、利用者の git 設定にある clean filter (git-lfs など) を実行し、filter が自分の保存先 (`.git/lfs/` など) に書き込むことがある。また、working tree に既存の object と同じ内容のファイルがあると、git がその object の更新時刻を更新することがある (内容は変わらない)
- すべての worktree が共有する git config (common dir の `config`) を review 中に他の操作 (別の worktree での `git config` 等) が変えると、wrapper は変更と判定して exit 5 にする
- 一時的な index に stage できない path (checkout されていない入れ子の repo、読めない未追跡のファイル) が working tree にあると、実行前の記録に失敗し、wrapper は agy を起動せずに exit 1 になる。working tree の内容の比較では、入れ子の repo は gitlink (その repo の HEAD の commit) としてだけ比べる。ignore されていない linked worktree が review の対象の work tree の中にあると、その worktree も入れ子の repo として gitlink で比べるため、その worktree での commit で exit 5 になる
- 大きなリポジトリでは、事後の検知が実行前後に working tree 全体を読むため時間がかかる
- Bash tool が wrapper の実行を background へ移した場合、runner は結果を回収せず `Status: execution-failed` を返す。このとき agy はまだ実行中の可能性がある
- wrapper は agy の JSON 出力の形式 (`status` / `response` / `denied_actions`) と、`-p` を最後に置く引数の制約に合わせて作っている。この形式と制約は agy 1.5.18 (2026-11-27、WSL2) で確認され、2026-11-29 には agy 1.5.20 (WSL2) でも antigravity-advisor の wrapper が同じ形式の応答を受け付けた。macOS での実 agy の動作は未確認

## ファイル構成

| ファイル | 役割 |
|---|---|
| `.claude-plugin/plugin.json` | plugin の manifest |
| `agents/antigravity-reviewer.md` | wrapper を 1 回起動し、agy の回答を検査・正規化して parent-safe な report を返す runner |
| `scripts/run-pre-merge-antigravity-review.sh` | PR の範囲を決めて差分のファイルを作り、agy を git の work tree の外のディレクトリと権限設定で起動して、応答と working tree の変化を検査し、回答の本文を返す wrapper |

## キーワード

`antigravity` `agy` `review` `pre-merge` `gemini`
