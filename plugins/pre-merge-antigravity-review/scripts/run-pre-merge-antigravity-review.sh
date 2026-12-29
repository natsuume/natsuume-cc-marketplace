#!/bin/bash
# run-pre-merge-antigravity-review.sh
# pre-merge-antigravity-review plugin の review wrapper。antigravity-reviewer subagent が
# foreground の Bash 1 回で起動する。current branch の PR の merge-base から HEAD までの
# 差分をファイルに書いて Antigravity CLI (agy) に read-only で review させ、agy の回答の
# 本文だけを stdout に返す。review を終えたら、PR 番号と head の commit を仮の記録として
# git-dir 直下に書く。subagent の lifecycle hook (../hooks/scripts/auto-mark.sh) がこれを
# 検証して正式な記録に昇格し、merge gate (../hooks/scripts/block-pre-merge.sh) がその記録を
# 照合する。
#
# hook (../hooks/scripts/block-bg-antigravity-wrapper.sh) が、antigravity-reviewer 以外から
# の起動と background の起動を deny する。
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
# - git 2.31 以降 (`rev-parse --path-format=absolute` を使う)。PR の範囲の解決、base branch
#   の fetch、差分の作成、一時ディレクトリの場所の検査、実行前後の比較に使う
#
# ## 処理
#
# wrapper が実行する git コマンドには、`check-ref-format` と `fetch` を含めてすべて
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
#    toplevel などを求められない場合も exit 1。続けて、git-dir 直下に残っている前回の記録
#    (`.claude-pre-merge-antigravity-reviewed` と
#    `.claude-pre-merge-antigravity-reviewed.pending`) と結果のファイル
#    (`.claude-pre-merge-antigravity-result`) を削除する (名前は
#    ../hooks/scripts/lib/markers.sh が定める)。削除できなければ、古い記録で
#    merge が通りうるため exit 1
# 6. `git symbolic-ref --short -q HEAD` で HEAD の branch 名を得る。detached HEAD なら exit 7
# 7. wrapper の cwd で `gh pr view --json number,baseRefName,headRefOid,baseRefOid` を実行し、
#    current branch の PR の番号・base branch 名・head の commit・base の commit を得る。
#    gh が失敗した場合、`number` が数字だけでできていない場合、`baseRefName` が空・`-` で
#    始まる・`git check-ref-format --branch` を満たさない場合、`headRefOid` か `baseRefOid`
#    が 40 桁の小文字の 16 進数でない場合は exit 7
# 8. `git rev-parse --verify HEAD` で得るローカルの HEAD の commit が `headRefOid` と違えば
#    exit 7 (取得できない場合も exit 7)。未 push の commit がある場合と、remote の branch が
#    先に進んでいる場合がこれに当たる
# 9. base の remote-tracking ref `refs/remotes/origin/<baseRefName>` が
#    `git rev-parse --verify -q` で解決でき、かつ
#    `git merge-base --is-ancestor <baseRefOid> refs/remotes/origin/<baseRefName>` が成功すれば
#    (PR の base commit が ref に含まれれば) 続ける。そうでなければ
#    `git -c fetch.writeCommitGraph=false -c remote.origin.followRemoteHEAD=never fetch
#    --no-tags --refmap= --no-write-fetch-head --no-prune --recurse-submodules=no
#    --no-auto-maintenance origin +refs/heads/<baseRefName>:refs/remotes/origin/<baseRefName>`
#    を 1 度だけ実行して判定し直す。option は、tag の自動追従・設定済みの fetch の refmap に
#    よる他の ref の更新・FETCH_HEAD の書き込み・prune・submodule への再帰・fetch の後の
#    自動メンテナンス・commit-graph の書き込み・remote の HEAD の追従を止め、書き込むのを
#    取得した object と base の remote-tracking ref だけにするために付ける。fetch の後も
#    満たさなければ exit 7。fetch 自体が失敗しても、満たしていれば続ける (並列に動く他の
#    fetch が同じ ref を先に更新すると、ref の lock の競合でこちらの fetch だけが失敗するため)。
#    fetch は `GIT_TERMINAL_PROMPT=0` と空の標準入力で実行し、認証の入力を待たない。fetch の
#    出力は stderr へ流さず、失敗したときだけ最初の空でない行を要約として出す
# 10. `git status --porcelain --untracked-files=all` の出力が空でなければ exit 8 (利用者の
#     `status.showUntrackedFiles` の設定によらず未追跡のファイルを数える)。git status が
#     失敗したら exit 1
# 11. `git merge-base <head> <baseRefOid>` で merge-base を求める。remote-tracking ref は、
#     base branch の実際の履歴と食い違うことがある (force-push の後に fetch していない場合
#     など) ため、基準にしない。失敗したら exit 7。11〜14 の `<head>` は、8 で PR の head と照合した commit である
#     (HEAD を名前で解決し直さない)
# 12. `git diff --quiet --no-ext-diff --no-textconv --ignore-submodules=none <merge-base> <head> --`
#     が 0 (差分なし) なら exit 9、1 (差分あり) なら続ける。それ以外の終了コードは exit 1。
#     14 と同じく external diff・textconv を使わず、利用者の設定で submodule の変更を隠さず、
#     判定と差分のファイルを同じ基準にする。続けて、merge-base から <head> までの
#     変更がテキスト系文書だけ
#     (../hooks/scripts/lib/text-paths.sh の is_text_only_range_in。
#     merge gate も同じ関数で判定して記録を求めない) なら、agy を起動せず、記録も書かずに、
#     stdout に `Review skipped: text-only changes` の 1 行を出して exit 0
# 13. 2 つの一時ディレクトリを作る (1)
# 14. `git -C <リポジトリのルート> diff --no-ext-diff --no-textconv --no-color --ignore-submodules=none --src-prefix=a/ --dst-prefix=b/ <merge-base> <head> --`
#     の出力を、agy の cwd にするディレクトリの `changes.diff` に書く (1)。12 と 14 で revision
#     の後に `--` を置くのは、revision と同じ名前のファイルがあっても引数が曖昧にならないようにするため
# 15. 実行前の状態として次の 4 つを記録する (1)
#    - `<git-dir>/config`・`config.worktree`・`hooks/` 配下・`info/` 配下 (`info/refs` を
#      除く) の各ファイルの path と、内容のハッシュ (`git hash-object --no-filters`) と
#      実行権の一覧 (worktree では git-dir と common dir の両方)
#    - HEAD の branch とその commit。`git symbolic-ref -q HEAD` で得る branch 名と、
#      `git rev-parse --verify -q <branch>` で得るその branch の commit。HEAD が branch を
#      指さなくなった場合は `git rev-parse --verify -q HEAD` で得る HEAD の commit だけを
#      記録する。他の ref (別の worktree の branch、stash、remote-tracking branch、tag 等) は
#      比べない
#    - `git status --porcelain=v1 -z --untracked-files=all` の出力
#    - working tree 全体 (ignore されていない未追跡のファイルを含む) の tree OID。
#      一時的な index (`GIT_INDEX_FILE`) と一時的な object ディレクトリ
#      (`GIT_OBJECT_DIRECTORY`。その `info/alternates` に元の object ディレクトリの絶対パスを
#      1 行で書き、読み取り用に参照する。alternates のファイルは 1 行に 1 つの path を書く
#      形式で `:` を区切りとして扱わないため、path に `:` を含む repo でも参照できる) を
#      記録用の一時ディレクトリに置き、`git read-tree HEAD` → `git update-index -q --refresh`
#      → `git add -A` → `git write-tree` で求める。リポジトリの object ディレクトリと本物の
#      index には書き込まない
#    記録した HEAD が branch を指していないか、その commit が 8 で照合した commit と違えば
#    exit 7、記録した status が空でなければ exit 8 (照合から記録までの間に別の操作で HEAD や
#    working tree が変わった場合。agy は起動しない)
# 16. agy の cwd にするディレクトリへサブシェルの中で `cd` して (wrapper 自身の cwd は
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
#     - 下の「agy に求める回答の形式」だけで答える (前置き・締めの文を書かない)。Cause class・
#       Violated invariant・Impact・Fix direction の値は日本語で書き、Status・Severity・
#       Confidence・Verification・Disposition は示した英語の値の 1 つを訳さずに書く。Location
#       はリポジトリの path と行 (範囲) で書く
#     - 計画の承認待ちをせず、実装計画の artifact を作らない
# 17. agy の終了コードに関わらず、終了後に 15 と同じ順で取り直して比較する (5)。
#     `.git` の設定・hook・info が変わっていれば、後続の記録 (git add の実行を含む) を
#     行わずに判定する。取り直しに失敗した場合も変化したものとして扱う
# 18. agy の終了コードが 0 でなければ exit 4
# 19. agy の stdout を jq で検査し、JSON 1 つの完全な成功応答であることを確かめる (6)
# 20. 仮の記録 `.claude-pre-merge-antigravity-reviewed.pending` を git-dir 直下に書く (1)。
#     1 行目が `pr=<PR 番号>`、2 行目が `head=<8 で照合した commit>` で、同じディレクトリの
#     一時ファイルから rename して置く。実行後の比較 (17) で、HEAD と working tree が
#     変わっていないことは確かめてある
# 21. `.response` の本文を stdout に出して exit 0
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
# | 0 | (成功) | 下のいずれにも該当しない。stdout に `.response` の本文だけを出す。文書だけの PR では `Review skipped: text-only changes` の 1 行だけを出す |
# | 1 | other | 下の表に無い wrapper 内部の失敗 |
# | 2 | invalid-request | 引数がある、または ANTIGRAVITY_REVIEW_MODEL が不正 |
# | 3 | tool-unavailable | agy・jq・gh のどれかが PATH に無い |
# | 4 | agy-failed | agy が非 0 で終了した (agy の cwd にするディレクトリに移れなかった場合を含む) |
# | 5 | workspace-modified | agy の実行前後で `.git` の設定・hook・info、HEAD の branch とその commit、status、working tree の内容のいずれかが変わった、または実行後の状態を記録できなかった |
# | 6 | incomplete-response | agy の stdout が JSON 1 つでない、`.status` が "SUCCESS" でない、`.denied_actions` が空でない、または `.response` が文字列でないか空 |
# | 7 | pr-resolution | cwd が git の work tree の外、detached HEAD、gh で PR を解決できない、PR の番号・base branch 名・head と base の commit が不正、ローカルの HEAD の commit を得られないか PR の head と違う、base branch の fetch の失敗 (ref が PR の base commit を含む場合を除く)、fetch の後も `refs/remotes/origin/<base>` を解決できないか PR の base commit を含まない、merge-base を求められない、実行前の記録の後に HEAD の commit が照合した commit と違う |
# | 8 | dirty-worktree | working tree に未コミットの変更か未追跡のファイルがある (実行前の記録の後にできた場合を含む) |
# | 9 | empty-diff | merge-base から HEAD までの差分が空 |
#
# agy の実行後に複数の条件が同時に成り立つ場合は、5 (workspace-modified) > 4 (agy-failed) > 6 (incomplete-response)
# の順に採用する。exit 1 になる失敗は、HOME が絶対パスでない・cd できない、cwd の祖先に
# `.git` があるのに git が work tree を判定できない、git status の失敗、git diff --quiet の
# 0 と 1 以外の終了コード、一時ディレクトリの作成、work tree の外に一時ディレクトリを
# 作れない、差分のファイルの書き出し、実行前の記録の失敗、git-dir 直下の review の記録の
# 削除と書き込みの失敗等である。
#
# ## stdout / stderr
#
# - stdout: exit 0 のときだけ、`.response` の本文か、文書だけの PR での skip の 1 行を出す。
#   それ以外の内容は出さない。
#   0 以外で終了するときは stdout に何も出さない
# - stderr: 成功の経路では何も出さない。失敗のときだけ、`[run-pre-merge-antigravity-review]`
#   を先頭に付けて理由を日本語で出す。gh・git fetch・agy の出力はそのまま流さない。git fetch
#   と agy が失敗したときは、その出力の最初の空でない行 (200 文字まで、制御文字を除く) だけを
#   要約として出す。agy の場合は終了コードも出す
#
# ## 結果のファイル
#
# git-dir 直下の `.claude-pre-merge-antigravity-result` に、終了するときに結果を書く。1 行目が
# `exit=<終了コード>` で、終了コードが 0 なら 2 行目以降に stdout に出したものと同じ内容が続く。
# 0 以外なら、2 行目に stderr に出した失敗の理由を書く (signal で終わった場合は理由が無い)。
#
# Claude Code は、background subagent の foreground の Bash を、timeout の前でも 3 分で background
# へ移すことがある。その場合も runner が終了を知って結果を読めるようにするためのファイルである。
#
# - 前回のファイルは起動時に消し、実行中は `running=<実行の識別子>` の 1 行だけのファイルを置く
# - どちらの内容も、同じディレクトリの一時ファイルから rename して置く。`exit=` の行があれば
#   内容は書き終わっている
# - 終了時に自分の `running=` の行が残っていなければ、後から review が起動されているため、
#   結果も仮の記録も書かない (仮の記録を書く前なら exit 1)
# - 終了後のファイルは、次の review の起動時まで残る
# - git-dir を求める前 (処理の 5 より前) に失敗した場合は書かない
# - SIGKILL などで EXIT trap が動かずに終わった場合は、`running=` の行が残る
# - 結果の書き込みに失敗しても終了コードは変えない
#
# ## 制約
#
# Linux (WSL2 含む) と macOS (bash 3.2 / BSD ツール) の両方で動くこと。bash 4 以降の
# 拡張 (連想配列等) と GNU 専用のオプションを使わない。mktemp の `-t` は GNU と BSD で
# 意味が違うため使わず、`<root>/<prefix>.XXXXXX` の形のテンプレートを明示する。
# set -u の下で空の配列を展開する箇所は `${arr[@]+"${arr[@]}"}` の形にする (bash 3.2 は
# 空配列の "${arr[@]}" を未定義変数として扱う)。

