#!/bin/bash
# block-pre-merge.sh
# Antigravity review を終えていない PR の `gh pr merge` を止める PreToolUse hook (merge gate)。
# review を終えた証拠は、merge を実行する repo の git-dir 直下にあるローカル記録 (final) で、
# PR 番号と現在の head SHA の両方に一致するときだけ merge を通す。PR の変更がテキスト系文書
# だけの場合は記録を求めずに通す。GitHub には何も書かず、gh は PR 番号と、head・base の commit
# の取得だけに使う。
#
# pre-merge-cross-review の merge gate とは独立に判定する。両方の plugin を入れた環境では、
# それぞれの gate がそれぞれの記録を求めるため、merge には両方の review が要る。
#
# ## 判定の流れ
#
# 1. Bash のコマンドが `gh pr merge` の連続列を含む場合だけ関与する。検出は粗い文字列判定で、
#    含まないコマンドには何も出さずに exit 0 で終わる。行継続 (`\` + 改行) は bash と同じく
#    取り除いてから判定する
# 2. `--auto` / `--admin` / `--repo` / `-R` の文字列を含む場合は、記録の有無によらず deny する。
#    `--auto` は gate の確認と実際の merge を分離し、`--admin` は branch protection を迂回し、
#    `--repo` / `-R` は照合する repo と merge する repo を食い違わせるため
# 3. 正規形 `gh pr merge [<全数字 1 語>] [フラグ]...` に完全一致しなければ deny する。番号は
#    `gh pr merge` の直後だけに置ける。フラグは長フラグ (`--name` / `--name=value`) と単文字の
#    短フラグ (`-d`) だけを受け付ける。短フラグの束ね形 (`-dR`) は `-R` を隠せるため受け付けない。
#    リダイレクト・連結・quote・`$` の展開を含む形も、gate の解釈と shell の挙動が食い違いうる
#    ため受け付けない。コマンドの前後の空白・空行・`;` は照合の前に落とす
# 4. 照合する repo は hook payload の `cwd` とする。欠落・空・非絶対パス・不在・cd 不能は deny
#    する (hook プロセスの cwd では代用しない)
# 5. `gh pr view --json number,headRefOid,baseRefOid` で PR を得る。失敗した場合と、番号・
#    head SHA が得られない場合は deny する
# 6. PR の base commit (baseRefOid) と head SHA の merge-base から head までの変更がテキスト系文書
#    だけ (lib/text-paths.sh) なら、記録を照合せずに通す。ローカルの remote-tracking ref は、
#    base branch の実際の履歴と食い違うことがあるため使わない。base commit が不正なときと、
#    ローカルに無いときなど判定が成り立たないときは 7 へ進む
# 7. final (lib/markers.sh) が symlink でない通常ファイルで、2 行の形式を満たし、PR 番号と
#    head SHA の両方が一致すれば通す。それ以外は deny し、
#    `pre-merge-antigravity-review:antigravity-reviewer` の起動を案内する
#
# 関与したコマンドで判定できない状況 (jq / gh が無い、payload を解析できない、lib を読めない等)
# は、すべて deny にする (fail-closed)。
#
# ## 出力
#
# permissionDecision は deny だけを出す。通すときは何も出さず、既定の許可フローに委ねる。記録は
# 書き換えず、消さない (head SHA が変われば自然に一致しなくなる)。

REVIEWER_AGENT_TYPE="pre-merge-antigravity-review:antigravity-reviewer"

INPUT=$(cat)

# 大半の Bash 呼び出しは merge と無関係なので、jq を起動する前に raw payload で抜ける。jq が
# 無い環境ではこれが唯一の関与条件になるため、`gh`・`pr`・`merge` がこの順に現れるものを
# すべて残す。行継続は payload の中で `\\` + `\n` の 4 文字になっているので、先に取り除く。
INPUT_SCAN="${INPUT//\\\\\\n/}"
case "$INPUT_SCAN" in
  *gh*pr*merge*) ;;
  *) exit 0 ;;
esac

# jq を使えないとき・payload を解析できないときの deny。reason は JSON のエスケープが要らない
# 固定文だけを渡す。
deny_without_jq() {
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$1"
  exit 0
}

deny() {
  jq -n --arg reason "$1" '{
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: $reason
    }
  }'
  exit 0
}

if ! command -v jq > /dev/null 2>&1; then
  deny_without_jq "マージをブロックしました。jq が見つからないため、Antigravity review を終えているかを検証できません。jq をインストールしてから、もう一度 gh pr merge を実行してください。"
fi

if ! COMMAND=$(printf '%s' "$INPUT" | jq -r '.tool_input.command // empty' 2> /dev/null); then
  deny_without_jq "マージをブロックしました。hook payload を解析できず、Antigravity review を終えているかを検証できません。コマンドを言い換えても解消しない場合は、plugin の不具合として報告してください。"
fi
[ -n "$COMMAND" ] || exit 0

