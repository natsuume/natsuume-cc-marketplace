#!/bin/bash
# block-unreviewed-doc-push.sh
# 文書 (テキスト系文書) を追加・変更した branch の `git push` を、その文書について
# /natsuume-writing:review を実行した記録が無ければ deny する PreToolUse hook (matcher `Bash`)。
# 文章作成一般のルール (rules/general-writing.md セクション 5) が定める「文書を書いたら完了前に
# review を 1 回実行する」を、push の時点で確かめる。記録は record-review.sh が書き、記録の形式と
# 使う関数の入出力は lib/review-records.sh のヘッダにある。
#
# policy: fail-closed (PreToolUse / push gate)
#   判定に使う git が失敗したら deny に倒す。失敗時の扱いと deny の出力の形は、pre-push-review の
#   block-pre-push.sh に合わせる。
#
# 使う lib (同じディレクトリの lib/ にある):
#   - cmd-parser.sh / target-resolver.sh / diff-hash.sh / text-paths.sh: pre-push-review の
#     canonical の byte-identical なコピー。diff-hash.sh からは detect_base_branch だけを使う
#   - review-records.sh: natsuume-writing 専用
#
# ## I/O 契約
#
#   stdin : PreToolUse hook input JSON (`tool_input.command` に Bash のコマンド文字列)
#   stdout: allow のときは何も出さない。deny のときは次の JSON を 1 つ出す
#             {"hookSpecificOutput": {"hookEventName": "PreToolUse",
#               "permissionDecision": "deny", "permissionDecisionReason": "<理由>"}}
#   exit  : 常に 0
#
# ## 手順
#
#   1. stdin が `*git*push*|*push*git*` に当たらなければ exit 0
#   2. jq が無ければ deny (jq が無いため検証できない旨)
#   3. `.tool_input.command` が空なら exit 0
#   4. block-pre-push.sh と同じ前処理をする: 末尾 `\` の復元、
#      normalize_line_continuations_to_space、redirection を空白に置き換える sed (式は
#      block-pre-push.sh の該当行と同じ)
#   5. split_command で segment に分け、block-pre-push.sh と同じ token の走査で
#      `git [global option] push` の segment を数える。0 なら exit 0。2 以上なら deny
#      (1 回の Bash 呼び出しに push は 1 つ)
#   6. push の token に `-h` / `--help` / `--dry-run` / `-n` があれば exit 0
#   7. push の token を `push` の後ろから走査する。値を取る `-o` / `--push-option` /
#      `--receive-pack` / `--exec` / `--repo` は値ごと飛ばす。`--repo=*` と `--repo <値>` は
#      remote の指定とみなす。`--` の後ろは option として扱わない
#      - `--delete` / `-d` が option の位置にあれば exit 0
#      - option 以外の最初の token を remote、残りを refspec とする。refspec が 1 つ以上あり、
#        すべてが削除 (`:dst`) なら exit 0
#      - 削除以外の refspec があれば、手順 9 の後で tag かどうかを確かめる
#      - それ以外は現在の branch の push として以降の検査に進む。別 branch の refspec・`--all`
#        等の拒否はしない (pre-push-review の gate に任せる)
#   8. hook input の `cwd` (Bash tool の作業ディレクトリ) に移ってから、resolve_push_target で
#      target cwd を求める。`cwd` が無い・絶対 path でない・移れない場合と、resolve_push_target
#      が失敗した場合 (target を決定的に解析できない形) は deny
#   9. `git -C <target> rev-parse --absolute-git-dir` が失敗したら deny (git repo ではない)。
#      手順 7 で残した refspec がすべて削除か既存の tag (`+` を剥がした src が `refs/tags/<src>`
#      として存在する。`git show-ref --verify` で確かめる) なら exit 0。tag の有無は target の
#      repo で確かめるため、target を求めた後に行う
#  10. `git -C <target> symbolic-ref --short HEAD` が失敗したら (detached HEAD) exit 0。
#      branch が `master` / `main` なら exit 0
#  11. detect_base_branch <target> が失敗したら deny (default branch を解決できない。
#      block-pre-push.sh と同じく `remote set-head` 等の設定を案内する)
#  12. merge-base = `git -C <target> merge-base refs/remotes/origin/<base> HEAD`。失敗したら deny
#  13. doc_paths_requiring_review <target> <merge-base> で記録を求める文書の一覧を取る。失敗
#      したら deny
#  14. 各文書を has_review_record <git-dir> <branch> <base> <merge-base> <path> で照合する
#  15. すべて記録があれば exit 0 (何も出さない)。記録の無い文書があれば deny し、理由に次を
#      含める
#      - `プッシュをブロックしました。`
#      - target・branch・base
#      - 記録の無い文書の絶対 path (`git -C <target> rev-parse --show-toplevel` + `/` +
#        repo 相対 path) の一覧
#      - 実行すべき形 `/natsuume-writing:review <絶対 path をすべて空白区切り>` と、Skill tool で
#        起動するときは args に path を書くこと
#      - 版数だけの変更と内容が同じ rename は対象外であること
#
# ## 前提
#
# 利用者は repo の持ち主本人であり、記録ファイルや ref などのローカルの状態を意図的に細工する
# ことは想定しない。

