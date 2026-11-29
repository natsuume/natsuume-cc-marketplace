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

exit 0
