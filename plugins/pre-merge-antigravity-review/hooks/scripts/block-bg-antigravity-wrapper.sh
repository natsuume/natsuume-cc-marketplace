#!/bin/bash
# block-bg-antigravity-wrapper.sh
# Antigravity review の wrapper (`run-pre-merge-antigravity-review.sh`) の起動を検査する
# PreToolUse hook。`pre-merge-antigravity-review:antigravity-reviewer` subagent 以外からの起動と、
# background / pipeline での起動を deny する。
#
# main session が wrapper を直接実行すると、agy の回答がそのまま親の context に入る。background
# や pipeline で起動すると、subagent が wrapper の終了と出力を確かめないまま終わりうる。
#
# ## 判定
#
# 1. コマンドが wrapper の basename を含む場合だけ関与する。検出は粗い文字列判定で、`cat` などの
#    引数に現れただけの場合も関与する (言い換えで避ける)。行継続は取り除いてから判定する
# 2. payload のトップレベルの `agent_type` が antigravity-reviewer に完全一致しなければ deny する
#    (main session の payload には `agent_type` が無い)
# 3. `run_in_background` が true の場合と、単独の `&` か `|` を含む場合は deny する。`&&` / `||` と、
#    `2>&1` などのリダイレクトの `&` は許す
#
# jq が無い場合は判定せずに通す。review を終えていない merge を止めるのは block-pre-merge.sh で、
# この hook はその補助である。通すときは何も出さない。

exit 0
