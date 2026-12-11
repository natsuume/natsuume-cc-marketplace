#!/bin/bash
# check-uncommitted-on-session-start.sh
# Claude Code Auto セッションで、最初の UserPromptSubmit にだけ発火し、cwd に
# 未コミットの変更があれば「Claude が出所を分析し、推奨アクションを
# まとめてユーザに簡潔に確認する」よう指示する additionalContext を注入する。
#
# 同 session 内では 2 回目以降は何もしない (session_id ベースのマーカーで制御)。
# 対象外 permission mode、git リポジトリ外、jq 不在環境ではすべて無音終了する。

if ! command -v jq >/dev/null 2>&1; then
  exit 0
fi

INPUT=$(cat)

# cwd の改行を壊さないよう、Linux / macOS bash 3.2 で扱える NUL delimiter を使う。
# hook の stderr は利用者に見えるため、不正 JSON の解析エラーは表に出さず、
# 空値として後段の無音終了に委ねる。
{
  IFS= read -r -d '' HOOK_EVENT
  IFS= read -r -d '' RAW_SESSION_ID
  IFS= read -r -d '' PERMISSION_MODE
  IFS= read -r -d '' CWD
} < <(
  printf '%s' "$INPUT" | jq -j '
    (.hook_event_name // ""), "\u0000",
    (.session_id // ""), "\u0000",
    (.permission_mode // ""), "\u0000",
    (.cwd // ""), "\u0000"
  ' 2>/dev/null
)

# 出力の hookEventName は入力の hook_event_name をそのまま返す。誤った既定値で別 event の
# 文脈に誘導しないため、空なら発火マーカーを作る前に無音終了する。
if [ -z "$HOOK_EVENT" ]; then
  exit 0
fi

# permission_mode が literal auto のときだけ配送する。
SCRIPT_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
if [ -z "$SCRIPT_DIR" ] || [ ! -r "$SCRIPT_DIR/lib/permission-mode.sh" ] \
  || [ ! -r "$SCRIPT_DIR/lib/state-dir.sh" ]; then
  exit 0
fi
# shellcheck source=plugins/agent-discipline/hooks/scripts/lib/permission-mode.sh
source "$SCRIPT_DIR/lib/permission-mode.sh" || exit 0
# shellcheck source=plugins/agent-discipline/hooks/scripts/lib/state-dir.sh
source "$SCRIPT_DIR/lib/state-dir.sh" || exit 0
if [ -z "$RAW_SESSION_ID" ]; then
  exit 0
fi

# session_id をマーカーファイル名に使うため英数とハイフンのみに sanitize する。
# (path injection 防止と、ファイル名の素直さを両立)
SESSION_ID=$(printf '%s' "$RAW_SESSION_ID" | tr -dc 'a-zA-Z0-9-')
if [ -z "$SESSION_ID" ]; then
  exit 0
fi

# この session のチェック済みマーカーが既にあれば、permission_mode や作業ディレクトリに依らず
# 更新時刻を新しくして終える。使用中の session のマーカーを、SessionStart の古いマーカーの削除
# (lib/state-dir.sh、7 日) で消さないため。置き場所が無ければ作らない。失敗は無視する。
if EXISTING_MARKER_DIR=$(agent_discipline_existing_state_dir markers) \
  && [ -f "$EXISTING_MARKER_DIR/${SESSION_ID}.checked" ]; then
  touch "$EXISTING_MARKER_DIR/${SESSION_ID}.checked" 2>/dev/null
  exit 0
fi

if ! is_agent_discipline_autonomous_mode "$PERMISSION_MODE" || [ -z "$CWD" ]; then
  exit 0
fi

# git work-tree でなければ対象外 (bare リポジトリや worktree 不在は除外)
if ! git -C "$CWD" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  exit 0
fi

# session ごとに 1 回だけ発火させるためのマーカー
# (`${XDG_STATE_HOME:-$HOME/.local/state}/agent-discipline/markers/<session_id>.checked`)。
# 置き場所を決められないとき、または作れないとき (lib/state-dir.sh、#574) は警告しない
# (マーカー無しで警告すると毎プロンプトで再発火するため。下記の touch 失敗時と同じ扱い)。
MARKER_DIR=$(agent_discipline_prepare_state_dir markers) || exit 0
MARKER_FILE="$MARKER_DIR/${SESSION_ID}.checked"
if [ -f "$MARKER_FILE" ]; then
  exit 0
fi

# git status を走らせる前にマーカーを置く。失敗したら警告自体を出さない
# (マーカー無しで警告すると、毎プロンプトで再発火するループ事故になる)。
touch "$MARKER_FILE" 2>/dev/null || exit 0

# --untracked-files=normal を明示する。リポジトリ / ユーザ config の
# status.showUntrackedFiles=no で untracked が黙って落ちるのを防ぎつつ、
# =all の再帰列挙 (node_modules 等が gitignore されてない時に additionalContext を
# 吹き飛ばす) も避けるため。normal はディレクトリ単位 (例: `?? node_modules/`)
# で要約され、Claude が必要に応じて中身を別途調査できる。
DIRTY=$(git -C "$CWD" status --porcelain --untracked-files=normal 2>/dev/null)
if [ -z "$DIRTY" ]; then
  exit 0
fi

# markdown の inline code (`...`) / コードフェンス (```) 内に埋め込むため、 値に含まれる
# バックティックを single-quote に中立化してレンダリング崩れを防ぐ (injection は
# 起きない — bash のパラメータ展開置換は置換文字列内の $(...)/バックティックを再評価せず、
# 後段の jq が JSON エスケープする。 git porcelain の各行は status 2 文字 + space 始まりなので
# 閉じフェンス化は通常起きないが、 inline `$CWD` やレンダラ差異への defense-in-depth)。
DIRTY_SAFE=${DIRTY//\`/\'}
CWD_SAFE=${CWD//\`/\'}

# 注入本文のテンプレートは hooks/prompts/uncommitted-check.md に定義する (プロンプトを
# sh に直接埋め込むと視認性・メンテナンス性が下がるため分離)。先頭の保守者向け HTML
# コメントと直後の空行は除いて使う (lib/prompt-body.sh)。
# {{CWD}} / {{DIRTY}} の穴埋めは ${var//pat/repl} を使わず、 プレースホルダ位置で
# テンプレートを 3 分割してから連結する。 bash 5.2+ の patsub_replacement (既定 on) は
# 置換文字列中の unquoted & をマッチ文字列へ展開するため、 & を含む path / status 行が
# 「a&b」→「a{{CWD}}b」 のように壊れる (codex review P2)。 分割・連結は全 bash で完全に
# リテラル扱いで、 分割をすべて元テンプレートに対して行うため置換値が再走査されることも
# 無い (値に {{...}} が含まれても安全)。 bash 3.2 (macOS) 互換。
# テンプレートが読めない、 またはプレースホルダが「{{CWD}} → {{DIRTY}} の順に各 1 回」 の
# 形状でない場合は fail-open で無音終了する (マーカーは設置済みだが、 対象は静的ファイル
# なので同 session 内の再試行に意味は無い)。
PROMPTS_DIR=$(cd "$(dirname "$0")/../prompts" 2>/dev/null && pwd)
if [ ! -r "$SCRIPT_DIR/lib/prompt-body.sh" ]; then
  exit 0
fi
# shellcheck source=plugins/agent-discipline/hooks/scripts/lib/prompt-body.sh
source "$SCRIPT_DIR/lib/prompt-body.sh" || exit 0
TEMPLATE=$(read_agent_discipline_prompt "$PROMPTS_DIR/uncommitted-check.md")
case $TEMPLATE in
  *'{{CWD}}'*'{{DIRTY}}'*) ;;
  *) exit 0 ;;
esac

T1=${TEMPLATE%%'{{CWD}}'*}
REST=${TEMPLATE#*'{{CWD}}'}
T2=${REST%%'{{DIRTY}}'*}
T3=${REST#*'{{DIRTY}}'}
case "$T1$T2$T3" in
  *'{{CWD}}'* | *'{{DIRTY}}'*) exit 0 ;;
esac

CONTEXT="$T1$CWD_SAFE$T2$DIRTY_SAFE$T3"

jq -n --arg evt "$HOOK_EVENT" --arg ctx "$CONTEXT" '{
  hookSpecificOutput: {
    hookEventName: $evt,
    additionalContext: $ctx
  }
}'
