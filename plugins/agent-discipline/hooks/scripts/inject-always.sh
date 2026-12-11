#!/bin/bash
# inject-always.sh
# SessionStart で「permission_mode に依らず常時適用」 すべき agent-discipline ルールの
# part 1/3 (hooks/prompts/always-1.md) を additionalContext として注入する。
# セッションのモデルは判定せず、全モデルへ同じ内容を配送する。
#
# ## 分割配送
#
# 常時ルール全文を 1 つの additionalContext に連結すると、Claude Code の inline
# 配送閾値 (約 9〜10K 文字/要素) を超えて persisted-output (2KB プレビューのみ) に劣化する。
# 本スクリプトは SessionStart で part 1 (delivery-note + always-1.md) のみを注入し、
# 残りは UserPromptSubmit の別スクリプトが最初のユーザプロンプト処理時に個別の要素として
# 配送する (本スクリプトの責務外):
#   - always-2.md / always-3.md … inject-rules-part.sh
#
# ## 配送済みマーカーの削除
#
# UserPromptSubmit 側の配送済みマーカー (`${XDG_STATE_HOME:-$HOME/.local/state}/agent-discipline/state/`
# 配下の `delivered-rules-2-<session_id>` / `delivered-rules-3-<session_id>` と、inject-auto.sh の
# `delivered-auto-<session_id>`) を、session_id が非空なら SessionStart のたびに削除する
# (`startup` 以外に `resume` / `clear` / `compact` でも発火するため、全要素を毎回再配送する)。
# 置き場所を決められないとき、またはディレクトリが無いとき (lib/state-dir.sh、#574) は削除しない。
#
# 置き場所は再起動で消えないため、SessionStart のたびに、更新から 7 日より経った自分の名前の
# マーカーも消す (lib/state-dir.sh の agent_discipline_prune_state_markers)。
#
# ## 自己修復指示
#
# Claude Code は hook の additionalContext 1 要素が inline 閾値 (約 9〜10K 文字、UTF-16
# code unit 基準) を超えると本文をファイルへ退避し、`<persisted-output>` スタブ (退避パス +
# 先頭 2KB プレビュー) のみを context に載せる。分割配送で全要素は 8,000 字以下に収まって
# いるが、閾値変動・ペイロード増加で劣化が起きても「退避ファイルを読み直せば機能する」
# 状態を保つため、additionalContext の最先頭 (delivery-note より前 = プレビュー 2KB に
# 必ず入る位置) に自己修復指示 1 段落を必ず置く:
#
# - 文言はプレビューを圧迫しないよう 200 字以内とし、「persisted-output として退避されている
#   場合は」という条件付き文言にする (inline 配送時に読んでも違和感がないこと)。指示には
#   「退避ファイル (スタブに記載されたパス) を Read で全文読了してから作業を開始する」ことを
#   明記する
# - 文言は本スクリプト内の SELF_HEAL 定数が保持する (md ファイル側には置かずスクリプト側で
#   付与する)
#
# ## delivery-note と 8K ガード
#
# additionalContext は次の順に組み立てる:
#
#   SELF_HEAL + 空行 + delivery-note.md + 改行 + `(参照パス) <prompts dir>` + 空行 + always-1.md
#
# delivery-note.md と always-1.md は、先頭の保守者向け HTML コメントと直後の空行を除いた本文を
# 使う (lib/prompt-body.sh の read_agent_discipline_prompt)。
#
# delivery-note.md は常時ルールが複数メッセージに分割配送される旨の短い前置き、
# `(参照パス)` 行は実行時に解決した prompts ディレクトリの絶対パスである。実パスは実行環境
# 依存で長さが非有界のため、組み立てた全文の文字数を計測し、8,000 を超える場合は
#   (i) 実パス行を落として再計測 → (ii) それでも超える場合は delivery-note 全体を落として再計測
# の順で段階的に縮退する。SELF_HEAL と always-1.md は不落単位 (ESSENTIAL) であり、いかなる
# 場合も落とさない。ESSENTIAL 単体が 8,000 字を超える場合、ガードは超過を許容する
# (best effort) — persisted-output 化されたときにこそ自己修復指示が必要になるため、その場合も
# 指示を先頭に残すことを優先する。
#
# 文字数は bash 組み込みの `${#変数}` で数える。bash は hook を実行する環境の locale
# (LC_ALL / LC_CTYPE / LANG) に従い、UTF-8 locale では文字 (code point) 数、C / POSIX 等の
# 単一バイト locale ではバイト数を返す。そのため単一バイト locale では日本語の payload が
# バイト数で計上され、それが 8,000 を超えると上記の縮退が発動する。外部コマンド (`wc -m` 等) は
# locale の扱いが実装 (GNU / BSD / uutils coreutils) によって異なるため使わない。
#
# ## 出力 JSON 形状
#
#   {
#     "hookSpecificOutput": {
#       "hookEventName": "<入力の hook_event_name をそのまま echo>",
#       "additionalContext": "<上記の組み立て結果>"
#     }
#   }
#
# ## fail-open 条件
#
# - jq 不在
# - stdin が不正 JSON / hook_event_name が空
# - always-1.md が読めない (空文字列を含む)
# - delivery-note.md が読めない場合は delivery-note 無しで ESSENTIAL のみ注入する
#   (ペイロード単位の fail-open)
# - 配送済みマーカーの削除失敗は無視して注入を継続する
#
# auto mode 限定の方針 (after 系 = commit→push→PR→merge 自走) は inject-auto.sh が別途配送する。

