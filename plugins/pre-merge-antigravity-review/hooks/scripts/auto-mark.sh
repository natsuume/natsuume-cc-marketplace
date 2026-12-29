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
#   4 まで進んだ終了では、wrapper が書いた結果のファイルも消す (agy の回答を残さないため)。
#   1 で終える場合は消さない。前の wrapper の完了通知で再開した subagent の終了が、起動し直した
#   review の結果を、読まれる前に消さないようにするため
# - PostToolUseFailure (Agent / Task): 起動自体の失敗。pending を消す
#
# どの経路でも、昇格済みの final には触れない。git や jq が使えないなどの環境の失敗では何もせず
# exit 0 で終わる (記録ができないので、merge gate が deny する)。
#
# 記録は、merge gate と同じく hook payload の `cwd` の repo に置く。`cwd` が無いか移動できない場合は
# hook プロセスの cwd の repo を使う。別の repo で review した記録は、merge gate が見つけられず
# deny になる。

# 想定していない非 0 終了を stderr に知らせる。終了コードは変えない。
report_unexpected_exit() {
  local status=$?
  if [ "$status" -ne 0 ]; then
    printf '[pre-merge-antigravity-review/auto-mark] hook が終了コード %s で終わりました。review の記録が更新されず、merge gate が deny する可能性があります。\n' "$status" >&2
  fi
}
trap report_unexpected_exit EXIT

REVIEWER_AGENT_TYPE="pre-merge-antigravity-review:antigravity-reviewer"
AGENT_ID_PATTERN='^[A-Za-z0-9._-]{1,128}$'
RECORD_PR_PATTERN='^pr=[0-9]+$'
RECORD_HEAD_PATTERN='^head=[0-9a-f]{40}$'

INPUT=$(cat)

# 対象の subagent に関係しない payload では jq を起動しない。
case "$INPUT" in
  *"$REVIEWER_AGENT_TYPE"*) ;;
  *) exit 0 ;;
esac
command -v jq > /dev/null 2>&1 || exit 0

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/markers.sh
source "$SCRIPT_DIR/lib/markers.sh" || exit 0

# 引数: <jq の式>。payload に対する結果を出す。
payload_value() {
  printf '%s' "$INPUT" | jq -r "$1" 2> /dev/null
}

# 引数: <report を取り出す jq の式>。判定 (pass / findings / invalid) を出す。許可した値の行
# だけを数えると、`Status: pass` と未知の値が並んだ report を通してしまうため、`Status: ` で
# 始まる行をすべて数える。
report_status() {
  local status
  status=$(payload_value "$1"' | if type != "string" then "invalid" else
    [gsub("\r\n"; "\n") | split("\n")[] | select(startswith("Status: "))]
    | if length == 1 and (.[0] | test("^Status: (pass|findings)$"))
      then .[0] | ltrimstr("Status: ")
      else "invalid" end
    end')
  case "$status" in
    pass | findings) printf '%s' "$status" ;;
    *) printf 'invalid' ;;
  esac
}

# 引数: <path> <内容>。path が無いときだけ、内容を書き終えたファイルを置く。`ln` は path が既に
# あると失敗するため、存在の確認と作成の間に他のプロセスが作った場合も上書きしない。
create_record_exclusively() {
  local path="$1" temporary status=0
  temporary=$(mktemp "${path}.tmp.XXXXXX" 2> /dev/null) || return 1
  printf '%s' "$2" > "$temporary" 2> /dev/null && ln "$temporary" "$path" 2> /dev/null || status=1
  rm -f "$temporary" 2> /dev/null
  return "$status"
}

# 引数: <path> <内容>。既にあれば置き換える。
replace_record() {
  local path="$1" temporary
  temporary=$(mktemp "${path}.tmp.XXXXXX" 2> /dev/null) || return 1
  if printf '%s' "$2" > "$temporary" 2> /dev/null && mv -f "$temporary" "$path" 2> /dev/null; then
    return 0
  fi
  rm -f "$temporary" 2> /dev/null
  return 1
}

is_regular_file() {
  [ -f "$1" ] && [ ! -L "$1" ]
}

discard_pending() {
  rm -f "$PENDING_RECORD" 2> /dev/null
}

# 1 日より古い launch と handback の記録を消す。分単位の -mmin は、日数の丸め方が GNU と BSD の
# find で違うのを避けるために使う。
prune_stale_records() {
  find "$GIT_DIR_PATH" -maxdepth 1 -type f \
    \( -name "${ANTIGRAVITY_LAUNCH_RECORD_PREFIX}*" -o -name "${ANTIGRAVITY_HANDBACK_RECORD_PREFIX}*" \) \
    -mmin +1440 -exec rm -f {} + 2> /dev/null
}

handle_subagent_start() {
  local head
  [ ! -e "$DONE_RECORD" ] || return 0
  [ ! -e "$LAUNCH_RECORD" ] || return 0
  head=$(git rev-parse --verify HEAD 2> /dev/null) || return 0
  prune_stale_records
  create_record_exclusively "$LAUNCH_RECORD" "$head"
}

