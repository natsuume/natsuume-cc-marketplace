#!/bin/sh
# inject-merge-order-rules.sh — pre-merge-antigravity-review の SessionStart hook
#
# merge を実行する前に antigravity-reviewer を起動する規律を、SessionStart の additionalContext
# として注入する。
#
# stdin  : hook の入力 JSON (内容は使わない)
# stdout : {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "<../prompts/merge-order-rules.md の全文。末尾の改行は除く>"}}
# exit   : 常に 0
#
# jq が無い、prompts ディレクトリを解決できない、本文が読めない・空、または jq が失敗した場合は、
# 何も出さずに exit 0 で終わる。permission mode や model では内容を変えない。
#
# Linux (WSL2 含む) と macOS の両方で動く POSIX sh で書く。

if ! command -v jq > /dev/null 2>&1; then
  exit 0
fi

PROMPTS_DIR=$(cd "$(dirname "$0")/../prompts" 2> /dev/null && pwd)
if [ -z "$PROMPTS_DIR" ]; then
  exit 0
fi

CONTEXT=$(cat "$PROMPTS_DIR/merge-order-rules.md" 2> /dev/null) || exit 0
if [ -z "$CONTEXT" ]; then
  exit 0
fi

# 途中で失敗した jq の出力を流さないよう、変数に受けて成功したときだけ出す。
OUTPUT=$(jq -n --arg context "$CONTEXT" '{
  hookSpecificOutput: {
    hookEventName: "SessionStart",
    additionalContext: $context
  }
}') || exit 0
printf '%s\n' "$OUTPUT"
exit 0
