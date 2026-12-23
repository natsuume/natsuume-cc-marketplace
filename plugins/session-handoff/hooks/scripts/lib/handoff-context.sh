#!/bin/bash
# handoff-context.sh
# handoff ファイルを SessionStart の additionalContext に変換する関数。source して使う。

# additionalContext として注入する文字数 (Unicode code point 数) の上限。Claude Code は
# additionalContext を 10,000 文字で打ち切り、超過分をファイルへ退避して先頭 2,000 文字の
# プレビューに置き換える。その上限は UTF-16 code unit 基準で数えられうるため、code point
# 基準の計測との差 (サロゲートペア等) を吸収する安全マージンとして 8,000 にする。
CONTEXT_CHAR_LIMIT=8000

# 前置き・handoff 本文・残り pending の列挙を連結し、SessionStart hook の出力 JSON を返す。
# 上限を超える場合は、本文の代わりに handoff ファイルを Read するよう指示する文に置き換える。
# 引数: $1=前置き文のファイル $2=handoff ファイル $3=残り pending の列挙 (省略可)
render_handoff_context() {
  local preamble_file="$1" handoff_file="$2" listing="${3:-}"
  local preamble body context context_length
  preamble=$(cat "$preamble_file" 2>/dev/null)
  body=$(cat "$handoff_file" 2>/dev/null)
  if [ -z "$preamble" ] || [ -z "$body" ]; then
    return 1
  fi

  context=$(join_context_parts "$preamble" "$body" "$listing")
  # 長さは jq の length で code point 数として計測する (byte 数ではない)。本文は上限を大きく
  # 超えうるため、引数長の上限があるコマンドライン引数ではなく標準入力で渡す。
  context_length=$(printf '%s' "$context" | jq -Rs 'length' 2>/dev/null)
  [[ "$context_length" =~ ^[0-9]+$ ]] || return 1

  if [ "$context_length" -gt "$CONTEXT_CHAR_LIMIT" ]; then
    context=$(join_context_parts "$preamble" "(session-handoff) handoff が長いため本文は注入していない。\`$handoff_file\` を Read で全文読了してから作業を開始すること。" "$listing")
  fi

  jq -n --arg ctx "$context" '{
    hookSpecificOutput: {
      hookEventName: "SessionStart",
      additionalContext: $ctx
    }
  }' 2>/dev/null
}

# 空でない部品を空行区切りで連結する。
join_context_parts() {
  printf '%s\n\n%s' "$1" "$2"
  if [ -n "$3" ]; then
    printf '\n\n%s' "$3"
  fi
}