INPUT=$(cat)

# 大半の Bash 呼び出しは git push と無関係。jq を起動する前に粗いフィルタで抜ける。
case "$INPUT" in
  *git*push*|*push*git*) ;;
  *) exit 0 ;;
esac

if ! command -v jq >/dev/null 2>&1; then
  printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"プッシュをブロックしました。 jq が見つからないため、文書の review の記録 (natsuume-writing の push gate) を確かめられません。 jq をインストールしてから、もう一度 git push を実行してください。"}}'
  exit 0
fi

COMMAND=$(printf '%s' "$INPUT" | jq -r '.tool_input.command // empty')
if [ -z "$COMMAND" ]; then
  exit 0
fi

# bash `$(...)` の trailing-LF trim で消えた `\<LF>` を復元 (詳細は cmd-parser.sh の
# 「末尾 `\<LF>` 復元の caller 側 inline パターン」 セクション)。
case "$COMMAND" in *\\) COMMAND="${COMMAND}"$'\n' ;; esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/cmd-parser.sh
source "$SCRIPT_DIR/lib/cmd-parser.sh"
# shellcheck source=lib/target-resolver.sh
source "$SCRIPT_DIR/lib/target-resolver.sh"
# shellcheck source=lib/diff-hash.sh
source "$SCRIPT_DIR/lib/diff-hash.sh"
# shellcheck source=lib/review-records.sh
source "$SCRIPT_DIR/lib/review-records.sh"

case "$COMMAND" in
  *\\$'\n'*) COMMAND=$(normalize_line_continuations_to_space "$COMMAND") ;;
esac

# 理由は jq の引数ではなく stdin で渡す。文書が多いと理由が 1 つの引数の長さの上限を超え、jq を
# 起動できずに deny を返せなくなるため。
deny() {
  printf '%s' "$1" | jq -Rs '{
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: .
    }
  }'
}

# `&` を含む shell redirection (`2>&1` / `&>file` / `<<EOF` 等) を空白に置き換える。式と理由は
# pre-push-review の block-pre-push.sh の同じ処理と同じ (cmd-parser は `&` を一律 separator と
# して扱うため、redirection の `&` を separator と誤認しないようにする)。
COMMAND=$(printf '%s' "$COMMAND" \
  | sed -E 's/[0-9]?(&>>|&>|>>|>\&|<\&|<<<|<<|<>)[[:space:]]*[A-Za-z0-9_./=+@:-]*/ /g')

SEGMENTS=()
while IFS= read -r line; do
  if [[ "$line" == SEP:* ]]; then
    continue
  fi
  SEGMENTS+=("$line")
done < <(split_command "$COMMAND")

