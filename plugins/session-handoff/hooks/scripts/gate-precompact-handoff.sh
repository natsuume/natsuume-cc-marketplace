#!/bin/bash
# gate-precompact-handoff.sh
# PreCompact (matcher `auto`) で発火し、handoff が未作成なら自動圧縮を止める。止めた後の作成指示は
# request-precompact-handoff.sh が、圧縮後の注入は inject-compact-handoff.sh が受け持つ。
#
# 出力: 圧縮を止めるときだけ {"decision":"block"} を出力する。止めないときは何も出力しない
# (PreCompact hook の stdout は要約への指示として扱われるため)。
#
# 次のいずれかに該当すれば止めない:
#   1. handoff_timing が pre-compact でない、または jq が無い
#   2. PreCompact の auto でない、または subagent の圧縮 (agent_id が非空)
#   3. git 管理外、または handoff ディレクトリ・状態ディレクトリを安全に用意できない
#   4. transcript が一定時間更新されていない。放置中の圧縮 (idle compaction) では Claude が
#      動いておらず、止めても handoff が書かれないため
#   5. window の残量が少ない、または見積もれない。圧縮を遅らせて上限に達すると、リクエスト自体が
#      失敗するため
#   6. この周期の handoff が書かれている
#   7. この周期で既に MAX_BLOCKS 回止めた。Claude が指示に従わない場合に圧縮を妨げ続けないため

MAX_BLOCKS=3
# 圧縮を止めてよい残量の下限 (トークン)。要約の出力に使う約 20,000 トークンと余裕を残す。
MIN_REMAINING_TOKENS=25000
IDLE_SECONDS=300
# 使用量の見積もりのために transcript の末尾から読む量 (byte)。
TRANSCRIPT_TAIL_BYTES=4000000

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd) || exit 0
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh" || exit 0
# shellcheck source=lib/precompact-cycle.sh
. "$SCRIPT_DIR/lib/precompact-cycle.sh" || exit 0

[ "$(handoff_timing)" = "pre-compact" ] || exit 0
command -v jq >/dev/null 2>&1 || exit 0

INPUT=$(cat)
{
  IFS= read -r -d '' HOOK_EVENT
  IFS= read -r -d '' TRIGGER
  IFS= read -r -d '' RAW_SESSION_ID
  IFS= read -r -d '' AGENT_ID
  IFS= read -r -d '' CWD
  IFS= read -r -d '' TRANSCRIPT_PATH
} < <(
  printf '%s' "$INPUT" | jq -j '
    [.hook_event_name, .trigger, .session_id, .agent_id, .cwd, .transcript_path]
    | map((. // "" | tostring), ([0] | implode))
    | add
  ' 2>/dev/null
)

[ "$HOOK_EVENT" = "PreCompact" ] && [ "$TRIGGER" = "auto" ] && [ -z "$AGENT_ID" ] || exit 0

SESSION_ID=$(sanitize_session_id "$RAW_SESSION_ID")
HANDOFF_DIR=$(resolve_handoff_dir "$CWD") || exit 0
set_cycle_dir "$SESSION_ID" && cycle_dir_is_usable || exit 0
prepare_private_directory "$HANDOFF_DIR" || exit 0

NOW=$(date +%s)
TRANSCRIPT_MTIME=$(file_mtime "$TRANSCRIPT_PATH") || exit 0
[ $((NOW - TRANSCRIPT_MTIME)) -le "$IDLE_SECONDS" ] || exit 0

WINDOW_SIZE=$(read_window_size)
USED_TOKENS=$(tail -c "$TRANSCRIPT_TAIL_BYTES" "$TRANSCRIPT_PATH" 2>/dev/null |
  jq -nR -f "$SCRIPT_DIR/lib/used-tokens.jq" 2>/dev/null)
[[ "$WINDOW_SIZE" =~ ^[0-9]+$ && "$USED_TOKENS" =~ ^[0-9]+$ ]] || exit 0
[ $((WINDOW_SIZE - USED_TOKENS)) -ge "$MIN_REMAINING_TOKENS" ] || exit 0

if ! load_cycle "$SESSION_ID" ||
  [ $((NOW - CYCLE_STARTED_AT)) -gt "$CYCLE_MAX_AGE_SECONDS" ] ||
  cycle_handoff_was_taken; then
  start_cycle "$HANDOFF_DIR" "$SESSION_ID" "$NOW" || exit 0
fi

cycle_handoff_is_written && exit 0
[ "$CYCLE_BLOCK_COUNT" -lt "$MAX_BLOCKS" ] || exit 0

# 回数を記録できないまま止めると上限が働かないため、記録に成功したときだけ止める。
CYCLE_BLOCK_COUNT=$((CYCLE_BLOCK_COUNT + 1))
save_cycle || exit 0
printf '%s\n' '{"decision":"block","reason":"session-handoff: 圧縮の前に handoff を作成するため、圧縮を延期しました"}'
