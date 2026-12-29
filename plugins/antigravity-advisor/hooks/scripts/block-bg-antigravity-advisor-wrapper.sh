#!/bin/bash
# block-bg-antigravity-advisor-wrapper.sh
# 相談の wrapper (`run-antigravity-advisor.sh`) の起動を検査する PreToolUse hook。
# `antigravity-advisor:antigravity-advisor-runner` subagent 以外からの起動と、background /
# pipeline での起動を deny する。
#
# main session や通常の subagent が wrapper を直接実行すると、相談の待ち時間と出力がその context
# に入る。background や pipeline で起動すると、runner が wrapper の終了と出力を確かめないまま
# 終わりうる。
#
# ## 判定
#
# 1. コマンドが wrapper の basename を含む場合だけ関与する。検出は粗い文字列判定で、`cat` などの
#    引数に現れただけの場合も関与する (言い換えで避ける)。行継続は取り除いてから判定する
# 2. payload のトップレベルの `agent_type` が runner に完全一致しなければ deny する (main session の
#    payload には `agent_type` が無い)
# 3. `run_in_background` が true の場合と、単独の `&` か `|` を含む場合は deny する。`&&` / `||` と、
#    `2>&1` などのリダイレクトの `&` は許す
#
# agy の直接の起動は検査しない。相談以外で agy を使う経路 (利用枠の取得や PR のレビュー) があり、
# コマンドの文字列だけでは区別できないためである。
#
# jq が無い場合は判定せずに通す。通すときは何も出さない。

WRAPPER_BASENAME="run-antigravity-advisor.sh"
RUNNER_AGENT_TYPE="antigravity-advisor:antigravity-advisor-runner"

INPUT=$(cat)

if ! command -v jq > /dev/null 2>&1; then
  exit 0
fi

COMMAND=$(printf '%s' "$INPUT" | jq -r '.tool_input.command // empty' 2> /dev/null) || exit 0
COMMAND="${COMMAND//\\$'\n'/}"
case "$COMMAND" in
  *"$WRAPPER_BASENAME"*) ;;
  *) exit 0 ;;
esac

deny() {
  jq -n --arg reason "$1" '{
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: $reason
    }
  }'
  exit 0
}

AGENT_TYPE=$(printf '%s' "$INPUT" | jq -r '.agent_type // empty' 2> /dev/null) || AGENT_TYPE=""
if [ "$AGENT_TYPE" != "$RUNNER_AGENT_TYPE" ]; then
  deny "Antigravity への相談の wrapper の起動をブロックしました。\`${WRAPPER_BASENAME}\` は \`${RUNNER_AGENT_TYPE}\` subagent だけが起動できます。相談の待ち時間と出力を親の context に入れないための制限です。

Agent tool で subagent_type=\"${RUNNER_AGENT_TYPE}\", model=\"sonnet\" を起動し、相談 request の全文を prompt として渡してください (手順は \`/antigravity-advisor:consult\`)。subagent の中にいる場合は起動せず、相談 request を最終報告で親へ返してください。起動 mode は指定しません。report は completion notification (SubagentHandback / SubagentStop) で届きます。

wrapper を起動せずにファイルを参照したいだけの場合は、Read tool を使うか、wrapper の名前を含まない形にコマンドを言い換えてください。"
fi

RUN_IN_BACKGROUND=$(printf '%s' "$INPUT" | jq -r '.tool_input.run_in_background // false' 2> /dev/null) || RUN_IN_BACKGROUND="false"

# 逐次実行の `&&` / `||` と、リダイレクトの `&` (`2>&1`・`&> file` 等) を取り除き、残った `&` か
# `|` を background / pipeline とみなす。quote の内側かどうかは区別しない。
REMAINDER=$(printf '%s' "$COMMAND" | sed -E 's/&&|\|\|/ /g; s/[0-9]*[<>]&[0-9-]+/ /g; s/&>>?/ /g')
case "$REMAINDER" in
  *"&"* | *"|"*) HAS_PARALLEL_SEPARATOR="true" ;;
  *) HAS_PARALLEL_SEPARATOR="false" ;;
esac

if [ "$RUN_IN_BACKGROUND" = "true" ] || [ "$HAS_PARALLEL_SEPARATOR" = "true" ]; then
  deny "Antigravity への相談の wrapper の background / pipeline での起動をブロックしました。runner が wrapper の終了と出力を確かめないまま終わる可能性があります。

wrapper は、\`run_in_background\` を指定しない単独の Bash コマンドとして 1 回だけ起動してください。"
fi

exit 0