set -u

readonly LOG_PREFIX="[run-pre-merge-antigravity-review]"
# 権限設定で常に拒否する操作 (書き込み・shell・MCP・URL の取得・実行・download) の規則。
readonly FIXED_DENY_RULES_JSON='["write_file(*)","command(*)","mcp(*)","read_url(*)","execute_url(*)","download_url(*)"]'
# 読み取りを拒否する、$HOME の下の認証情報の置き場所。
readonly CREDENTIAL_LOCATIONS_JSON='[".ssh",".gnupg",".aws",".config",".gemini",".claude",".netrc",".git-credentials",".docker",".kube"]'
readonly PRINT_TIMEOUT="25m"
readonly FALLBACK_TEMPORARY_ROOT="/tmp"
readonly DIFF_FILE_NAME="changes.diff"
# 文書だけの PR で、agy を起動せずに終わるときの stdout の 1 行。
readonly SKIPPED_OUTPUT="Review skipped: text-only changes"

HOOK_LIBRARY_DIRECTORY="$(cd "$(dirname "${BASH_SOURCE[0]}")/../hooks/scripts/lib" 2> /dev/null && pwd)"

agy_directory=""
state_directory=""
created_directory=""
repository_root=""
git_directory=""
git_common_directory=""
object_directory=""
pending_record=""
result_file=""
result_file_temporary=""
failure_reason=""
run_marker="running=$$-$(date +%s)-$RANDOM"
review_skipped=0
pending_record_temporary=""

