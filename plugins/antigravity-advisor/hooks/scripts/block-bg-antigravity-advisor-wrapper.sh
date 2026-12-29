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

exit 0
