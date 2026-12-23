#!/bin/bash
# forget-window-on-model-switch.sh
# PostModelSwitch (matcher `*`) で発火し、記録済みの window の大きさを消す。window の大きさは model
# ごとに異なり、切り替え前の値で残量を見積もると、上限に近い会話の圧縮を延期するおそれがある。
# 消した後は、次のツール実行で request-precompact-handoff.sh が記録し直すまで圧縮を延期しない。
#
# 出力: 何も出力しない (PostModelSwitch hook の stdout は Claude の context に加わるため)。

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd) || exit 0
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh" || exit 0
# shellcheck source=lib/precompact-cycle.sh
. "$SCRIPT_DIR/lib/precompact-cycle.sh" || exit 0

command -v jq >/dev/null 2>&1 || exit 0

RAW_SESSION_ID=$(jq -r 'select((.agent_id // "") == "") | .session_id // ""' 2>/dev/null)
set_cycle_dir "$(sanitize_session_id "$RAW_SESSION_ID")" && cycle_dir_is_usable || exit 0
forget_window_size
exit 0