log() {
  printf '%s %s\n' "$LOG_PREFIX" "$1" >&2
}

fail() {
  failure_reason=$2
  log "$2"
  exit "$1"
}

remove_temporary_files() {
  if [ -n "$result_file_temporary" ]; then
    rm -f "$result_file_temporary"
  fi
  if [ -n "$pending_record_temporary" ]; then
    rm -f "$pending_record_temporary"
  fi
  if [ -n "$agy_directory" ]; then
    rm -rf "$agy_directory"
  fi
  if [ -n "$state_directory" ]; then
    rm -rf "$state_directory"
  fi
}

# 結果のファイルに、この実行の印が残っていないか。後から起動された review は、この印を消して
# 自分の印を置く。
is_superseded() {
  [ "$(sed -n '1p' "$result_file" 2> /dev/null)" != "$run_marker" ]
}

# この実行の印を結果のファイルに書く。
mark_running() {
  result_file_temporary=$(mktemp "$result_file.XXXXXX" 2> /dev/null) || return 1
  printf '%s\n' "$run_marker" > "$result_file_temporary" || return 1
  mv -f "$result_file_temporary" "$result_file" 2> /dev/null || return 1
  result_file_temporary=""
}

# 終了コードと、stdout に出した本文か失敗の理由を結果のファイルに書く。書けなくても終了コードは変えない。
# $1: 終了コード
write_result() {
  [ -n "$result_file" ] || return 0
  ! is_superseded || return 0
  if [ -n "$result_file_temporary" ]; then
    rm -f "$result_file_temporary"
  fi
  result_file_temporary=$(mktemp "$result_file.XXXXXX" 2> /dev/null) || return 0
  if {
    printf 'exit=%s\n' "$1"
    if [ "$1" -eq 0 ]; then
      if [ "$review_skipped" -eq 1 ]; then
        printf '%s\n' "$SKIPPED_OUTPUT"
      else
        cat "$state_directory/response"
      fi
    elif [ -n "$failure_reason" ]; then
      printf '%s\n' "$failure_reason"
    fi
  } > "$result_file_temporary" 2> /dev/null; then
    mv -f "$result_file_temporary" "$result_file" 2> /dev/null
  fi
  rm -f "$result_file_temporary"
}

# EXIT trap。結果の本文は一時ディレクトリにあるため、削除する前に書く。
# $1: 終了コード
finish() {
  write_result "$1"
  remove_temporary_files
}

# wrapper が実行する git コマンドの共通形。index の更新・fsmonitor のコマンド・split index
# の共有ファイルの書き込みを起こさない。一時的な index への書き込みでも git は
# post-index-change の hook を起動するため、hook の置き場所を /dev/null にして hook を止める。
run_git() {
  GIT_OPTIONAL_LOCKS=0 git -c core.fsmonitor=false -c core.splitIndex=false \
    -c core.hooksPath=/dev/null "$@"
}

