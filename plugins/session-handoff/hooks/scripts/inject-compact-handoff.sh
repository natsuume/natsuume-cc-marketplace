#!/bin/bash
# inject-compact-handoff.sh
# SessionStart (matcher `compact`) で発火し、圧縮の直前に同じ session が書いた handoff を
# additionalContext として注入する。注入した handoff は consumed- に改名し、周期を終える
# (次の圧縮では新しい handoff を書かせる)。
#
# 対象は gate-precompact-handoff.sh が保存先を決めた handoff だけで、他の session の pending には
# 触れない。handoff が書かれていないか、最終更新から 24 時間を過ぎていれば何も注入せず、周期だけを
# 終える。
#
# 次のいずれかに該当すれば何もしない:
#   1. handoff_timing が pre-compact でない、または jq が無い
#   2. SessionStart の compact でない、または subagent の圧縮 (agent_id が非空)
#   3. handoff ディレクトリ・状態ディレクトリが安全に読めない

HANDOFF_MAX_AGE_SECONDS=$((24 * 3600))

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd) || exit 0
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh" || exit 0
# shellcheck source=lib/precompact-cycle.sh
. "$SCRIPT_DIR/lib/precompact-cycle.sh" || exit 0
# shellcheck source=lib/handoff-context.sh
. "$SCRIPT_DIR/lib/handoff-context.sh" || exit 0

[ "$(handoff_timing)" = "pre-compact" ] || exit 0
command -v jq >/dev/null 2>&1 || exit 0

INPUT=$(cat)
{
  IFS= read -r -d '' HOOK_EVENT
  IFS= read -r -d '' SOURCE
  IFS= read -r -d '' RAW_SESSION_ID
  IFS= read -r -d '' AGENT_ID
} < <(
  printf '%s' "$INPUT" | jq -j '
    [.hook_event_name, .source, .session_id, .agent_id]
    | map((. // "" | tostring), ([0] | implode))
    | add
  ' 2>/dev/null
)

[ "$HOOK_EVENT" = "SessionStart" ] && [ "$SOURCE" = "compact" ] && [ -z "$AGENT_ID" ] || exit 0

SESSION_ID=$(sanitize_session_id "$RAW_SESSION_ID")
set_cycle_dir "$SESSION_ID" && cycle_dir_is_usable || exit 0

# handoff を改名してから周期を終える。先に周期を終えると、改名までの間に別の session が起動した
# とき、その session に handoff が渡るため。
CONSUMED_PATH=""
if load_cycle "$SESSION_ID" && is_owned_directory "${CYCLE_HANDOFF_PATH%/*}" && cycle_handoff_is_written &&
  [ $(($(date +%s) - $(file_mtime "$CYCLE_HANDOFF_PATH"))) -le "$HANDOFF_MAX_AGE_SECONDS" ]; then
  HANDOFF_DIR=${CYCLE_HANDOFF_PATH%/*}
  CONSUMED_PATH=$(consumed_path_of "$CYCLE_HANDOFF_PATH")
  mv "$CYCLE_HANDOFF_PATH" "$CONSUMED_PATH" 2>/dev/null || CONSUMED_PATH=""
fi
end_cycle
[ -n "$CONSUMED_PATH" ] || exit 0

# 圧縮が handoff の作成から遅れて行われる場合があるため、いつの内容かを前置き文に示す。
UPDATED_AT=$(format_epoch "$(file_mtime "$CONSUMED_PATH")")
PREAMBLE=$(sed "s/__UPDATED_AT__/${UPDATED_AT:-不明}/" "$SCRIPT_DIR/../prompts/inject-compact-preamble.md" 2>/dev/null)
if ! OUTPUT=$(render_handoff_context "$PREAMBLE" "$CONSUMED_PATH") ||
  [ -z "$OUTPUT" ]; then
  mv "$CONSUMED_PATH" "$CYCLE_HANDOFF_PATH" 2>/dev/null
  exit 0
fi
retire_older_handoffs "$HANDOFF_DIR" "$SESSION_ID"
printf '%s\n' "$OUTPUT"