# token の単位で `git [global option] push` の segment を数える (block-pre-push.sh と同じ走査)。
# quote の中の `git push` の文字列 (`grep "git push" README` 等) は数えない。caller の変数名は
# cmd-parser.sh の skip_env_assignments / tokenize_segment の local 変数と衝突しないものを使う。
PUSH_SEGMENT=""
PUSH_SEGMENT_COUNT=0
PUSH_SEGMENT_INDEX=-1
# HEAD や現在の branch を動かしうる git の subcommand を持つ最初の segment の index。gate は Bash の
# 呼び出しを実行する前の HEAD で判定するため、push より前でこれらを実行する形は判定できない。
HEAD_MOVING_SEGMENT_INDEX=-1
_psidx=0
for line in "${SEGMENTS[@]}"; do
  declare -a _toks
  tokenize_segment "$line" _toks
  _pidx=0
  _pn=${#_toks[@]}
  skip_env_assignments _toks _pidx
  if [ "$_pidx" -lt "$_pn" ]; then
    _first="$(unquote_token "${_toks[$_pidx]}")"
    case "$_first" in
      git|*/git) _is_git=1 ;;
      *) _is_git=0 ;;
    esac
    if [ "$_is_git" -eq 1 ]; then
      _pidx=$((_pidx+1))
      while [ "$_pidx" -lt "$_pn" ]; do
        _opt="$(unquote_token "${_toks[$_pidx]}")"
        case "$_opt" in
          -C|--git-dir|--work-tree|-c|--config|--config-env)
            _pidx=$((_pidx+2)); continue ;;
          --git-dir=*|--work-tree=*) _pidx=$((_pidx+1)); continue ;;
          -*) _pidx=$((_pidx+1)); continue ;;
          push)
            PUSH_SEGMENT_COUNT=$((PUSH_SEGMENT_COUNT+1))
            if [ -z "$PUSH_SEGMENT" ]; then
              PUSH_SEGMENT="$line"
              PUSH_SEGMENT_INDEX=$_psidx
            fi
            break ;;
          commit|merge|rebase|reset|switch|checkout|cherry-pick|revert|am|pull|update-ref|symbolic-ref)
            if [ "$HEAD_MOVING_SEGMENT_INDEX" -lt 0 ]; then
              HEAD_MOVING_SEGMENT_INDEX=$_psidx
            fi
            break ;;
          *) break ;;
        esac
      done
    fi
  fi
  unset _toks
  _psidx=$((_psidx+1))
done

if [ "$PUSH_SEGMENT_COUNT" -eq 0 ]; then
  exit 0
fi

if [ "$PUSH_SEGMENT_COUNT" -gt 1 ]; then
  REASON=$(cat <<'EOF'
プッシュをブロックしました。同一 Bash 呼び出し内に複数の `git push` 呼び出しが含まれています (natsuume-writing の push gate は、push 1 つごとに文書の review の記録を確かめるため)。

`git push` は単独の Bash コマンドとして実行し、後続の push は別の Bash 呼び出しに分けてください。
EOF
)
  deny "$REASON"
  exit 0
fi

# `--help` / `-h` / `--dry-run` / `-n` は実際の push をしないため検査しない。
declare -a PUSH_TOKENS
tokenize_segment "$PUSH_SEGMENT" PUSH_TOKENS
for tok in "${PUSH_TOKENS[@]}"; do
  t="$(unquote_token "$tok")"
  case "$t" in
    -h|--help|--dry-run|-n) exit 0 ;;
  esac
done

if [ "$HEAD_MOVING_SEGMENT_INDEX" -ge 0 ] && [ "$HEAD_MOVING_SEGMENT_INDEX" -lt "$PUSH_SEGMENT_INDEX" ]; then
  REASON=$(cat <<'EOF'
プッシュをブロックしました。同一 Bash 呼び出しの中で、`git push` より前に HEAD や branch を動かす git コマンド (commit / merge / rebase / reset / switch / checkout / cherry-pick / revert / am / pull 等) を実行しています。

natsuume-writing の push gate は Bash 呼び出しを実行する前の HEAD で文書の review の記録を確かめるため、この形では push される内容を検査できません。

HEAD を動かすコマンドと `git push` は、別々の Bash 呼び出しに分けて実行してください。
EOF
)
  deny "$REASON"
  exit 0
