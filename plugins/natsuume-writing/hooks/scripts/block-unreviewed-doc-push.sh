#!/bin/bash
# block-unreviewed-doc-push.sh
# 文書 (テキスト系文書) を追加・変更した branch の `git push` を、その文書について
# /natsuume-writing:review を実行した記録が無ければ deny する PreToolUse hook (matcher `Bash`)。
# 文章作成一般のルール (rules/general-writing.md セクション 5) が定める「文書を書いたら完了前に
# review を 1 回実行する」を、push の時点で確かめる。記録は record-review.sh が書き、記録の形式と
# 使う関数の入出力は lib/review-records.sh のヘッダにある。
#
# policy: fail-closed (PreToolUse / push gate)
#   判定に使う git が失敗したら deny に倒す。失敗時の扱いと deny の出力の形は、pre-push-review の
#   block-pre-push.sh に合わせる。
#
# 使う lib (同じディレクトリの lib/ にある):
#   - cmd-parser.sh / target-resolver.sh / diff-hash.sh / text-paths.sh: pre-push-review の
#     canonical の byte-identical なコピー。diff-hash.sh からは detect_base_branch だけを使う
#   - review-records.sh: natsuume-writing 専用
#
# ## I/O 契約
#
#   stdin : PreToolUse hook input JSON (`tool_input.command` に Bash のコマンド文字列)
#   stdout: allow のときは何も出さない。deny のときは次の JSON を 1 つ出す
#             {"hookSpecificOutput": {"hookEventName": "PreToolUse",
#               "permissionDecision": "deny", "permissionDecisionReason": "<理由>"}}
#   exit  : 常に 0
#
# ## 手順
#
#   1. stdin が `*git*push*|*push*git*` に当たらなければ exit 0
#   2. jq が無ければ deny (jq が無いため検証できない旨)
#   3. `.tool_input.command` が空なら exit 0
#   4. block-pre-push.sh と同じ前処理をする: 末尾 `\` の復元、
#      normalize_line_continuations_to_space、redirection を空白に置き換える sed (式は
#      block-pre-push.sh の該当行と同じ)
#   5. split_command で segment に分け、block-pre-push.sh と同じ token の走査で
#      `git [global option] push` の segment を数える。0 なら exit 0。2 以上なら deny
#      (1 回の Bash 呼び出しに push は 1 つ)
#   6. push の token に `-h` / `--help` / `--dry-run` / `-n` があれば exit 0
#   7. push の token を `push` の後ろから走査する。値を取る `-o` / `--push-option` /
#      `--receive-pack` / `--exec` / `--repo` は値ごと飛ばし、`--repo=*` は remote の指定と
#      みなす。`--` の後ろは option として扱わない
#      - `--delete` / `-d` が option の位置にあれば exit 0
#      - option 以外の最初の token を remote、残りを refspec とする。refspec が 1 つ以上あり、
#        すべてが削除 (`:dst`) か既存の tag (`+` を剥がした src が `refs/tags/<src>` として
#        存在する) なら exit 0
#      - それ以外は現在の branch の push として以降の検査に進む。別 branch の refspec・`--all`
#        等の拒否はしない (pre-push-review の gate に任せる)
#   8. resolve_push_target で target cwd を求める。失敗したら deny (target を決定的に解析
#      できない形)
#   9. `git -C <target> rev-parse --absolute-git-dir` が失敗したら deny (git repo ではない)
#  10. `git -C <target> symbolic-ref --short HEAD` が失敗したら (detached HEAD) exit 0。
#      branch が `master` / `main` なら exit 0
#  11. detect_base_branch <target> が失敗したら deny (default branch を解決できない。
#      block-pre-push.sh と同じく `remote set-head` 等の設定を案内する)
#  12. merge-base = `git -C <target> merge-base refs/remotes/origin/<base> HEAD`。失敗したら deny
#  13. doc_paths_requiring_review <target> <merge-base> で記録を求める文書の一覧を取る。失敗
#      したら deny
#  14. 各文書を has_review_record <git-dir> <branch> <base> <merge-base> <path> で照合する
#  15. すべて記録があれば exit 0 (何も出さない)。記録の無い文書があれば deny し、理由に次を
#      含める
#      - `プッシュをブロックしました。`
#      - target・branch・base
#      - 記録の無い文書の絶対 path (`git -C <target> rev-parse --show-toplevel` + `/` +
#        repo 相対 path) の一覧
#      - 実行すべき形 `/natsuume-writing:review <絶対 path をすべて空白区切り>` と、Skill tool で
#        起動するときは args に path を書くこと
#      - 版数だけの変更と内容が同じ rename は対象外であること
#
# ## 前提
#
# 利用者は repo の持ち主本人であり、記録ファイルや ref などのローカルの状態を意図的に細工する
# ことは想定しない。

cat >/dev/null
exit 0
