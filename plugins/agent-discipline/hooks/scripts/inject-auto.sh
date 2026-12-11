#!/bin/bash
# inject-auto.sh
# Claude Code の permission_mode == "auto" のとき、after 系 (変更が一段落した後の
# commit→push→PR→merge 自走パイプライン) の方針を additionalContext として注入する。
# UserPromptSubmit から呼ばれる。
#
# 注入する本文は hooks/prompts/auto-mode.md に定義する (プロンプトを sh に直接埋め込むと
# 視認性・メンテナンス性が下がるため分離)。先頭の保守者向け HTML コメントと直後の空行は
# 除いて配送する (lib/prompt-body.sh)。
#
# auto 以外では何もしない。auto では session ごとに 1 回だけ注入し、出力 JSON の生成に
# 成功した後で配送済みマーカー
# `${XDG_STATE_HOME:-$HOME/.local/state}/agent-discipline/state/delivered-auto-<session_id>` を書く。マーカーは次の 2 つの経路で消え、次の auto のプロンプトで再配送される:
#   - auto 以外の permission_mode のプロンプトで本スクリプトが削除する (auto へ戻したとき)
#   - inject-always.sh が SessionStart (compact / clear / resume を含む) のたびに削除する
# session_id が無い・sanitize 後に空の入力と、agent_id 付きの入力 (subagent 経路。session_id は
# 親 session と同じ値になりうる) ではマーカーを読み書き・削除せず、従来どおり毎回注入する。
# マーカーの置き場所を決められないとき、または作れないとき (lib/state-dir.sh、#574) も、
# マーカーを使わず毎回注入する。
#
# permission_mode に依らない常時適用ルールは、本スクリプトではなく次のスクリプトが
# 配送する:
#   - 常時適用ルールの part 1 (always-1.md) … inject-always.sh (SessionStart)
#   - 常時適用ルールの part 2 / part 3 (always-2.md / always-3.md) … inject-rules-part.sh
#     (UserPromptSubmit)

if ! command -v jq >/dev/null 2>&1; then
  exit 0
fi

INPUT=$(cat)

# hook_event_name / permission_mode / session_id / agent_id の有無を 1 回の jq 呼び出しで
# 取得する。
# 値境界は Linux / macOS bash 3.2 で扱える NUL delimiter とする。
# hook の stderr は利用者に見えるため、不正 JSON の解析エラーは表に出さず、
# 空値として後段の無音終了に委ねる。
{
  IFS= read -r -d '' HOOK_EVENT
  IFS= read -r -d '' PERMISSION_MODE
  IFS= read -r -d '' SESSION_ID
  IFS= read -r -d '' HAS_AGENT_ID
} < <(
  printf '%s' "$INPUT" | jq -j '
    (.hook_event_name // ""), "\u0000",
    (.permission_mode // ""), "\u0000",
    (.session_id // ""), "\u0000",
    (if has("agent_id") then "1" else "" end), "\u0000"
  ' 2>/dev/null
)

SCRIPT_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
if [ -z "$SCRIPT_DIR" ] || [ ! -r "$SCRIPT_DIR/lib/permission-mode.sh" ] \
  || [ ! -r "$SCRIPT_DIR/lib/state-dir.sh" ]; then
  exit 0
fi
# shellcheck source=plugins/agent-discipline/hooks/scripts/lib/permission-mode.sh
source "$SCRIPT_DIR/lib/permission-mode.sh" || exit 0
# shellcheck source=plugins/agent-discipline/hooks/scripts/lib/state-dir.sh
source "$SCRIPT_DIR/lib/state-dir.sh" || exit 0

# hook_event_name が取れなければイベント名を正しくエコーできないので無音終了する。
# 誤った既定値で hookSpecificOutput.hookEventName を返すと別 event の文脈に誘導する恐れがある。
# 配送済みマーカーの作成・削除より前に確かめ、この入力ではマーカーを変えない。
if [ -z "$HOOK_EVENT" ]; then
  exit 0
fi

# 配送済みマーカー (ヘッダ参照)。session_id が使えない入力、subagent 経路、マーカーの置き場所を
# 使えないときは MARKER を空のままにする。
SAFE_SESSION_ID=$(printf '%s' "$SESSION_ID" | tr -cd 'A-Za-z0-9._-')
MARKER=""
if [ -n "$SAFE_SESSION_ID" ] && [ -z "$HAS_AGENT_ID" ] \
  && STATE_DIR=$(agent_discipline_prepare_state_dir state); then
  MARKER="$STATE_DIR/delivered-auto-$SAFE_SESSION_ID"
fi

# permission_mode が literal auto のときだけ配送する。
if ! is_agent_discipline_autonomous_mode "$PERMISSION_MODE"; then
  # auto へ戻したときに再配送するため、auto 以外のプロンプトではマーカーを消す。
  if [ -n "$MARKER" ]; then
    rm -f "$MARKER" 2>/dev/null
  fi
  exit 0
fi

# この session で配送済みなら何もしない。
if [ -n "$MARKER" ] && [ -f "$MARKER" ]; then
  exit 0
fi

# 注入本文を prompts/ から読み込む。読めない場合は fail-open で無音終了する
# (jq 不在時と同じ方針。壊れた・欠けた注入で誤誘導するより注入しない方が安全)。
PROMPTS_DIR=$(cd "$(dirname "$0")/../prompts" 2>/dev/null && pwd)
if [ ! -r "$SCRIPT_DIR/lib/prompt-body.sh" ]; then
  exit 0
fi
# shellcheck source=plugins/agent-discipline/hooks/scripts/lib/prompt-body.sh
source "$SCRIPT_DIR/lib/prompt-body.sh" || exit 0
CONTEXT=$(read_agent_discipline_prompt "$PROMPTS_DIR/auto-mode.md")
if [ -z "$CONTEXT" ]; then
  exit 0
fi

OUTPUT=$(jq -n --arg evt "$HOOK_EVENT" --arg ctx "$CONTEXT" '{
  hookSpecificOutput: {
    hookEventName: $evt,
    additionalContext: $ctx
  }
}')
if [ -z "$OUTPUT" ]; then
  exit 0
fi
printf '%s\n' "$OUTPUT"

# 出力 JSON の生成に成功した後にのみマーカーを atomic に書く (inject-rules-part.sh と同じ)。
# 書込失敗は無視する (次のプロンプトで再配送される)。ディレクトリは MARKER を決めたときに
# 確かめてある。
if [ -n "$MARKER" ]; then
  TMP_MARKER="$MARKER.tmp.$$"
  if : 2>/dev/null > "$TMP_MARKER"; then
    mv "$TMP_MARKER" "$MARKER" 2>/dev/null || rm -f "$TMP_MARKER" 2>/dev/null
  fi
fi
