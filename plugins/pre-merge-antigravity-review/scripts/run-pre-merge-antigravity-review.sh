#!/bin/bash
# run-pre-merge-antigravity-review.sh
# pre-merge-antigravity-review plugin の review wrapper。antigravity-reviewer subagent が
# foreground の Bash 1 回で起動する。current branch の PR の merge-base から HEAD までの
# 差分をファイルに書いて Antigravity CLI (agy) に read-only で review させ、agy の回答の
# 本文だけを stdout に返す。
#
# ## 使い方
#
#   bash run-pre-merge-antigravity-review.sh
#
# wrapper を起動したときの cwd が属する git の work tree を、review の対象のリポジトリとする。
#
# ## 引数
#
# - 取らない。引数が 1 つ以上あれば agy を起動せず exit 2
#
# ## 環境変数
#
# - ANTIGRAVITY_REVIEW_MODEL: 空または未設定なら agy に --model を渡さず、agy の既定の
#   model を使う。非空なら `^[A-Za-z0-9._-]+$` に一致する場合だけ `--model <値>` として
#   渡し、一致しなければ agy を起動せず exit 2。一致の判定はロケールの影響を受けない
#   よう LC_ALL=C の下で行う (agy・jq・gh には LC_ALL=C を渡さない)
# - TMPDIR: wrapper 専用の一時ディレクトリを `${TMPDIR:-/tmp}` の直下に `mktemp -d` で
#   2 つ作る。1 つは agy の cwd にするディレクトリ (prefix は
#   `pre-merge-antigravity-review-cwd`) で、差分のファイル `changes.diff` だけを置く。
#   もう 1 つ (prefix は `pre-merge-antigravity-review-state`) は agy の stdout / stderr と
#   working tree の記録を置く、agy に渡さないもの。作ったディレクトリが git の work tree の
#   中にある (`git -C <dir> rev-parse --is-inside-work-tree` が成功する、または祖先に
#   `.git` がある) 場合は削除して `/tmp` の直下に作り直し、それでも中なら exit 1。
#   どちらも EXIT trap で削除し、成功・失敗のどちらでも残さない
# - HOME: 権限設定の deny の規則に、`$HOME` の下の認証情報の置き場所を絶対パスで書くために
#   使う。末尾の `/` を除いた論理的な path と、`cd "$HOME" && pwd -P` で得る物理的な path
#   (末尾の `/` を除く) の 2 つを求め、2 つが違えば両方の path で規則を出す。空、`/` で
#   始まらない、または cd できない場合は agy を起動せず exit 1
#
# ## 必要なコマンド
#
# - agy・jq・gh が PATH 上にあること。どれかが無ければ agy を起動せず exit 3。どれが
#   無いのかは stderr のメッセージで区別する
# - git 2.31 以降 (`rev-parse --path-format=absolute` を使う)。PR の範囲の解決、差分の
#   作成、一時ディレクトリの場所の検査、実行前後の比較に使う
#
# ## 処理
#
# wrapper が実行する git コマンドには、`check-ref-format` を含めてすべて
# `GIT_OPTIONAL_LOCKS=0` と `-c core.fsmonitor=false -c core.splitIndex=false
# -c core.hooksPath=/dev/null` を付け、index の更新や fsmonitor のコマンド、hook を起こさない。
# 次の順に進む。括弧の中は、その段で失敗したときの終了コードである。
#
# 1. 引数が無いことを確かめる (2)
# 2. agy・jq・gh が PATH にあることを確かめる (3)
# 3. ANTIGRAVITY_REVIEW_MODEL を検査する (2)
# 4. HOME から、agy に渡す権限設定を組み立てる (1)
# 5. cwd が git の work tree 内かを判定し、リポジトリの toplevel・git-dir・common dir・
#    object ディレクトリを求める。work tree の外なら exit 7。git が無いか判定に失敗したのに
#    cwd の祖先に `.git` がある場合は、work tree の中の可能性があり判定できないため exit 1。
#    toplevel などを求められない場合も exit 1
# 6. `git symbolic-ref --short -q HEAD` で HEAD の branch 名を得る。detached HEAD なら exit 7
# 7. wrapper の cwd で `gh pr view --json number,baseRefName` を実行し、current branch の
#    PR の番号と base branch 名を得る。gh が失敗した場合、`number` が数字だけでできていない
#    場合、`baseRefName` が空・`-` で始まる・`git check-ref-format --branch` を満たさない
#    場合は exit 7
# 8. base の remote-tracking ref `refs/remotes/origin/<baseRefName>` を
#    `git rev-parse --verify -q` で解決する。解決できなければ exit 7。fetch はしない
# 9. `git status --porcelain` (未追跡のファイルを含む) の出力が空でなければ exit 8。
#    git status が失敗したら exit 1
# 10. `git merge-base HEAD refs/remotes/origin/<baseRefName>` で merge-base を求める。
#     失敗したら exit 7
# 11. `git diff --quiet <merge-base> HEAD` が 0 (差分なし) なら exit 9、1 (差分あり) なら
#     続ける。それ以外の終了コードは exit 1
# 12. 2 つの一時ディレクトリを作る (1)
# 13. `git -C <リポジトリのルート> diff --no-ext-diff --no-textconv --no-color --src-prefix=a/ --dst-prefix=b/ <merge-base> HEAD`
#     の出力を、agy の cwd にするディレクトリの `changes.diff` に書く (1)
# 14. 実行前の状態として次の 4 つを記録する (1)
#    - `<git-dir>/config`・`config.worktree`・`hooks/` 配下・`info/` 配下 (`info/refs` を
#      除く) の各ファイルの path と、内容のハッシュ (`git hash-object --no-filters`) と
#      実行権の一覧 (worktree では git-dir と common dir の両方)
#    - HEAD の branch とその commit。`git symbolic-ref -q HEAD` で得る branch 名と、
#      `git rev-parse --verify -q <branch>` で得るその branch の commit。他の ref (別の
#      worktree の branch、stash、remote-tracking branch、tag 等) は比べない
#    - `git status --porcelain=v1 -z --untracked-files=all` の出力
#    - working tree 全体 (ignore されていない未追跡のファイルを含む) の tree OID。
#      一時的な index (`GIT_INDEX_FILE`) と一時的な object ディレクトリ
#      (`GIT_OBJECT_DIRECTORY`。その `info/alternates` に元の object ディレクトリの絶対パスを
#      1 行で書き、読み取り用に参照する。alternates のファイルは 1 行に 1 つの path を書く
#      形式で `:` を区切りとして扱わないため、path に `:` を含む repo でも参照できる) を
#      記録用の一時ディレクトリに置き、`git read-tree HEAD` → `git update-index -q --refresh`
#      → `git add -A` → `git write-tree` で求める。リポジトリの object ディレクトリと本物の
#      index には書き込まない
# 15. agy の cwd にするディレクトリへサブシェルの中で `cd` して (wrapper 自身の cwd は
#     変えない)、次を実行する。`--add-dir` は使わない。`-p` は直後の引数を値に取り、続けて
#     別のフラグを置くとエラーになるため、`-p <prompt>` をフラグ列の最後に置く。
#
#       agy --mode plan --output-format json [--model <model>] \
#         --settings '{"allowNonWorkspaceAccess":true,"permissions":{"deny":["write_file(*)","command(*)","mcp(*)","read_url(*)","execute_url(*)","download_url(*)","read_file(<HOME>/.ssh)","read_file(<HOME>/.gnupg)","read_file(<HOME>/.aws)","read_file(<HOME>/.config)","read_file(<HOME>/.gemini)","read_file(<HOME>/.claude)","read_file(<HOME>/.netrc)","read_file(<HOME>/.git-credentials)","read_file(<HOME>/.docker)","read_file(<HOME>/.kube)"]}}' \
#         --print-timeout 25m -p <prompt>
#
#     agy の stdout と stderr は記録用の一時ディレクトリのファイルに書く。
#     agy は cwd のリポジトリの `.agents/` (hook・MCP・rules・skills) を読み込むため、
#     review の対象のリポジトリではなく git の work tree の外のディレクトリを cwd にする。
#     --settings はこのセッションに限って、ファイルの書き込み・shell の実行・MCP・URL の
#     取得・実行・download と、`$HOME` の下の認証情報の置き場所の読み取りを権限設定で
#     拒否する。`<HOME>` は実行時の `$HOME` から末尾の `/` を除いた論理的な path で、wrapper
#     が jq で JSON の文字列として埋め込む。物理的な path が論理的な path と違う場合は、
#     物理的な path を `<HOME>` に置いた 10 規則を続けて出す。置き場所自体が symlink の
#     場合は、たどった先の path の `read_file(<path>)` を最後に加える。それ以外の部分は
#     固定である。
#     prompt は英語の固定文で、差分のファイルの絶対パス、PR 番号、base branch 名、
#     merge-base と HEAD の commit、リポジトリのルートの絶対パスを含む。prompt は次を
#     指示する:
#     - read-only の code reviewer として振る舞う。shell コマンドを一切実行せず、ファイルの
#       作成・編集・削除もしない。ローカルのファイルを読むツールだけを使う
#     - 差分のファイルを最後の行まで読む (長ければ範囲を分けて読む)
#     - 変更の前後の文脈が必要なら、リポジトリのファイルを絶対パスで読む (一覧・検索の
#       ツールは使えない可能性がある)
#     - この変更が持ち込む correctness のバグ、security の問題、テストの誤りを指摘する。
#       スタイルの好みは指摘しない
#     - 下の「agy に求める回答の形式」だけで答える (前置き・締めの文を書かない)。項目の値は
#       日本語で書く
#     - 計画の承認待ちをせず、実装計画の artifact を作らない
# 16. agy の終了コードに関わらず、終了後に 14 と同じ順で取り直して比較する (5)。
#     `.git` の設定・hook・info が変わっていれば、後続の記録 (git add の実行を含む) を
#     行わずに判定する。取り直しに失敗した場合も変化したものとして扱う
# 17. agy の終了コードが 0 でなければ exit 4
# 18. agy の stdout を jq で検査し、JSON 1 つの完全な成功応答であることを確かめる (6)
# 19. `.response` の本文を stdout に出して exit 0
#
# agy の成功時の stdout は
# `{"conversation_id":str,"status":"SUCCESS","response":str,"duration_seconds":num,"num_turns":int,"usage":{...}}`
# の JSON 1 つである。承認を求めずに拒否された tool の呼び出し (soft-deny) は
# `denied_actions` に記録され、応答は空のまま終わる。deny の規則で拒否された tool の
# 呼び出しは `denied_actions` に記録されない (2026-11-27 agy 1.5.18 / WSL2 で確認)。
#
# ## agy に求める回答の形式
#
# prompt には次の形式を literal に書く。指摘が無いとき:
#
#   Status: pass
#
# 指摘があるとき (finding ごとに `## Finding <番号>` の節を続ける):
#
#   Status: findings
#
#   ## Finding 1
#
#   - Severity: P0 | P1 | P2 | P3
#   - Confidence: high | medium | low
#   - Location: <path>:<line or range>
#   - Cause class: <conceptual cause>
#   - Violated invariant: <expected property>
#   - Impact: <what goes wrong, for which input or state>
#   - Verification: verified | partially-verified | unverified
#   - Fix direction: <conceptual remediation>
#   - Disposition: must-fix-before-merge | may-defer
#
# wrapper は回答の形式を検査しない。形式の検査と finding の正規化は runner が行う。
#
# ## 終了コード
#
# | exit | runner の Failure class | 条件 |
# |---|---|---|
# | 0 | (成功) | 下のいずれにも該当しない。stdout に `.response` の本文だけを出す |
# | 1 | other | 下の表に無い wrapper 内部の失敗 |
# | 2 | invalid-request | 引数がある、または ANTIGRAVITY_REVIEW_MODEL が不正 |
# | 3 | tool-unavailable | agy・jq・gh のどれかが PATH に無い |
# | 4 | agy-failed | agy が非 0 で終了した |
# | 5 | workspace-modified | agy の実行前後で `.git` の設定・hook・info、HEAD の branch とその commit、status、working tree の内容のいずれかが変わった |
# | 6 | incomplete-response | agy の stdout が JSON 1 つでない、`.status` が "SUCCESS" でない、`.denied_actions` が空でない、または `.response` が空 |
# | 7 | pr-resolution | cwd が git の work tree の外、detached HEAD、gh で PR を解決できない、PR の番号か base branch 名が不正、`refs/remotes/origin/<base>` が無い、merge-base を求められない |
# | 8 | dirty-worktree | working tree に未コミットの変更か未追跡のファイルがある |
# | 9 | empty-diff | merge-base から HEAD までの差分が空 |
#
# agy の実行後に複数の条件が同時に成り立つ場合は、5 (workspace-modified) > 4 (agy-failed) > 6 (incomplete-response)
# の順に採用する。exit 1 になる失敗は、HOME が絶対パスでない・cd できない、cwd の祖先に
# `.git` があるのに git が work tree を判定できない、git status の失敗、git diff --quiet の
# 0 と 1 以外の終了コード、一時ディレクトリの作成、work tree の外に一時ディレクトリを
# 作れない、差分のファイルの書き出し、実行前の記録の失敗等である。
#
# ## stdout / stderr
#
# - stdout: exit 0 のときだけ `.response` の本文を出す。それ以外の内容は出さない。
#   0 以外で終了するときは stdout に何も出さない
# - stderr: 成功の経路では何も出さない。失敗のときだけ、`[run-pre-merge-antigravity-review]`
#   を先頭に付けて理由を日本語で出す。gh と agy の stderr はそのまま流さない。agy が
#   失敗したときは、終了コードと agy の stderr の先頭の 1 行 (200 文字まで、制御文字を
#   除く) だけを要約として出す
#
# ## 制約
#
# Linux (WSL2 含む) と macOS (bash 3.2 / BSD ツール) の両方で動くこと。bash 4 以降の
# 拡張 (連想配列等) と GNU 専用のオプションを使わない。mktemp の `-t` は GNU と BSD で
# 意味が違うため使わず、`<root>/<prefix>.XXXXXX` の形のテンプレートを明示する。
# set -u の下で空の配列を展開する箇所は `${arr[@]+"${arr[@]}"}` の形にする (bash 3.2 は
# 空配列の "${arr[@]}" を未定義変数として扱う)。
#
# 本体は未実装である。現在は上の契約のどれも実行せず、stderr に未実装の旨を 1 行出して
# exit 1 で終了する。

set -u

readonly LOG_PREFIX="[run-pre-merge-antigravity-review]"

printf '%s %s\n' "$LOG_PREFIX" "wrapper の本体は未実装です" >&2
exit 1