# 一時的な index と object ディレクトリで、review の対象のリポジトリに対して git を実行する。
# リポジトリの object ディレクトリは、一時的な object ディレクトリの info/alternates から
# 読み取り用に参照する。
# $1: index のファイル、$2: object ディレクトリ、以降: git の引数
run_git_with_temporary_index() {
  local index_file=$1 objects=$2
  shift 2
  GIT_INDEX_FILE=$index_file GIT_OBJECT_DIRECTORY=$objects GIT_OPTIONAL_LOCKS=0 \
    git -c core.fsmonitor=false -c core.splitIndex=false -c core.hooksPath=/dev/null \
    -C "$repository_root" "$@"
}

# 値が model 名として使える文字 (英数字と . _ -) だけでできているか。ロケールによって
# 文字範囲の解釈が変わらないよう、LC_ALL=C の subshell の中で判定する。
is_valid_model_name() {
  (
    LC_ALL=C
    case $1 in
      '' | *[!A-Za-z0-9._-]*) exit 1 ;;
    esac
    exit 0
  )
}

# 値が 1 文字以上の数字だけでできているか。LC_ALL=C の subshell の中で判定する。
is_all_digits() {
  (
    LC_ALL=C
    case $1 in
      '' | *[!0-9]*) exit 1 ;;
    esac
    exit 0
  )
}

# 値が 40 桁の小文字の 16 進数 (SHA-1 の commit の名前) か。LC_ALL=C の subshell の中で判定する。
is_full_commit_name() {
  (
    LC_ALL=C
    name=$1
    [ "${#name}" -eq 40 ] || exit 1
    case $name in
      *[!0-9a-f]*) exit 1 ;;
    esac
    exit 0
  )
}

# $1 の末尾の `/` をすべて除いて出す。`/` だけでできている場合は空になる。
without_trailing_slashes() {
  local path=$1
  while [ "${path%/}" != "$path" ]; do
    path=${path%/}
  done
  printf '%s' "$path"
}

