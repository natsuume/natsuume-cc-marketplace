#!/bin/bash
# request-precompact-handoff.sh
# PostToolUse / PostToolUseFailure (どちらも matcher `*`) で発火し、次の 2 つを行う。
#   - model の context window の大きさを記録する (PreCompact の入力には含まれないため)
#   - gate-precompact-handoff.sh が圧縮を止めた後、handoff の作成を 1 周期 1 回だけ指示する
#
# 出力: 指示するときだけ additionalContext を出力する。hookEventName は入力の値をそのまま返す。
#
# 次のいずれかに該当すれば何もしない:
#   1. handoff_timing が pre-compact でない、または jq が無い
#   2. subagent 内の実行 (agent_id が非空)、またはユーザー中断 (is_interrupt が true。hook の
#      出力が model に届かないため、指示を消費しない)
#   3. 状態ディレクトリを安全に用意できない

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
  IFS= read -r -d '' RAW_SESSION_ID
  IFS= read -r -d '' AGENT_ID
  IFS= read -r -d '' IS_INTERRUPT
  IFS= read -r -d '' WINDOW_SIZE
} < <(
  printf '%s' "$INPUT" | jq -j '
    [.hook_event_name, .session_id, .agent_id, .is_interrupt,
      (.context_window | objects | .context_window_size) // ""]
    | map((. // "" | tostring), ([0] | implode))
    | add
  ' 2>/dev/null
)

[ -z "$AGENT_ID" ] && [ "$IS_INTERRUPT" != "true" ] || exit 0

SESSION_ID=$(sanitize_session_id "$RAW_SESSION_ID")
set_cycle_dir "$SESSION_ID" || exit 0
cycle_dir_is_usable || prepare_cycle_dir || exit 0

if [[ "$WINDOW_SIZE" =~ ^[0-9]+$ ]]; then
  record_window_size "$WINDOW_SIZE"
fi

[ -d "$CYCLE_DIR/request" ] || exit 0
load_cycle "$SESSION_ID" || exit 0
# 中断後に再開した session などで期限切れの周期が残っていたら、指示しない。次に圧縮を止めるときに
# 新しい周期が始まり、改めて指示する。
cycle_is_expired "$(date +%s)" && exit 0

OUTPUT=$(jq -n --arg event "$HOOK_EVENT" --arg path "$CYCLE_HANDOFF_PATH" \
  --rawfile template "$SCRIPT_DIR/../prompts/precompact-handoff-instruction.md" '{
  hookSpecificOutput: {
    hookEventName: $event,
    additionalContext: ($template | split("__HANDOFF_PATH__") | join($path))
  }
}' 2>/dev/null)
[ -n "$OUTPUT" ] || exit 0

# 並列なツール実行で同時に発火しても、rmdir に成功した 1 プロセスだけが指示を出す。
rmdir "$CYCLE_DIR/request" 2>/dev/null || exit 0
printf '%s\n' "$OUTPUT"
