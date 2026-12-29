#!/bin/bash
# auto-mark.sh
# `pre-merge-antigravity-review:antigravity-reviewer` subagent の lifecycle hook。wrapper が
# 書いた仮の記録 (pending) を、subagent が review を終えたことを確かめてから正式な記録 (final)
# に昇格する。merge gate (block-pre-merge.sh) は final だけを見る。ファイルの名前と内容は
# lib/markers.sh を参照。
#
# wrapper の成功だけで final を書かないのは、wrapper が exit 0 でも、agy の回答が形式を満たさず
# subagent が `Status: execution-failed` を返すことがあるためである。
#
# ## report の届き方
#
# auto mode では、subagent の report は SubagentHandback tool の `message` として親へ届く。
# SubagentStop と PostToolUse (SubagentHandback) の順は Claude Code の版で異なる:
#
# - PostToolUse が先の版: SubagentStop の `last_assistant_message` に report が入らない。
#   PostToolUse で Status を判定して handback の記録に書き、SubagentStop がそれを使う
# - SubagentStop が先の版: `last_assistant_message` に report が入る。SubagentStop がそれを判定
#   し、後から発火する PostToolUse は done の記録を見て何も書かない
#
# ## Status の判定
#
# report (文字列) に `Status: ` で始まる行がちょうど 1 つあり、`^Status: (pass|findings)$` に
# 一致するときだけ有効とする。`skipped`・`execution-failed`・未知の値・欠落・重複・文字列以外は
# 無効である。
#
# ## イベントごとの動作
#
# agent_type (PostToolUseFailure では tool_input.subagent_type) が antigravity-reviewer に完全
# 一致しなければ何もしない。agent_id が `^[A-Za-z0-9._-]{1,128}$` に一致しなければ、ファイルに
# 触れない。
#
# - SubagentStart: HEAD の SHA を launch の記録に排他的に書く。done か launch の記録が既にあれば
#   書かない (同じ agent_id の再開で、review していない HEAD に記録を作らないため)。あわせて、
#   1 日より古い launch と handback の記録を消す。done の記録は消さない (再開できる期間は利用者の
#   設定で延びるため)
# - PostToolUse (SubagentHandback): launch の記録があり done の記録が無いときだけ、
#   `tool_input.message` の判定 (pass / findings / invalid) を handback の記録に書く。2 回目以降の
#   hand-back は invalid にする。`tool_response.success` が false (未配信) なら書かない
# - SubagentStop: `stop_hook_active` が false のときだけ、次の順に進む
#   1. launch の記録が無い、または done の記録が既にあれば、pending を消して終わる
#   2. done の記録を排他的に作り、作れたことを確かめてから launch の記録を消す。作れなければ
#      何も消さずに終わり、次の stop に委ねる
#   3. handback の記録があればその値を使って消し、無ければ `last_assistant_message` を判定する
#   4. Status が有効で、launch の HEAD・現在の HEAD・pending の head が一致し、pending が symlink で
#      ない通常ファイルで 2 行の形式を満たすときだけ、pending を final に rename する。それ以外は
#      pending を消す
# - PostToolUseFailure (Agent / Task): 起動自体の失敗。pending を消す
#
# どの経路でも、昇格済みの final には触れない。git や jq が使えないなどの環境の失敗では何もせず
# exit 0 で終わる (記録ができないので、merge gate が deny する)。
#
# 記録は hook が発火した時点の cwd の repo に置く。別の repo で review した記録は、merge gate が
# 見つけられず deny になる。

exit 0