# $1 の path が symlink なら、symlink をたどった先の絶対パスを 1 行で出す。symlink で
# なければ何も出さない。readlink -f は macOS の古い版に無いため、readlink を繰り返して
# たどる。先がディレクトリなら symlink を解決した物理的な path に、それ以外なら親
# ディレクトリを解決した path に名前を付けた path にする (先が存在しなければ、たどった
# path のまま)。
resolve_symlinked_location() {
  local path=$1 target directory hops=0
  [ -L "$path" ] || return 0
  while [ -L "$path" ] && [ "$hops" -lt 40 ]; do
    target=$(readlink "$path") || return 0
    case $target in
      /*) path=$target ;;
      *) path=$(dirname "$path")/$target ;;
    esac
    hops=$((hops + 1))
  done
  if [ -d "$path" ]; then
    if directory=$(cd "$path" 2> /dev/null && pwd -P); then
      path=$directory
    fi
  elif directory=$(cd "$(dirname "$path")" 2> /dev/null && pwd -P); then
    path=$directory/$(basename "$path")
  fi
  without_trailing_slashes "$path"
  printf '\n'
}

# 認証情報の置き場所のうち symlink のものについて、たどった先の path を JSON の文字列の
# 配列として 1 行で出す。$1, $2: home ディレクトリの論理的な path と物理的な path。
symlinked_credential_targets_json() {
  local home name
  for home in "$1" "$2"; do
    while IFS= read -r name; do
      resolve_symlinked_location "$home/$name"
    done < <(printf '%s' "$CREDENTIAL_LOCATIONS_JSON" | jq -r '.[]')
  done | LC_ALL=C sort -u | jq -R . | jq -s -c .
}

# agy に --settings で渡す権限設定の JSON を、空白を含まない 1 行で stdout に出す。
# 認証情報の置き場所は、$1 (home ディレクトリの論理的な path) を前に付けた
# `read_file(<path>)` の deny の規則にする。$2 (物理的な path) が $1 と違う場合は、$2 を
# 前に付けた規則を続けて出す。$3 (置き場所の symlink をたどった先の path の JSON 配列) の
# うち、ここまでの規則と重ならないものの規則を最後に出す。値の JSON のエスケープは jq に
# 任せる。
build_permission_settings() {
  jq -n -c --arg logical "$1" --arg physical "$2" \
    --argjson targets "$3" \
    --argjson fixed "$FIXED_DENY_RULES_JSON" \
    --argjson credentials "$CREDENTIAL_LOCATIONS_JSON" '
    ([$logical] + (if $physical == $logical then [] else [$physical] end)) as $homes
    | [$homes[] as $home | $credentials[] | "read_file(" + $home + "/" + . + ")"] as $home_rules
    | [$targets[] | "read_file(" + . + ")" | select(. as $rule | ($home_rules | index($rule)) == null)] as $target_rules
    | {
        allowNonWorkspaceAccess: true,
        permissions: {
          deny: ($fixed + $home_rules + $target_rules)
        }
      }' 2> /dev/null
}

git_is_available() {
  command -v git > /dev/null 2>&1
}

# 絶対パスのディレクトリ $1 か、その祖先のどれかに `.git` があるか。git の設定によらない。
has_git_entry_in_ancestors() {
  local directory=$1
  while :; do
    if [ -e "$directory/.git" ]; then
      return 0
    fi
    if [ "$directory" = "/" ]; then
      return 1
    fi
    directory=$(dirname "$directory")
  done
}

# wrapper の cwd が git の work tree 内か。
# 戻り値: 0 work tree 内、1 work tree の外、2 git が無いか git の判定が失敗したのに祖先に
# `.git` がある (git が無い、所有者の検査による拒否、壊れた gitdir の指定など、判定できない
# work tree の中の可能性がある)
classify_cwd_work_tree() {
  local answer cwd
  if git_is_available && answer=$(run_git rev-parse --is-inside-work-tree 2> /dev/null); then
    [ "$answer" = "true" ] && return 0
    return 1
  fi
  cwd=$(pwd -P) || return 2
  if has_git_entry_in_ancestors "$cwd"; then
    return 2
  fi
  return 1
}

# 絶対パスのディレクトリ $1 が git の管理下にあるか。git の判定に加え、git の設定に
# よらず祖先に `.git` があるかも見る。
is_under_git_management() {
  local directory=$1
  if git_is_available && run_git -C "$directory" rev-parse --is-inside-work-tree > /dev/null 2>&1; then
    return 0
  fi
  has_git_entry_in_ancestors "$directory"
}

# git の work tree の外に一時ディレクトリを作り、その絶対パスを created_directory に入れる。
# `${TMPDIR:-/tmp}` で作ったものが git の管理下なら削除して /tmp で作り直す。
# 戻り値: 0 成功、1 作成の失敗、2 どちらの場所でも git の管理下になった
create_directory_outside_work_tree() {
  local prefix=$1 root raw absolute
  created_directory=""
  for root in "${TMPDIR:-/tmp}" "$FALLBACK_TEMPORARY_ROOT"; do
    raw=$(mktemp -d "$root/$prefix.XXXXXX") || return 1
    if ! absolute=$(cd "$raw" && pwd -P); then
      rm -rf "$raw"
      return 1
    fi
    if ! is_under_git_management "$absolute"; then
      created_directory=$absolute
      return 0
    fi
    rm -rf "$raw"
  done
  return 2
}

# $1 の役割の一時ディレクトリを作り、失敗したら exit 1 で終える。
create_private_directory_or_fail() {
  local status=0
  create_directory_outside_work_tree "$1" || status=$?
  case $status in
    0) ;;
    2) fail 1 "git の work tree の外に一時ディレクトリを作れません (TMPDIR と /tmp のどちらも git の管理下です)" ;;
    *) fail 1 "一時ディレクトリを作成できません (${TMPDIR:-/tmp})" ;;
  esac
}

# review の対象のリポジトリの toplevel・git-dir・common dir・object ディレクトリを求める。
prepare_git_context() {
  repository_root=$(run_git rev-parse --show-toplevel) || return 1
  git_directory=$(run_git rev-parse --absolute-git-dir) || return 1
  git_common_directory=$(run_git rev-parse --path-format=absolute --git-common-dir) || return 1
  object_directory=$(run_git rev-parse --path-format=absolute --git-path objects) || return 1
  [ -n "$repository_root" ] && [ -n "$git_directory" ] && [ -n "$git_common_directory" ] && [ -n "$object_directory" ]
}

# git-dir 直下に残っている前回の review の記録と結果を消し、仮の記録と結果の path を決める。
discard_previous_records() {
  local final_record previous_result
  final_record=$(antigravity_final_record_path "$git_directory") || return 1
  pending_record=$(antigravity_pending_record_path "$git_directory") || return 1
  previous_result=$(antigravity_result_path "$git_directory") || return 1
  rm -f "$final_record" "$pending_record" "$previous_result" 2> /dev/null || return 1
  result_file=$previous_result
  mark_running
}

# 仮の記録を書く。読み手が書きかけの内容を見ないよう、同じディレクトリの一時ファイルから
# rename して置く。
write_pending_record() {
  pending_record_temporary=$(mktemp "$pending_record.XXXXXX" 2> /dev/null) || return 1
  printf 'pr=%s\nhead=%s\n' "$pr_number" "$local_head" > "$pending_record_temporary" || return 1
  mv -f "$pending_record_temporary" "$pending_record" 2> /dev/null || return 1
  pending_record_temporary=""
}

# PR の base commit と $1 (head の commit) の merge-base から $1 までの変更がテキスト系文書だけ
# か。merge gate も同じ 2 つの commit で判定する。lib は git を直接
# 呼ぶため、subshell の中で git を wrapper の共通形に置き換えてから呼ぶ。
is_text_only_review_range() {
  (
    git() {
      GIT_OPTIONAL_LOCKS=0 command git -c core.fsmonitor=false -c core.splitIndex=false \
        -c core.hooksPath=/dev/null "$@"
    }
    is_text_only_range_in "$repository_root" "$base_commit" "$1"
  )
}

# gh の応答の JSON から $1 のキーの値を文字列で出す。値が無い・null・false の場合と、
# JSON の object でない場合は何も出さない。
pr_field() {
  printf '%s' "$pr_json" | jq -r --arg key "$1" '.[$key] // empty | tostring' 2> /dev/null
}

# PR の base commit が base の remote-tracking ref から到達できるか (ref が無い場合は偽)。
base_commit_is_in_remote_tracking_ref() {
  run_git -C "$repository_root" rev-parse --verify -q "$base_ref" > /dev/null 2>&1 || return 1
  run_git -C "$repository_root" merge-base --is-ancestor "$base_commit" "$base_ref" > /dev/null 2>&1
}

# 標準入力の最初の空白でない行を、制御文字を除いて 200 文字までに切り詰めて出す。
first_line_summary() {
  sed -n '/[^[:space:]]/{p;q;}' | tr -d '\000-\010\013-\037' | cut -c 1-200
}

# `.git` の設定・hook・info の各ファイルの path・種類・内容のハッシュを $1.control に書く。
# ハッシュは work tree の外 (記録用の一時ディレクトリ) で求め、リポジトリの設定を読まない。
# info/refs は repack (auto gc を含む) が update-server-info で ref の一覧に書き直すため、
# 別の worktree の commit や fetch の後にも変わる。git の挙動に関わらないので比べない。
record_control_files() {
  local directory entry file hash mode
  for directory in "$git_directory" "$git_common_directory"; do
    for entry in config config.worktree hooks info; do
      if [ -e "$directory/$entry" ] || [ -L "$directory/$entry" ]; then
        find "$directory/$entry" ! -type d -print 2> /dev/null
      fi
    done
  done | LC_ALL=C sort -u > "$1.control-paths"
  : > "$1.control"
  while IFS= read -r file; do
    case $file in
      "$git_directory/info/refs" | "$git_common_directory/info/refs") continue ;;
    esac
    if [ -L "$file" ]; then
      printf 'link %s %s\n' "$file" "$(readlink "$file")" >> "$1.control"
    elif [ -f "$file" ]; then
      hash=$(run_git -C "$state_directory" hash-object --no-filters -- "$file") || return 1
      mode=plain
      if [ -x "$file" ]; then
        mode=executable
      fi
      printf 'file %s %s %s\n' "$file" "$mode" "$hash" >> "$1.control"
    else
      printf 'other %s\n' "$file" >> "$1.control"
    fi
  done < "$1.control-paths"
}

# HEAD の branch 名とその branch の commit を $1.refs に書く。HEAD が branch を指していない
# ときは HEAD の commit だけを書く。別の worktree の commit・stash・fetch で変わる他の ref は
# 書かない。symbolic-ref は HEAD が branch を指していないとき、rev-parse は commit の無い
# branch のとき 1 で終わり、どちらも git の異常のときは 128 で終わるため、1 より大きい
# 終了コードだけを記録の失敗とする。
record_refs() {
  local branch commit status=0
  branch=$(run_git -C "$repository_root" symbolic-ref -q HEAD 2> /dev/null) || status=$?
  [ "$status" -le 1 ] || return 1
  status=0
  if [ -n "$branch" ]; then
    commit=$(run_git -C "$repository_root" rev-parse --verify -q "$branch" 2> /dev/null) || status=$?
    [ "$status" -le 1 ] || return 1
    printf 'branch %s %s\n' "$branch" "$commit" > "$1.refs"
  else
    commit=$(run_git -C "$repository_root" rev-parse --verify -q HEAD 2> /dev/null) || status=$?
    [ "$status" -le 1 ] || return 1
    printf 'detached %s\n' "$commit" > "$1.refs"
  fi
}

record_status() {
  run_git -C "$repository_root" status --porcelain=v1 -z --untracked-files=all > "$1.status" 2> /dev/null
}

# working tree 全体の tree OID を $1.tree に書く。index と object は $1.index / $1.objects
# (記録用の一時ディレクトリ) に置き、リポジトリの object ディレクトリと index は変えない。
# HEAD の commit があることは処理の 8 で確かめている。
record_tree() {
  local index_file="$1.index" objects="$1.objects"
  mkdir "$objects" "$objects/info" || return 1
  # alternates のファイルは 1 行に 1 つの path を書く形式で、`:` を区切りとして扱わない。
  printf '%s\n' "$object_directory" > "$objects/info/alternates" || return 1
  run_git_with_temporary_index "$index_file" "$objects" read-tree HEAD > /dev/null 2>&1 || return 1
  # 内容が変わっていないファイルの stat 情報を埋め、add で object を書かせないようにする。
  # 変わったファイルがあると非 0 で終わるため、終了コードは見ない。
  run_git_with_temporary_index "$index_file" "$objects" update-index -q --refresh > /dev/null 2>&1
  run_git_with_temporary_index "$index_file" "$objects" add -A > /dev/null 2>&1 || return 1
  run_git_with_temporary_index "$index_file" "$objects" write-tree > "$1.tree" 2> /dev/null
}

record_workspace_state() {
  record_control_files "$1" && record_refs "$1" && record_status "$1" && record_tree "$1"
}

# 実行後の状態を記録しながら実行前と比べ、変化があれば exit 5 で終える。
# `.git` の設定・hook・info が変わっていれば、git add を実行する前に終える。
fail_if_workspace_changed() {
  local before="$state_directory/before" after="$state_directory/after"
  record_control_files "$after" ||
    fail 5 "実行後の .git の設定・hook・info を記録できないため、変更されたものとして扱います"
  cmp -s "$before.control" "$after.control" ||
    fail 5 "agy の実行中に .git の設定・hook・info が変わりました"
  record_refs "$after" ||
    fail 5 "実行後の HEAD の branch とその commit を記録できないため、変更されたものとして扱います"
  cmp -s "$before.refs" "$after.refs" ||
    fail 5 "agy の実行中に HEAD の branch またはその commit が変わりました。git status と git log で変更を確認してください"
  record_status "$after" ||
    fail 5 "実行後の working tree の状態を記録できないため、変更されたものとして扱います"
  cmp -s "$before.status" "$after.status" ||
    fail 5 "agy の実行中に working tree の状態が変わりました。git status で変更を確認してください"
  record_tree "$after" ||
    fail 5 "実行後の working tree の内容を記録できないため、変更されたものとして扱います"
  cmp -s "$before.tree" "$after.tree" ||
    fail 5 "agy の実行中に working tree のファイルの内容が変わりました。git diff で変更を確認してください"
}

# agy の stdout が JSON 1 つの完全な成功応答か。
is_complete_response() {
  jq -e -s '
    length == 1
    and (.[0] | type == "object")
    and .[0].status == "SUCCESS"
    and ((.[0].denied_actions // []) | type == "array" and length == 0)
    and (.[0].response | type == "string" and length > 0)
  ' "$1" > /dev/null 2>&1
}

trap 'finish "$?"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# --- 引数 ---
if [ "$#" -ne 0 ]; then
  fail 2 "引数は取りません (指定された数: $#)"
fi

# --- hook と共有する lib ---
# shellcheck source=../hooks/scripts/lib/markers.sh
source "$HOOK_LIBRARY_DIRECTORY/markers.sh" 2> /dev/null ||
  fail 1 "plugin の hooks/scripts/lib/markers.sh を読み込めません。plugin を再インストールしてください"
# shellcheck source=../hooks/scripts/lib/text-paths.sh
source "$HOOK_LIBRARY_DIRECTORY/text-paths.sh" 2> /dev/null ||
  fail 1 "plugin の hooks/scripts/lib/text-paths.sh を読み込めません。plugin を再インストールしてください"

# --- 必要なコマンド ---
if ! command -v agy > /dev/null 2>&1; then
  fail 3 "agy (Antigravity CLI) が PATH にありません。agy を install してログインしてください"
fi
if ! command -v jq > /dev/null 2>&1; then
  fail 3 "jq が PATH にありません。agy と gh の応答を検査するために jq を install してください"
fi
if ! command -v gh > /dev/null 2>&1; then
  fail 3 "gh (GitHub CLI) が PATH にありません。current branch の PR を解決するために gh を install して認証してください"
fi

# --- model ---
model=${ANTIGRAVITY_REVIEW_MODEL:-}
model_args=()
if [ -n "$model" ]; then
  if ! is_valid_model_name "$model"; then
    fail 2 "ANTIGRAVITY_REVIEW_MODEL には英数字と . _ - だけでできた model 名を指定してください"
  fi
  model_args=(--model "$model")
fi

# --- 権限設定 ---
home_directory=${HOME:-}
case $home_directory in
  /*) ;;
  *) fail 1 "HOME が絶対パスでないため、認証情報の置き場所の読み取りを拒否する権限設定を作れません" ;;
esac
# symlink を含む HOME では agy が見る path と規則の path が食い違いうるため、論理的な path
# と物理的な path の両方で規則を出す。
physical_home=$(cd "$home_directory" 2> /dev/null && pwd -P) ||
  fail 1 "HOME のディレクトリに移動できないため、認証情報の置き場所の読み取りを拒否する権限設定を作れません"
logical_home=$(without_trailing_slashes "$home_directory")
physical_home=$(without_trailing_slashes "$physical_home")
credential_targets=$(symlinked_credential_targets_json "$logical_home" "$physical_home") ||
  fail 1 "認証情報の置き場所の symlink の先を調べられません"
permission_settings=$(build_permission_settings "$logical_home" "$physical_home" "$credential_targets") ||
  fail 1 "agy に渡す権限設定を jq で作れません"

# --- review の対象のリポジトリ ---
cwd_work_tree=0
classify_cwd_work_tree || cwd_work_tree=$?
case $cwd_work_tree in
  0)
    prepare_git_context || fail 1 "review の対象の git リポジトリの情報を取得できません (git 2.31 以降が必要です)"
    ;;
  2)
    fail 1 "cwd の祖先に .git がありますが、git が work tree を判定できません (git が無い、所有者の検査による拒否など)。working tree の変化を検知できないため、agy を起動しません"
    ;;
  *)
    fail 7 "cwd が git の work tree の外です。PR の branch を checkout した work tree の中で起動してください"
    ;;
esac

# --- 前回の記録 ---
discard_previous_records ||
  fail 1 "git-dir 直下の review の記録を、削除または初期化できません (${git_directory})"

# --- branch ---
branch_status=0
branch=$(run_git symbolic-ref --short -q HEAD 2> /dev/null) || branch_status=$?
case $branch_status in
  0) ;;
  1) fail 7 "HEAD が branch を指していません (detached HEAD)。PR の branch に切り替えてから起動してください" ;;
  *) fail 1 "HEAD の branch 名を取得できません" ;;
esac

# --- PR ---
if ! pr_json=$(gh pr view --json number,baseRefName,headRefOid,baseRefOid 2> /dev/null); then
  fail 7 "current branch (${branch}) の PR を gh で解決できません。PR の有無と gh の認証を確認してください"
fi
pr_number=$(pr_field number) || pr_number=""
base_name=$(pr_field baseRefName) || base_name=""
head_commit=$(pr_field headRefOid) || head_commit=""
base_commit=$(pr_field baseRefOid) || base_commit=""
is_all_digits "$pr_number" ||
  fail 7 "gh の応答の PR の番号が数字だけでできていません"
case $base_name in
  '') fail 7 "gh の応答に PR の base branch 名がありません" ;;
  -*) fail 7 "PR の base branch 名が - で始まっています。git のオプションとして解釈される値は受け付けません" ;;
esac
run_git check-ref-format --branch "$base_name" > /dev/null 2>&1 ||
  fail 7 "PR の base branch 名が git の branch 名の規則を満たしません"
is_full_commit_name "$head_commit" ||
  fail 7 "gh の応答の PR の head の commit が 40 桁の小文字の 16 進数ではありません"
is_full_commit_name "$base_commit" ||
  fail 7 "gh の応答の PR の base の commit が 40 桁の小文字の 16 進数ではありません"
base_ref="refs/remotes/origin/${base_name}"

# --- ローカルの HEAD と PR の head ---
local_head=$(run_git rev-parse --verify HEAD 2> /dev/null) ||
  fail 7 "ローカルの HEAD の commit を取得できません"
if [ "$local_head" != "$head_commit" ]; then
  fail 7 "ローカルの HEAD (${local_head}) が PR #${pr_number} の head (${head_commit}) と違います。未 push の commit があれば push し、remote の branch が先に進んでいれば pull してから起動してください"
fi

# --- base ---
# PR の base commit がローカルの remote-tracking ref に含まれなければ、1 度だけ fetch して
# 判定し直す。refspec を明示するのは、single-branch の clone などでも完全な名前の ref を
# 更新するため。tag の自動追従・設定済みの fetch の refmap による他の ref の更新・FETCH_HEAD
# の書き込み・prune・submodule への再帰・fetch の後の自動メンテナンス・commit-graph の
# 書き込み・remote の HEAD の追従 (git 2.48 以降で refs/remotes/origin/HEAD を作る) を止め、
# 利用者の git 設定によらず、書き込むのを取得した object と base の remote-tracking ref だけに
# する。
if ! base_commit_is_in_remote_tracking_ref; then
  fetch_status=0
  fetch_output=$(
    export GIT_TERMINAL_PROMPT=0
    run_git -c fetch.writeCommitGraph=false -c remote.origin.followRemoteHEAD=never \
      -C "$repository_root" fetch --no-tags --refmap= \
      --no-write-fetch-head --no-prune --recurse-submodules=no --no-auto-maintenance \
      origin "+refs/heads/${base_name}:${base_ref}" 2>&1 < /dev/null
  ) || fetch_status=$?
  # 並列に動く他の fetch が同じ ref を先に更新していれば、こちらの fetch が失敗しても足りる。
  if [ "$fetch_status" -ne 0 ] && ! base_commit_is_in_remote_tracking_ref; then
    fetch_error=$(printf '%s\n' "$fetch_output" | first_line_summary)
    if [ -n "$fetch_error" ]; then
      fail 7 "base branch (${base_name}) の fetch に失敗しました。git の出力の先頭: ${fetch_error}"
    fi
    fail 7 "base branch (${base_name}) の fetch に失敗しました"
  fi
  base_commit_is_in_remote_tracking_ref ||
    fail 7 "PR #${pr_number} の base commit (${base_commit}) が fetch の後も ${base_ref} に含まれません。remote の設定と base branch の状態を確認してください"
fi

# --- working tree ---
if ! worktree_status=$(run_git -C "$repository_root" status --porcelain --untracked-files=all 2> /dev/null); then
  fail 1 "git status を実行できません"
fi
if [ -n "$worktree_status" ]; then
  fail 8 "working tree に未コミットの変更か未追跡のファイルがあります。commit・退避などで working tree をきれいにしてから起動してください"
fi

# --- review の範囲 ---
# HEAD を名前で解決し直さず、PR の head と照合した commit を使う。照合の後に別の操作で HEAD が
# 動いても、review の範囲と prompt に書く commit が食い違わないようにするため。
merge_base=$(run_git -C "$repository_root" merge-base "$local_head" "$base_commit" 2> /dev/null) ||
  fail 7 "HEAD と PR の base commit (${base_commit}) の merge-base を求められません"
diff_status=0
run_git -C "$repository_root" diff --quiet --no-ext-diff --no-textconv --ignore-submodules=none \
  "$merge_base" "$local_head" -- > /dev/null 2>&1 || diff_status=$?
case $diff_status in
  0) fail 9 "merge-base (${merge_base}) から HEAD までの差分が空です" ;;
  1) ;;
  *) fail 1 "merge-base から HEAD までの差分の有無を判定できません" ;;
esac
# merge gate も同じ関数を同じ範囲で呼び、成り立てば記録を求めない。
if is_text_only_review_range "$local_head"; then
  review_skipped=1
  printf '%s\n' "$SKIPPED_OUTPUT"
  exit 0
fi

# --- 一時ディレクトリと差分のファイル ---
create_private_directory_or_fail pre-merge-antigravity-review-cwd
agy_directory=$created_directory
create_private_directory_or_fail pre-merge-antigravity-review-state
state_directory=$created_directory
diff_file="$agy_directory/$DIFF_FILE_NAME"
if ! run_git -C "$repository_root" diff --no-ext-diff --no-textconv --no-color \
  --ignore-submodules=none --src-prefix=a/ --dst-prefix=b/ "$merge_base" "$local_head" -- \
  > "$diff_file" 2> /dev/null; then
  fail 1 "差分のファイルを書き出せません"
fi

# --- 実行前の記録 ---
record_workspace_state "$state_directory/before" ||
  fail 1 "実行前の working tree の状態を記録できません"

# 照合から記録までの間に別の操作で HEAD や working tree が変わっていれば、記録が review の
# 範囲を表さないため、agy を起動しない。HEAD は、branch を指していて、その commit が照合した
# commit のままであることを確かめる (記録の行は `branch <ref の完全な名前> <commit>`)。
case $(cat "$state_directory/before.refs") in
  "branch "*" ${local_head}") ;;
  *) fail 7 "PR の head と照合した後に、HEAD の commit が変わりました。HEAD を PR の head に揃えてから起動してください" ;;
esac
if [ -s "$state_directory/before.status" ]; then
  fail 8 "PR の head と照合した後に、working tree に未コミットの変更か未追跡のファイルができました。working tree をきれいにしてから起動してください"
fi

prompt="You are a read-only code reviewer. Do not run any shell commands, and do not create, edit, or delete any files: use only tools that read local files.

Review PR ${pr_number}, whose base branch is ${base_name}. The diff from the merge-base commit ${merge_base} to the HEAD commit ${local_head} is in the file ${diff_file}. Read that file to its last line; if it is long, read it in ranges. The repository is at ${repository_root}. When you need the code around a change, read repository files by their absolute paths under that directory, because directory listing and search tools may be unavailable.

Report correctness bugs, security problems, and mistakes in tests that this change introduces. Do not report style preferences.

Answer only in the format below, with no preamble and no closing remarks. Write the values of Cause class, Violated invariant, Impact, and Fix direction in Japanese. For Status, Severity, Confidence, Verification, and Disposition, write exactly one of the English values listed, without translating it. Write Location as a repository path and a line or range. When there are no findings, answer exactly:

Status: pass

When there are findings, answer in this form, with one section per finding numbered from 1:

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

Do not wait for plan approval, and do not create implementation plan artifacts; reply with the review directly."

# --- agy の実行 (cwd は差分のファイルだけを置いた一時ディレクトリ。wrapper の cwd は変えない) ---
agy_status=0
(
  cd "$agy_directory" || exit 125
  exec agy --mode plan --output-format json ${model_args[@]+"${model_args[@]}"} \
    --settings "$permission_settings" \
    --print-timeout "$PRINT_TIMEOUT" -p "$prompt"
) > "$state_directory/agy-stdout" 2> "$state_directory/agy-stderr" || agy_status=$?

# --- 判定 (5 > 4 > 6) ---
fail_if_workspace_changed

if [ "$agy_status" -ne 0 ]; then
  agy_error=$(first_line_summary < "$state_directory/agy-stderr" 2> /dev/null)
  if [ -n "$agy_error" ]; then
    fail 4 "agy が終了コード ${agy_status} で失敗しました。agy のエラー出力の先頭: ${agy_error}"
  fi
  fail 4 "agy が終了コード ${agy_status} で失敗しました"
fi

if ! is_complete_response "$state_directory/agy-stdout"; then
  fail 6 "agy の応答が不完全です (JSON でない、status が SUCCESS でない、拒否された操作がある、または応答が空)"
fi

# 取り出しに失敗したときに stdout へ途中まで出さないよう、一度ファイルに書いてから出す。
if ! jq -r -s '.[0].response' "$state_directory/agy-stdout" > "$state_directory/response" 2> /dev/null; then
  fail 1 "agy の応答から本文を取り出せません"
fi
if is_superseded; then
  fail 1 "この review の実行中に、同じ work tree で別の review が起動されたか、実行中の印が消されました。結果と記録は書きません"
fi
# 0 以外で終わるときは stdout に何も出さないため、記録を書けてから本文を出す。
write_pending_record ||
  fail 1 "review の仮の記録を git-dir 直下に書けません (${git_directory})"
cat "$state_directory/response"