handle_handback() {
  local delivered status
  [ "$(payload_value '.tool_name // empty')" = "SubagentHandback" ] || return 0
  delivered=$(payload_value '
    .tool_response
    | if type == "string" then (try fromjson catch null) else . end
    | if type == "object" and .success == false then "false" else "true" end')
  [ "$delivered" != "false" ] || return 0
  is_regular_file "$LAUNCH_RECORD" || return 0
  [ ! -e "$DONE_RECORD" ] || return 0
  if [ -e "$HANDBACK_RECORD" ] || [ -L "$HANDBACK_RECORD" ]; then
    status="invalid"
  else
    status=$(report_status '.tool_input.message')
  fi
  replace_record "$HANDBACK_RECORD" "$status"
}

# pending が、現在の HEAD を review した記録として正しいか。引数: <現在の HEAD の SHA>
pending_matches_head() {
  local pr_line head_line
  is_regular_file "$PENDING_RECORD" || return 1
  pr_line=$(sed -n '1p' "$PENDING_RECORD" 2> /dev/null)
  head_line=$(sed -n '2p' "$PENDING_RECORD" 2> /dev/null)
  [[ "$pr_line" =~ $RECORD_PR_PATTERN ]] || return 1
  [[ "$head_line" =~ $RECORD_HEAD_PATTERN ]] || return 1
  [ -z "$(sed -n '3,$p' "$PENDING_RECORD" 2> /dev/null)" ] || return 1
  [ "${head_line#head=}" = "$1" ]
}

handle_subagent_stop() {
  local launch_head current_head status
  [ "$(payload_value '.stop_hook_active == false')" = "true" ] || return 0

  if ! is_regular_file "$LAUNCH_RECORD" || [ -e "$DONE_RECORD" ]; then
    rm -f "$LAUNCH_RECORD" "$HANDBACK_RECORD" 2> /dev/null
    discard_pending
    return 0
  fi

  launch_head=$(cat "$LAUNCH_RECORD" 2> /dev/null)
  create_record_exclusively "$DONE_RECORD" "$launch_head"
  [ -e "$DONE_RECORD" ] || return 0
  rm -f "$LAUNCH_RECORD" "$RESULT_FILE" 2> /dev/null

  if is_regular_file "$HANDBACK_RECORD"; then
    status=$(cat "$HANDBACK_RECORD" 2> /dev/null)
  elif [ -e "$HANDBACK_RECORD" ] || [ -L "$HANDBACK_RECORD" ]; then
    status="invalid"
  else
    status=$(report_status '.last_assistant_message')
  fi
  rm -f "$HANDBACK_RECORD" 2> /dev/null

  current_head=$(git rev-parse --verify HEAD 2> /dev/null) || current_head=""
  case "$status" in
    pass | findings)
      if [ -n "$current_head" ] && [ "$launch_head" = "$current_head" ] \
        && pending_matches_head "$current_head" \
        && mv -f "$PENDING_RECORD" "$FINAL_RECORD" 2> /dev/null; then
        return 0
      fi
      ;;
  esac
  discard_pending
}

EVENT=$(payload_value '.hook_event_name // empty')
if [ "$EVENT" = "PostToolUseFailure" ]; then
  AGENT_TYPE=$(payload_value '.tool_input.subagent_type? // empty')
else
  AGENT_TYPE=$(payload_value '.agent_type // empty')
fi
[ "$AGENT_TYPE" = "$REVIEWER_AGENT_TYPE" ] || exit 0

PAYLOAD_CWD=$(payload_value '.cwd // empty')
case "$PAYLOAD_CWD" in
  /*) cd "$PAYLOAD_CWD" 2> /dev/null || true ;;
esac
GIT_DIR_PATH=$(git rev-parse --absolute-git-dir 2> /dev/null) || exit 0
PENDING_RECORD=$(antigravity_pending_record_path "$GIT_DIR_PATH") || exit 0
FINAL_RECORD=$(antigravity_final_record_path "$GIT_DIR_PATH") || exit 0
RESULT_FILE=$(antigravity_result_path "$GIT_DIR_PATH") || exit 0

if [ "$EVENT" = "PostToolUseFailure" ]; then
  discard_pending
  exit 0
fi

AGENT_ID=$(payload_value '.agent_id // empty')
[[ "$AGENT_ID" =~ $AGENT_ID_PATTERN ]] || exit 0
LAUNCH_RECORD=$(antigravity_launch_record_path "$GIT_DIR_PATH" "$AGENT_ID") || exit 0
DONE_RECORD=$(antigravity_done_record_path "$GIT_DIR_PATH" "$AGENT_ID") || exit 0
HANDBACK_RECORD=$(antigravity_handback_record_path "$GIT_DIR_PATH" "$AGENT_ID") || exit 0

case "$EVENT" in
  SubagentStart) handle_subagent_start ;;
  PostToolUse) handle_handback ;;
  SubagentStop) handle_subagent_stop ;;
esac

exit 0