fi

# push の token を走査し、remote と refspec を分ける。
REFSPECS=()
SAW_GIT=0
SAW_PUSH=0
SAW_REMOTE=0
PUSH_OPTIONS_ENDED=0
_SKIP_NEXT=0
for tok in "${PUSH_TOKENS[@]}"; do
  t="$(unquote_token "$tok")"
  # 直前の token が値を取る option だったときは、この token はその値なので飛ばす。
  if [ "$_SKIP_NEXT" -eq 1 ]; then
    _SKIP_NEXT=0
    continue
  fi
  # env-var の prefix と git の前の token を飛ばす。path を付けた git (`/usr/bin/git`) も認める。
  if [ "$SAW_GIT" -eq 0 ]; then
    case "$t" in
      git|*/git) SAW_GIT=1 ;;
    esac
    continue
  fi
  # git の global option を飛ばして push に進む。
  if [ "$SAW_PUSH" -eq 0 ]; then
    case "$t" in
      -C|--git-dir|--work-tree|-c|--config|--config-env) _SKIP_NEXT=1 ;;
      push) SAW_PUSH=1 ;;
    esac
    continue
  fi
  if [ "$PUSH_OPTIONS_ENDED" -eq 0 ]; then
    case "$t" in
      --) PUSH_OPTIONS_ENDED=1; continue ;;
      --delete|-d) exit 0 ;;
      -o|--push-option|--receive-pack|--exec) _SKIP_NEXT=1; continue ;;
      --repo) _SKIP_NEXT=1; SAW_REMOTE=1; continue ;;
      --repo=*) SAW_REMOTE=1; continue ;;
      -*) continue ;;
    esac
  fi
  if [ "$SAW_REMOTE" -eq 0 ]; then
    SAW_REMOTE=1
    continue
  fi
  REFSPECS+=("$t")
done

# refspec がすべて削除 (`:dst`) なら、commit を送らないため検査しない。削除以外の refspec の
# うち tag かどうかを確かめるものは、target を求めた後に確かめる。
NON_DELETION_REFSPECS=()
for refspec in "${REFSPECS[@]}"; do
  case "${refspec#+}" in
    :?*) ;;
    *) NON_DELETION_REFSPECS+=("$refspec") ;;
  esac
done
if [ "${#REFSPECS[@]}" -gt 0 ] && [ "${#NON_DELETION_REFSPECS[@]}" -eq 0 ]; then
  exit 0
fi

