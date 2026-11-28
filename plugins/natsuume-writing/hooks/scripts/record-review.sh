#!/bin/bash
# record-review.sh
# /natsuume-writing:review の起動を検知し、args に書かれた既存の文書ファイルについて review の
# 記録を書く hook。PostToolUse (matcher `^Skill$`。Skill tool で起動したとき) と
# UserPromptExpansion (ユーザが `/natsuume-writing:review <args>` を直接入力したとき) に登録する。
# 記録の形式・置き場所と、使う関数の入出力は lib/review-records.sh のヘッダにある。
#
# policy: fail-open
#   記録は push gate (block-unreviewed-doc-push.sh) が照合する補助の情報で、書けなくても skill の
#   実行やプロンプトを止めない。記録が付かなかった文書は、push gate が deny して review の実行を
#   求める。
#
# ## I/O 契約
#
#   stdin : hook input JSON
#   stdout: 何も出さない
#   exit  : 常に 0 (jq が無い・入力が JSON でない・git が失敗した場合も 0)
#
# ## 対象の入力
#
#   - `hook_event_name == "PostToolUse"` かつ `tool_name == "Skill"` かつ
#     `tool_input.skill == "natsuume-writing:review"`。args は `tool_input.args` (無ければ空)
#   - `hook_event_name == "UserPromptExpansion"` かつ
#     `command_name == "natsuume-writing:review"`。args は `command_args` (無ければ空)
#
#   それ以外 (`natsuume-writing:draft` 等の他の skill・Skill 以外の tool・他の event) は何もしない。
#
# ## 手順
#
#   1. stdin を読む。jq が無ければ何もせず exit 0
#   2. 対象の入力でなければ exit 0
#   3. 相対 path の基準を入力の `cwd` (無ければ `$PWD`) にする
#   4. extract_review_paths <基準> <args> で、args から既存ファイルの path を取り出す
#   5. 取り出した各 path を record_review_path で記録する。repo の外のファイル・detached HEAD・
#      TAB か LF を含む path は record_review_path が記録しない。記録はそのファイルが属する
#      work tree の git-dir に書くため、入力の `cwd` と別の work tree (linked worktree 等) の
#      ファイルは、そちらの git-dir にそちらの branch で記録される

cat >/dev/null
exit 0