# 行継続は bash と同じく削除して前後の語をつなぐ。残った改行はコマンドの区切りなので `;` に
# し、空白の並びは 1 つにする。
COMMAND="${COMMAND//\\$'\n'/}"
NORMALIZED=$(printf '%s' "$COMMAND" | tr '\n\r\t' ';; ' | tr -s ' ')

case "$NORMALIZED" in
  *"gh pr merge"*) ;;
  *) exit 0 ;;
esac

case "$NORMALIZED" in
  *--auto* | *--admin*)
    deny "マージをブロックしました。\`--auto\` (遅延 merge の予約) と \`--admin\` (branch protection の迂回) は、この gate の対象外の merge を作るためサポートしません。

Antigravity review を終えたうえで、\`--auto\` / \`--admin\` を外した \`gh pr merge\` を実行してください。"
    ;;
  *--repo* | *-R*)
    deny "マージをブロックしました。repo を指定した merge (\`--repo\` / \`-R\`) はサポートしません。gate が照合する repo と、実際に merge する repo が食い違う可能性があります。

対象の repo のディレクトリに移動し、repo の指定を外した \`gh pr merge\` を単独のコマンドとして実行してください。"
    ;;
esac

# コマンドの前後にあるだけの区切りと空白を落とす。途中の区切りは複数のコマンドの連結を
# 表すので残し、下の正規形の照合で deny する。
while :; do
  case "$NORMALIZED" in
    " "* | ";"*) NORMALIZED="${NORMALIZED#?}" ;;
    *" " | *";") NORMALIZED="${NORMALIZED%?}" ;;
    *) break ;;
  esac
done

if ! printf '%s' "$NORMALIZED" \
  | grep -qE '^gh pr merge( [0-9]+)?(( --[A-Za-z0-9][A-Za-z0-9=/._:@+-]*)|( -[A-Za-z0-9]))*$'; then
  deny "マージをブロックしました。この gate が受け付けるのは \`gh pr merge [<番号>] [フラグ]\` の単独のコマンドだけです。番号は \`gh pr merge\` の直後に置き、フラグは \`--name\` / \`--name=value\` か単文字の \`-d\` の形にしてください。

リダイレクト・他のコマンドとの連結・quote・変数展開・短フラグの束ね形 (\`-dR\` 等) を含む形は、gate の解釈と shell の挙動が食い違う可能性があるため受け付けません (例: \`gh pr merge 123 --squash\`)。"
fi

# 正規形なので、`gh pr merge` の直後の語は番号・フラグ・無しのどれかである。
TARGET="${NORMALIZED#gh pr merge}"
TARGET="${TARGET# }"
TARGET="${TARGET%% *}"
case "$TARGET" in
  -*) TARGET="" ;;
esac

if ! command -v gh > /dev/null 2>&1; then
  deny "マージをブロックしました。gh が見つからないため、対象 PR の番号と head SHA を取得できません。gh CLI をインストールして \`gh auth login\` を済ませてから、もう一度 \`gh pr merge\` を実行してください。"
fi

# merge が実行されるのは payload の `cwd` で、hook プロセスの cwd とは限らない。決められない
# ときに hook の cwd で代用すると、別の repo の記録で merge を通しうるため deny する。
PAYLOAD_CWD=$(printf '%s' "$INPUT" | jq -r '.cwd // empty' 2> /dev/null) || PAYLOAD_CWD=""
CWD_PROBLEM=""
case "$PAYLOAD_CWD" in
  "") CWD_PROBLEM="hook payload に cwd がありません" ;;
  /*)
    (cd "$PAYLOAD_CWD") 2> /dev/null \
      || CWD_PROBLEM="hook payload の cwd (\`${PAYLOAD_CWD}\`) に移動できません"
    ;;
  *) CWD_PROBLEM="hook payload の cwd (\`${PAYLOAD_CWD}\`) が絶対パスではありません" ;;
esac
if [ -n "$CWD_PROBLEM" ]; then
  deny "マージをブロックしました。${CWD_PROBLEM}。照合する repo を決められないため、判定せずに deny します。

merge 対象の repo のディレクトリが存在し、アクセスできる状態にしてから、もう一度 \`gh pr merge\` を実行してください。"
fi

# 引数: <PR 番号。空なら current branch の PR>
view_pull_request() {
  cd "$PAYLOAD_CWD" || return 1
  if [ -n "$1" ]; then
    gh pr view "$1" --json number,headRefOid,baseRefOid 2> /dev/null
  else
    gh pr view --json number,headRefOid,baseRefOid 2> /dev/null
  fi
}

# 引数: <キー>
pull_request_field() {
  printf '%s' "$PR_JSON" | jq -r --arg key "$1" '.[$key] // empty | tostring' 2> /dev/null
}

PR_JSON=$(view_pull_request "$TARGET") || PR_JSON=""
PR_NUMBER=$(pull_request_field number) || PR_NUMBER=""
HEAD_SHA=$(pull_request_field headRefOid) || HEAD_SHA=""
BASE_SHA=$(pull_request_field baseRefOid) || BASE_SHA=""

if ! printf '%s' "$PR_NUMBER" | grep -qE '^[0-9]+$' \
  || ! printf '%s' "$HEAD_SHA" | grep -qE '^[0-9a-f]{40}$'; then
  deny "マージをブロックしました。merge 対象 PR の番号と head SHA を gh から取得できませんでした (PR を解決できない、認証が切れている、ネットワークに接続できない等)。

\`gh pr view --json number,headRefOid,baseRefOid\` が成功する状態にしてから、もう一度 \`gh pr merge\` を実行してください。"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/markers.sh
if ! source "$SCRIPT_DIR/lib/markers.sh" 2> /dev/null; then
  deny "マージをブロックしました。plugin の \`hooks/scripts/lib/markers.sh\` を読み込めず、review の記録を検証できません。

plugin を再インストール (\`claude plugin install pre-merge-antigravity-review@natsuume-plugins\`) してから、もう一度 \`gh pr merge\` を実行してください。"
fi

# 文書だけの変更なら記録を求めない。wrapper と同じ関数を、PR の base commit と head の SHA で
# 呼ぶ。base commit は git の引数になるため、40 桁の 16 進数でなければ判定しない。lib を読めない
# 場合と、base commit がローカルに無い場合も、記録の照合へ進む。
if printf '%s' "$BASE_SHA" | grep -qE '^[0-9a-f]{40}$'; then
  # shellcheck source=lib/text-paths.sh
  if source "$SCRIPT_DIR/lib/text-paths.sh" 2> /dev/null \
    && is_text_only_range_in "$PAYLOAD_CWD" "$BASE_SHA" "$HEAD_SHA"; then
    exit 0
  fi
fi

LAUNCH_INSTRUCTION="Agent tool で subagent_type=\"${REVIEWER_AGENT_TYPE}\", model=\"sonnet\" を起動してください。起動 mode は指定しません。起動 prompt は次の定型文だけを使います:

current branch の PR の merge-base..head 差分に対して、agent body の契約に従い agy による review を 1 回実行し、parent-safe な markdown report を返してください。

report は completion notification (SubagentHandback / SubagentStop) で届きます。受け取るまで work tree を変更せず、受け取ってから \`gh pr merge\` を再実行してください。

- review の対象は current branch の PR です。別の PR を番号で指定した merge では、先にその PR のブランチへ \`git switch\` してから起動してください
- 起動が classifier に拒否された場合は、同じ起動を繰り返さず、AskUserQuestion でユーザーにレビュー実行の許可を求めてください。次からは \`gh pr merge\` を試す前に起動すると、拒否を避けられます"

# 引数: <理由>
deny_for_review() {
  deny "マージをブロックしました。$1

対象 PR: #${PR_NUMBER} (head SHA: ${HEAD_SHA})

${LAUNCH_INSTRUCTION}"
}

GIT_DIR_PATH=$(git -C "$PAYLOAD_CWD" rev-parse --absolute-git-dir 2> /dev/null) || GIT_DIR_PATH=""
if ! FINAL_RECORD=$(antigravity_final_record_path "$GIT_DIR_PATH"); then
  deny_for_review "merge を実行するディレクトリ (\`${PAYLOAD_CWD}\`) の git-dir を解決できず、Antigravity review の記録を参照できません。"
fi

if [ ! -e "$FINAL_RECORD" ] && [ ! -L "$FINAL_RECORD" ]; then
  deny_for_review "merge の前に Antigravity review を実行してください。ローカルの記録 (\`${FINAL_RECORD}\`) がありません。"
fi

if [ -L "$FINAL_RECORD" ] || [ ! -f "$FINAL_RECORD" ]; then
  deny_for_review "Antigravity review のローカルの記録 (\`${FINAL_RECORD}\`) が通常のファイルではありません。取り除いてから review をやり直してください。"
fi

RECORD_PR=$(sed -n '1p' "$FINAL_RECORD" 2> /dev/null)
RECORD_HEAD=$(sed -n '2p' "$FINAL_RECORD" 2> /dev/null)
if ! printf '%s' "$RECORD_PR" | grep -qE '^pr=[0-9]+$' \
  || ! printf '%s' "$RECORD_HEAD" | grep -qE '^head=[0-9a-f]{40}$' \
  || [ -n "$(sed -n '3,$p' "$FINAL_RECORD" 2> /dev/null)" ]; then
  deny_for_review "Antigravity review のローカルの記録 (\`${FINAL_RECORD}\`) の形式が不正です。取り除いてから review をやり直してください。"
fi
RECORD_PR="${RECORD_PR#pr=}"
RECORD_HEAD="${RECORD_HEAD#head=}"

if [ "$RECORD_PR" != "$PR_NUMBER" ]; then
  deny_for_review "Antigravity review のローカルの記録は、別の PR (#${RECORD_PR}) のものです。"
fi
if [ "$RECORD_HEAD" != "$HEAD_SHA" ]; then
  deny_for_review "Antigravity review のローカルの記録は、対象 PR の現在の head のものではありません (記録の head SHA: ${RECORD_HEAD})。commit の追加などで head が変わっているため、review をやり直してください。"
fi

exit 0
