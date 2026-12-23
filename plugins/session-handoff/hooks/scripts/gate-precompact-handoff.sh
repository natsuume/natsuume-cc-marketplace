#!/bin/bash
# gate-precompact-handoff.sh
# PreCompact (matcher `auto`) で発火し、handoff が未作成なら自動圧縮を止める。止めた後の作成指示は
# request-precompact-handoff.sh が、圧縮後の注入は inject-compact-handoff.sh が受け持つ。
#
# 出力: 圧縮を止めるときだけ {"decision":"block"} を出力する。止めないときは何も出力しない
# (PreCompact hook の stdout は要約への指示として扱われるため)。
#
# 次のいずれかに該当すれば止めない:
#   1. handoff_timing が pre-compact でない、または jq が無い
#   2. PreCompact の auto でない、または subagent の圧縮 (agent_id が非空)
#   3. git 管理外、または handoff ディレクトリ・状態ディレクトリを安全に用意できない
#   4. transcript が一定時間更新されていない。放置中の圧縮 (idle compaction) では Claude が
#      動いておらず、止めても handoff が書かれないため
#   5. window の残量が少ない、または見積もれない。圧縮を遅らせて上限に達すると、リクエスト自体が
#      失敗するため
#   6. この周期の handoff が書かれている
#   7. この周期で既に MAX_BLOCKS 回止めた。Claude が指示に従わない場合に圧縮を妨げ続けないため

exit 0