# push が動く directory は Bash tool の cwd (hook input の `cwd`) で、hook の process の cwd とは
# 限らない (Bash tool の cwd は呼び出しをまたいで持続するため)。resolve_push_target は `$PWD`
# から解決するので、先に hook input の `cwd` へ移る。cwd が無い・絶対 path でない・移れない
# 場合は、別の checkout で判定しないよう deny する (自分の process の cwd には fallback しない)。
PAYLOAD_CWD=$(printf '%s' "$INPUT" | jq -r '.cwd // empty' 2>/dev/null) || PAYLOAD_CWD=""
case "$PAYLOAD_CWD" in
  /*) cd "$PAYLOAD_CWD" 2>/dev/null || PAYLOAD_CWD="" ;;
  *) PAYLOAD_CWD="" ;;
esac
if [ -z "$PAYLOAD_CWD" ]; then
  REASON=$(cat <<'EOF'
プッシュをブロックしました。 hook の入力の cwd (Bash tool の作業ディレクトリ) が無いか、移れない directory のため、natsuume-writing の push gate は push する repository を判定できません。

作業ディレクトリが存在する directory を指しているかを確かめてから、もう一度 git push を実行してください。
EOF
)
  deny "$REASON"
  exit 0
fi

# target cwd を求める。解析できない形 (subshell / pushd / wrapper 等) は deny する。
TARGET_CWD=""
if ! TARGET_CWD=$(resolve_push_target "$PUSH_SEGMENT_INDEX" "${SEGMENTS[@]}"); then
  REASON=$(cat <<'EOF'
プッシュをブロックしました。 natsuume-writing の push gate の parser では、push する repository (target cwd) を決定的に解析できない形が含まれています。

サポート外の例:
  - push の前の `pushd` / `popd` (本 parser は stack 保持していない)
  - push の前の `export GIT_DIR=...` / `declare GIT_DIR=...` 等の env-var 永続化
  - push の前のサブシェル `(...)` / ブレースグループ `{...}` / `builtin` / `command` / `eval` / `exec`
  - `--work-tree=...` / `GIT_WORK_TREE=...` (work tree override)

`git push` を直接実行するか、対応している `cd dir && git push` / `git -C dir push` /
`GIT_DIR=path/.git git push` 形式で連結してください。
EOF
)
  deny "$REASON"
  exit 0
fi

if ! GIT_DIR_PATH=$(git -C "$TARGET_CWD" rev-parse --absolute-git-dir 2>/dev/null) || [ -z "$GIT_DIR_PATH" ]; then
  REASON=$(cat <<EOF
プッシュをブロックしました。解決された target cwd \`${TARGET_CWD}\` が git リポジトリではありません。

\`cd <dir> && git push\` / \`git -C <dir> push\` 等で指定したパスが正しい git リポジトリを指しているか確認してください。
EOF
)
  deny "$REASON"
  exit 0
fi

# 削除以外の refspec がすべて既存の tag なら、branch の差分を送らないため検査しない。
if [ "${#NON_DELETION_REFSPECS[@]}" -gt 0 ]; then
  ONLY_TAGS=1
  for refspec in "${NON_DELETION_REFSPECS[@]}"; do
    source_ref="${refspec#+}"
    source_ref="${source_ref%%:*}"
    if [ -z "$source_ref" ] ||
      ! git -C "$TARGET_CWD" show-ref --verify --quiet "refs/tags/$source_ref" 2>/dev/null; then
      ONLY_TAGS=0
      break
    fi
  done
  if [ "$ONLY_TAGS" -eq 1 ]; then
    exit 0
  fi
fi

# detached HEAD と default branch (master/main) の上の push は検査しない。
BRANCH=$(git -C "$TARGET_CWD" symbolic-ref --short HEAD 2>/dev/null) || exit 0
case "$BRANCH" in
  master|main) exit 0 ;;
esac

if ! BASE=$(detect_base_branch "$TARGET_CWD") || [ -z "$BASE" ]; then
  REASON=$(cat <<EOF
プッシュをブロックしました。 target (\`${TARGET_CWD}\`) の default branch が解決できません。

natsuume-writing の push gate は、branch で追加・変更した文書を求めるのに default branch (origin/HEAD or origin/master / origin/main) を必要とします。 以下のいずれかを設定してください:

  - \`git -C "${TARGET_CWD}" remote set-head origin --auto\` で origin/HEAD を自動設定
  - \`git -C "${TARGET_CWD}" remote set-head origin <branch-name>\` で明示設定 (例: develop)
  - origin remote が無い場合は \`git -C "${TARGET_CWD}" remote add origin <url>\` で追加

設定後に再度 \`git push\` を試してください。
EOF
)
  deny "$REASON"
  exit 0
fi

if ! MERGE_BASE=$(git -C "$TARGET_CWD" merge-base "refs/remotes/origin/${BASE}" HEAD 2>/dev/null) || [ -z "$MERGE_BASE" ]; then
  REASON=$(cat <<EOF
プッシュをブロックしました。 origin/${BASE} と HEAD の merge-base を解決できません (\`git -C "${TARGET_CWD}" merge-base refs/remotes/origin/${BASE} HEAD\` が失敗しました)。

考えられる原因:
  - 孤児ブランチ (origin/${BASE} と共通祖先を持たない unrelated history)
  - shallow clone で merge-base が欠落している
  - origin/${BASE} ref が破損している

対応:
  - 通常の branch (master/main から派生) で作業しているか確認する
  - shallow clone の場合は \`git -C "${TARGET_CWD}" fetch --unshallow\` で履歴を完全に取得する
  - origin/${BASE} を更新する: \`git -C "${TARGET_CWD}" fetch origin ${BASE}\`
EOF
)
  deny "$REASON"
  exit 0
fi

deny_git_failure() {
  local step="$1"
  REASON=$(cat <<EOF
プッシュをブロックしました。 ${step} が失敗したため、review の記録が必要な文書を確かめられません。

target: ${TARGET_CWD}
ブランチ: ${BRANCH} (基準: origin/${BASE}、merge-base: ${MERGE_BASE})

\`git -C "${TARGET_CWD}" status\` などで repository の状態を確認してから、もう一度 git push を実行してください。
EOF
)
  deny "$REASON"
}

# 記録を求める文書の一覧 (NUL 区切り) を一時ファイルに受ける。
if ! DOCUMENT_LISTING=$(mktemp "${TMPDIR:-/tmp}/natsuume-writing-push-gate.XXXXXX" 2>/dev/null); then
  deny_git_failure "一時ファイルの作成"
  exit 0
fi
if ! doc_paths_requiring_review "$TARGET_CWD" "$MERGE_BASE" >"$DOCUMENT_LISTING"; then
  rm -f "$DOCUMENT_LISTING"
  deny_git_failure "branch の差分の取得 (\`git diff --name-status ${MERGE_BASE} HEAD\`)"
  exit 0
fi

UNREVIEWED=()
while IFS= read -r -d '' document_path; do
  if ! has_review_record "$GIT_DIR_PATH" "$BRANCH" "$BASE" "$MERGE_BASE" "$document_path"; then
    UNREVIEWED+=("$document_path")
  fi
done <"$DOCUMENT_LISTING"
rm -f "$DOCUMENT_LISTING"

if [ "${#UNREVIEWED[@]}" -eq 0 ]; then
  exit 0
fi

if ! TOPLEVEL=$(git -C "$TARGET_CWD" rev-parse --show-toplevel 2>/dev/null) || [ -z "$TOPLEVEL" ]; then
  deny_git_failure "work tree の root の取得 (\`git rev-parse --show-toplevel\`)"
  exit 0
fi

DOCUMENT_LIST=""
REVIEW_ARGUMENTS=""
for document_path in "${UNREVIEWED[@]}"; do
  DOCUMENT_LIST="${DOCUMENT_LIST}  - ${TOPLEVEL}/${document_path}"$'\n'
  REVIEW_ARGUMENTS="${REVIEW_ARGUMENTS} ${TOPLEVEL}/${document_path}"
done
RECORD_FILE=$(review_record_file "$GIT_DIR_PATH")

REASON=$(cat <<EOF
プッシュをブロックしました。 この branch で追加・変更した文書に、/natsuume-writing:review を実行した記録がありません。

target: ${TARGET_CWD}
ブランチ: ${BRANCH} (基準: origin/${BASE}、merge-base: ${MERGE_BASE})
記録ファイル: ${RECORD_FILE}

review の記録が無い文書:
${DOCUMENT_LIST}
次の形で review を実行し、指摘を反映してから、もう一度 git push を実行してください:

  /natsuume-writing:review${REVIEW_ARGUMENTS}

Skill tool で起動するときは、args に上記の path を書いてください。args に path が無いと記録が付きません。

記録が付くのは、Claude Code の作業ディレクトリが属する work tree の中の文書だけです。作業ディレクトリが ${TOPLEVEL} の work tree の外 (別の worktree や別の repo) にあるときは、先に \`cd ${TOPLEVEL}\` で作業ディレクトリを移してから review を実行してください。

記録は branch ごとに付きます。default branch (${BASE}) の上で付けた記録は、記録したときの HEAD が上記の merge-base と一致する場合だけ数えます。版数 (X.Y.Z の形の数字) だけを変えた文書と、内容を変えずに rename した文書は、review の対象外です。
EOF
)
deny "$REASON"
exit 0
