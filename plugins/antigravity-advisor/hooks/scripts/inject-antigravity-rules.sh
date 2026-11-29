#!/bin/sh
# inject-antigravity-rules.sh — antigravity-advisor plugin の SessionStart hook スクリプト
#
# I/O 契約:
#   stdin  : SessionStart hook input JSON (内容は使わない)
#   stdout : {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "<antigravity-rules.md 全文>"}}
#   exit   : 常に 0。jq が無い、prompt ファイルが読めない・空、または jq が失敗した場合は、
#            何も出さずに exit 0 (fail-open でセッションを壊さない)
#
# 制約:
#   - Linux (WSL2) / macOS の両方で動作すること
#   - source・permission_mode・model による条件分岐を持たない (常に同じ内容を注入する)

exit 0
