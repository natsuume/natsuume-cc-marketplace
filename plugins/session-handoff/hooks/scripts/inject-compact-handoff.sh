#!/bin/bash
# inject-compact-handoff.sh
# SessionStart (matcher `compact`) で発火し、圧縮の直前に同じ session が書いた handoff を
# additionalContext として注入する。注入した handoff は consumed- に改名し、周期を終える
# (次の圧縮では新しい handoff を書かせる)。
#
# 対象は gate-precompact-handoff.sh が保存先を決めた handoff だけで、他の session の pending には
# 触れない。handoff が書かれていなければ何も注入せず、周期だけを終える。
#
# 次のいずれかに該当すれば何もしない:
#   1. handoff_timing が pre-compact でない、または jq が無い
#   2. SessionStart の compact でない、または subagent の圧縮 (agent_id が非空)
#   3. git 管理外、または handoff ディレクトリ・状態ディレクトリが安全に読めない

exit 0
