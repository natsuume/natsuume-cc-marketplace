#!/bin/bash
# record-review.sh
# /natsuume-writing:review の起動を検知し、args に書かれた既存の文書ファイルについて review の
# 記録を書く hook。PostToolUse (matcher `^Skill$`。Skill tool で起動したとき) と
# UserPromptExpansion (ユーザが `/natsuume-writing:review <args>` を直接入力したとき) に登録する。
# 記録の形式・置き場所と、使う関数の入出力は lib/review-records.sh のヘッダにある。
#
# policy: fail-open
#   記録は push gate (block-unreviewed-doc-push.sh) が照合する補助の情報で、書けなくても skill の
#   実行やプロンプトを止めない。記録が付かなかった文書は、push gate が deny して review の実行を
#   求める。
#
# ## I/O 契約
#
#   stdin : hook input JSON
#   stdout: 何も出さない
#   exit  : 常に 0 (jq が無い・入力が JSON でない・git が失敗した場合も 0)
#
# ## 対象の入力
#
#   - `hook_event_name == "PostToolUse"` かつ `tool_name == "Skill"` かつ
#     `tool_input.skill` の前後の空白と先頭の `/` を除いたものが `"natsuume-writing:review"`。
#     args は `tool_input.args` (無ければ空)
#   - `hook_event_name == "UserPromptExpansion"` かつ
#     `command_name == "natsuume-writing:review"`。args は `command_args` (無ければ空)
#
#   それ以外 (`natsuume-writing:draft` 等の他の skill・Skill 以外の tool・他の event) は何もしない。
#
# ## 手順
#
#   1. stdin を読む。jq が無ければ何もせず exit 0
#   2. 対象の入力でなければ exit 0。入力に `natsuume-writing:review` の文字列が無ければ、jq を
#      起動する前に抜ける (UserPromptExpansion は matcher が無く、すべての slash command で
#      起動するため)
#   3. 相対 path の基準を入力の `cwd` (無ければ `$PWD`) にする
#   4. extract_review_paths <基準> <args> で、args から既存ファイルの path を取り出す
#   5. 取り出した各 path を record_review_path <基準> <path> で記録する。記録するのは入力の
#      `cwd` の work tree の中のファイルだけで、記録はその work tree の git-dir に書く。work tree
#      の外のファイル・work tree の中の別の repo (入れ子の repo・linked worktree) のファイル・
#      detached HEAD・TAB か LF を含む path は記録しない。git は cwd の work tree でだけ実行する

INPUT=$(cat)

if ! command -v jq >/dev/null 2>&1; then
  exit 0
fi

case "$INPUT" in
  *natsuume-writing:review*) ;;
  *) exit 0 ;;
esac

REVIEW_SKILL_NAME="natsuume-writing:review"

# 対象の入力なら args を、それ以外なら何も出さない。args は文字列のときだけ使う。
# 末尾に `x` を付けて取り出し、`$(...)` が args の末尾の改行を落とさないようにする。
if ! ARGS_WITH_SENTINEL=$(printf '%s' "$INPUT" | jq -j --arg skill "$REVIEW_SKILL_NAME" '
  def text: if type == "string" then . else "" end;
  # Skill tool は前後の空白と先頭の `/` を除いた名前で skill を解決するため、同じ形にして比べる。
  def skill_name: text | sub("^\\s+"; "") | sub("\\s+$"; "") | ltrimstr("/");
  if .hook_event_name == "PostToolUse" and .tool_name == "Skill"
    and (.tool_input | type) == "object" and (.tool_input.skill | skill_name) == $skill then
    (.tool_input.args | text) + "x"
  elif .hook_event_name == "UserPromptExpansion" and .command_name == $skill then
    (.command_args | text) + "x"
  else
    empty
  end' 2>/dev/null); then
  exit 0
fi
[ -n "$ARGS_WITH_SENTINEL" ] || exit 0
ARGS="${ARGS_WITH_SENTINEL%x}"
[ -n "$ARGS" ] || exit 0

BASE_DIR=$(printf '%s' "$INPUT" | jq -j '.cwd | if type == "string" then . else "" end' 2>/dev/null) || BASE_DIR=""
[ -n "$BASE_DIR" ] || BASE_DIR="$PWD"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 0
# shellcheck source=lib/review-records.sh
source "$SCRIPT_DIR/lib/review-records.sh" 2>/dev/null || exit 0

while IFS= read -r REVIEWED_FILE; do
  [ -n "$REVIEWED_FILE" ] || continue
  record_review_path "$BASE_DIR" "$REVIEWED_FILE"
done < <(extract_review_paths "$BASE_DIR" "$ARGS")

exit 0
