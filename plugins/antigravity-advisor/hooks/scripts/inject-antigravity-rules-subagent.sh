#!/bin/sh
# inject-antigravity-rules-subagent.sh — antigravity-advisor plugin の SubagentStart hook スクリプト
#
# I/O 契約:
#   stdin  : SubagentStart hook input JSON (内容は使わない)
#   stdout : {"hookSpecificOutput": {"hookEventName": "SubagentStart", "additionalContext": "<antigravity-rules-subagent.md 全文>"}}
#   exit   : 常に 0。jq が無い、prompt ファイルが読めない・空、または jq が失敗した場合は、
#            何も出さずに exit 0 (fail-open でセッションを壊さない)
#
# 制約:
#   - Linux (WSL2) / macOS (bash 3.2 環境の /bin/sh) の両方で動作すること
#   - agent_type による条件分岐を持たない (全 subagent に同じ内容を注入する)

if ! command -v jq >/dev/null 2>&1; then
  exit 0
fi

# prompt ファイルは hooks/scripts/../prompts/ にある。解決できない場合は、別の場所の
# ファイルを読まないよう何も出さずに終わる。
PROMPTS_DIR=$(cd "$(dirname "$0")/../prompts" 2>/dev/null && pwd) || exit 0
if [ -z "$PROMPTS_DIR" ]; then
  exit 0
fi

# 注入本文を読む。読み込みに失敗した (途中までしか読めなかった場合を含む)・空の場合は、
# 欠けた注入で誤誘導しないよう何も出さずに終わる。
CONTEXT=$(cat "$PROMPTS_DIR/antigravity-rules-subagent.md" 2>/dev/null) || exit 0

if [ -z "$CONTEXT" ]; then
  exit 0
fi

# jq の出力はいったん変数に受け、成功したときだけ出す。失敗の途中までの出力を
# hook の出力にせず、「exit は常に 0」の契約も守る。
OUTPUT=$(jq -n --arg ctx "$CONTEXT" '{
  hookSpecificOutput: {
    hookEventName: "SubagentStart",
    additionalContext: $ctx
  }
}' 2>/dev/null) || exit 0

printf '%s\n' "$OUTPUT"
