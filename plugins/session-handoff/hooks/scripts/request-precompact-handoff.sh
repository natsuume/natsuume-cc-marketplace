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

exit 0
