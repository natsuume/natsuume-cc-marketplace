#!/bin/bash
# markers.sh
# pre-merge-antigravity-review が git-dir 直下に置く review の記録の、ファイル名と path を
# 1 か所で定める。source して使う。
#
# review wrapper (scripts/run-pre-merge-antigravity-review.sh) が仮の記録 (pending) を書き、
# subagent の lifecycle hook (auto-mark.sh) が検証して正式な記録 (final) に昇格し、merge gate
# (block-pre-merge.sh) が final を PR 番号と現在の head SHA に照合する。
#
# ## ファイル
#
# | 名前 | 書き手 | 内容 |
# |---|---|---|
# | .claude-pre-merge-antigravity-reviewed | auto-mark.sh (SubagentStop) | final。下の 2 行 |
# | .claude-pre-merge-antigravity-reviewed.pending | wrapper | pending。下の 2 行 |
# | .claude-pre-merge-antigravity-launch-<agent_id> | auto-mark.sh (SubagentStart) | review 開始時の HEAD の SHA |
# | .claude-pre-merge-antigravity-done-<agent_id> | auto-mark.sh (SubagentStop) | launch の記録を消費した印。中身は launch と同じ SHA |
# | .claude-pre-merge-antigravity-handback-<agent_id> | auto-mark.sh (PostToolUse) | hand-back された report の判定 (pass / findings / invalid) |
# | .claude-pre-merge-antigravity-result | wrapper | 終了コードと agy の回答。background に移された wrapper の結果を reviewer が読むためのもの。形式は wrapper のヘッダを参照 |
#
# pending と final の内容は次の 2 行で、昇格は rename だけで行い、内容を書き換えない:
#
#   pr=<PR 番号 (全数字)>
#   head=<review した head の SHA (40 桁の小文字の 16 進数)>
#
# prefix は `.claude-pre-merge-antigravity-` で、同じ git-dir を使う pre-merge-cross-review の
# 記録 (`.claude-pre-merge-codex-*`・`-launch-*`・`-done-*`・`-handback-*`) と重ならない。
# 片方の plugin の掃除が、もう片方の記録を消すことはない。
#
# agent_id を含む path を作る関数は agent_id の形を検査しない。検査は呼び出し側 (auto-mark.sh)
# が行う。

ANTIGRAVITY_FINAL_RECORD_NAME=".claude-pre-merge-antigravity-reviewed"
ANTIGRAVITY_PENDING_RECORD_NAME=".claude-pre-merge-antigravity-reviewed.pending"
ANTIGRAVITY_RESULT_NAME=".claude-pre-merge-antigravity-result"
ANTIGRAVITY_LAUNCH_RECORD_PREFIX=".claude-pre-merge-antigravity-launch-"
ANTIGRAVITY_DONE_RECORD_PREFIX=".claude-pre-merge-antigravity-done-"
ANTIGRAVITY_HANDBACK_RECORD_PREFIX=".claude-pre-merge-antigravity-handback-"

# 引数: <git-dir> <ファイル名>。git-dir が空なら何も出さずに 1 を返す。
antigravity_record_path() {
  [ -n "$1" ] || return 1
  printf '%s/%s' "$1" "$2"
}

# 引数: <git-dir>
antigravity_final_record_path() {
  antigravity_record_path "$1" "$ANTIGRAVITY_FINAL_RECORD_NAME"
}

# 引数: <git-dir>
antigravity_pending_record_path() {
  antigravity_record_path "$1" "$ANTIGRAVITY_PENDING_RECORD_NAME"
}

# 引数: <git-dir>
antigravity_result_path() {
  antigravity_record_path "$1" "$ANTIGRAVITY_RESULT_NAME"
}

# 引数: <git-dir> <agent_id>
antigravity_launch_record_path() {
  antigravity_record_path "$1" "${ANTIGRAVITY_LAUNCH_RECORD_PREFIX}$2"
}

# 引数: <git-dir> <agent_id>
antigravity_done_record_path() {
  antigravity_record_path "$1" "${ANTIGRAVITY_DONE_RECORD_PREFIX}$2"
}

# 引数: <git-dir> <agent_id>
antigravity_handback_record_path() {
  antigravity_record_path "$1" "${ANTIGRAVITY_HANDBACK_RECORD_PREFIX}$2"
}