if ! command -v jq >/dev/null 2>&1; then
  exit 0
fi

INPUT=$(cat)

# hook_event_name / session_id を 1 回の jq 呼び出しで取得する。
{ read -r HOOK_EVENT; read -r SESSION_ID; } < <(
  printf '%s' "$INPUT" | jq -r '
    (.hook_event_name // ""),
    (.session_id // "")
  ' 2>/dev/null
)

if [ -z "$HOOK_EVENT" ]; then
  exit 0
fi

SAFE_SESSION_ID=""
if [ -n "$SESSION_ID" ]; then
  SAFE_SESSION_ID=$(printf '%s' "$SESSION_ID" | tr -cd 'A-Za-z0-9._-')
fi

SCRIPT_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
if [ -z "$SCRIPT_DIR" ] || [ ! -r "$SCRIPT_DIR/lib/prompt-body.sh" ] \
  || [ ! -r "$SCRIPT_DIR/lib/state-dir.sh" ]; then
  exit 0
fi
# shellcheck source=plugins/agent-discipline/hooks/scripts/lib/state-dir.sh
source "$SCRIPT_DIR/lib/state-dir.sh" || exit 0

# SessionStart のたびに、UserPromptSubmit 側の配送済みマーカーを削除する
# (resume / clear / compact のたびに全要素を再配送するため)。
# 置き場所を決められないとき、または state dir が無いときは何も消さない。
if [ -n "$SAFE_SESSION_ID" ] && STATE_DIR=$(agent_discipline_existing_state_dir state); then
  rm -f \
    "$STATE_DIR/delivered-rules-2-$SAFE_SESSION_ID" \
    "$STATE_DIR/delivered-rules-3-$SAFE_SESSION_ID" \
    "$STATE_DIR/delivered-auto-$SAFE_SESSION_ID" \
    2>/dev/null
fi

# 再開した session のチェック済みマーカーを、下の古いマーカーの削除で消さないよう、更新時刻を
# 新しくする。名前は check-uncommitted-on-session-start.sh と同じく、session_id を英数と
# ハイフンだけにしたもの。マーカーが無いときと、置き場所が無いときは何もしない。
if [ -n "$SESSION_ID" ] && MARKERS_DIR=$(agent_discipline_existing_state_dir markers); then
  CHECKED_SESSION_ID=$(printf '%s' "$SESSION_ID" | tr -dc 'a-zA-Z0-9-')
  if [ -n "$CHECKED_SESSION_ID" ] && [ -f "$MARKERS_DIR/$CHECKED_SESSION_ID.checked" ]; then
    touch "$MARKERS_DIR/$CHECKED_SESSION_ID.checked" 2>/dev/null
  fi
fi

# 更新から 7 日より経った自分の名前のマーカーを消す (置き場所は再起動で消えないため)。
agent_discipline_prune_state_markers

# shellcheck source=plugins/agent-discipline/hooks/scripts/lib/prompt-body.sh
source "$SCRIPT_DIR/lib/prompt-body.sh" || exit 0

PROMPTS_DIR=$(cd "$(dirname "$0")/../prompts" 2>/dev/null && pwd)

CORE=$(read_agent_discipline_prompt "$PROMPTS_DIR/always-1.md")
if [ -z "$CORE" ]; then
  exit 0
fi

# 自己修復指示 (ヘッダ「自己修復指示」節)。additionalContext の最先頭に必ず置く。
SELF_HEAL='(自己修復) このメッセージが persisted-output として退避されている場合は、スタブに記載されたパスの退避ファイルを Read で全文読了してから作業を開始すること。'

NOTE=$(read_agent_discipline_prompt "$PROMPTS_DIR/delivery-note.md")
PATH_LINE="(参照パス) $PROMPTS_DIR"

# additionalContext を組み立てた後の全文文字数を計測し、8,000 字を超える場合は
# (i) 実パス行を落として再計測 → (ii) それでも超えるなら delivery-note 全体を落として再計測、
# の順で段階的に縮退する。ESSENTIAL (= SELF_HEAL + CORE) はいかなる場合も落とさない。
# ESSENTIAL 単体が 8,000 字を超える場合は超過を許容する (best effort、ヘッダ参照)。
# 文字数は locale に従う bash 組み込みの `${#変数}` で数える (ヘッダ「delivery-note と 8K ガード」参照)。
ESSENTIAL="$SELF_HEAL

$CORE"

if [ -n "$NOTE" ]; then
  FULL="$SELF_HEAL

$NOTE
$PATH_LINE

$CORE"
else
  FULL="$ESSENTIAL"
fi

LEN=${#FULL}

if [ "$LEN" -gt 8000 ] && [ -n "$NOTE" ]; then
  FULL="$SELF_HEAL

$NOTE

$CORE"
  LEN=${#FULL}
fi

if [ "$LEN" -gt 8000 ]; then
  FULL="$ESSENTIAL"
fi

jq -n --arg evt "$HOOK_EVENT" --arg ctx "$FULL" '{
  hookSpecificOutput: {
    hookEventName: $evt,
    additionalContext: $ctx
  }
}'
