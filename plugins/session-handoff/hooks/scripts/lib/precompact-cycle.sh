#!/bin/bash
# precompact-cycle.sh
# pre-compact 方式の「1 周期」の状態を読み書きする関数。common.sh の後に source して使う。
#
# 1 周期は、最初に自動圧縮を止めた時点から、圧縮後に handoff を注入する時点までを指す。
# 状態は session ごとのディレクトリ ${TMPDIR:-/tmp}/session-handoff-<uid>/precompact/<session_id>/
# に置く:
#   window   : model の context window の大きさ (トークン)。PostToolUse の入力から記録する
#   cycle    : 1 行目=周期の開始時刻 (epoch 秒) 2 行目=圧縮を止めた回数 3 行目=handoff のファイル名
#              (リポジトリの絶対パスは改行を含みうるため、行単位の状態ファイルには書かない)
#   request/ : 「handoff の作成をまだ指示していない」ことを表すディレクトリ。rmdir に成功した
#              1 プロセスだけが指示を出す

# 周期の有効期間 (秒)。handoff が書かれた後に圧縮されないまま作業が続いた場合、古い handoff で
# 圧縮を通さないよう、この時間を過ぎたら新しい周期として書き直させる。
CYCLE_MAX_AGE_SECONDS=1800

# handoff が書かれてから、圧縮後に注入されるまで、他の session に渡さない時間 (秒)。この時間を過ぎた
# handoff は、圧縮されないまま session が終わったものとみなし、`clear` / `startup` の注入対象に戻す。
HANDOFF_RESERVATION_SECONDS=300

# session の状態ディレクトリのパスを CYCLE_DIR に設定する。
set_cycle_dir() {
  local uid
  uid=$(id -u 2>/dev/null)
  [[ "$uid" =~ ^[0-9]+$ ]] && [ -n "$1" ] || return 1
  CYCLE_STATE_ROOT="${TMPDIR:-/tmp}/session-handoff-$uid"
  CYCLE_DIR="$CYCLE_STATE_ROOT/precompact/$1"
}

# 状態ディレクトリを親から順に用意する。
prepare_cycle_dir() {
  prepare_private_directory "$CYCLE_STATE_ROOT" &&
    prepare_private_directory "$CYCLE_STATE_ROOT/precompact" &&
    prepare_private_directory "$CYCLE_DIR"
}

# 状態ディレクトリが既にあり、安全に読めるか。
cycle_dir_is_usable() {
  is_owned_directory "$CYCLE_STATE_ROOT" &&
    is_owned_directory "$CYCLE_STATE_ROOT/precompact" &&
    is_owned_directory "$CYCLE_DIR"
}

# 状態ファイルを、書きかけを読まれないよう rename で置き換える。
write_state_file() {
  local temporary
  temporary=$(mktemp "$CYCLE_DIR/.write.XXXXXX" 2>/dev/null) || return 1
  if ! { printf '%s\n' "$2" >"$temporary" && mv -f "$temporary" "$CYCLE_DIR/$1"; } 2>/dev/null; then
    rm -f "$temporary" 2>/dev/null
    return 1
  fi
}

# window の大きさを、記録済みの値と異なる場合だけ書き込む。
record_window_size() {
  [ "$(read_window_size)" = "$1" ] || write_state_file window "$1"
}

read_window_size() {
  cat "$CYCLE_DIR/window" 2>/dev/null
}

# cycle を CYCLE_STARTED_AT / CYCLE_BLOCK_COUNT / CYCLE_HANDOFF_PATH に読み込む。
# ファイル名がこの session の pending でない場合は壊れた状態とみなして失敗する。
# 引数: $1=handoff ディレクトリ $2=サニタイズ済み session_id
load_cycle() {
  local handoff_name
  { read -r CYCLE_STARTED_AT && read -r CYCLE_BLOCK_COUNT && IFS= read -r handoff_name; } \
    2>/dev/null <"$CYCLE_DIR/cycle" || return 1
  [[ "$CYCLE_STARTED_AT" =~ ^[0-9]+$ && "$CYCLE_BLOCK_COUNT" =~ ^[0-9]+$ ]] || return 1
  case "$handoff_name" in
    */*) return 1 ;;
    "pending-$2-"*.md) CYCLE_HANDOFF_PATH="$1/$handoff_name" ;;
    *) return 1 ;;
  esac
}

save_cycle() {
  write_state_file cycle "$CYCLE_STARTED_AT
$CYCLE_BLOCK_COUNT
${CYCLE_HANDOFF_PATH##*/}"
}

# 新しい周期を始める。引数は load_cycle と同じで、$3=現在時刻 (epoch 秒)。
start_cycle() {
  CYCLE_STARTED_AT="$3"
  CYCLE_BLOCK_COUNT=0
  CYCLE_HANDOFF_PATH="$1/pending-$2-$3.md"
  save_cycle && mkdir -p "$CYCLE_DIR/request" 2>/dev/null
}

end_cycle() {
  rm -f "$CYCLE_DIR/cycle" 2>/dev/null
  rmdir "$CYCLE_DIR/request" 2>/dev/null
}

# この周期の handoff が書かれているか (空でない通常ファイルで、周期の開始以降に更新されたもの)。
cycle_handoff_is_written() {
  local mtime
  [ ! -L "$CYCLE_HANDOFF_PATH" ] && [ -f "$CYCLE_HANDOFF_PATH" ] &&
    [ -O "$CYCLE_HANDOFF_PATH" ] && [ -s "$CYCLE_HANDOFF_PATH" ] || return 1
  mtime=$(file_mtime "$CYCLE_HANDOFF_PATH") && [ "$mtime" -ge "$CYCLE_STARTED_AT" ]
}

# pending の handoff が、圧縮を待っている session のものか。
# 引数: $1=pending のパス $2=現在時刻 (epoch 秒)
handoff_is_reserved() {
  local name session_id mtime
  name=${1##*/pending-}
  session_id=${name%-*.md}
  set_cycle_dir "$session_id" && cycle_dir_is_usable &&
    load_cycle "${1%/*}" "$session_id" && [ "$CYCLE_HANDOFF_PATH" = "$1" ] || return 1
  mtime=$(file_mtime "$1") && [ $(($2 - mtime)) -le "$HANDOFF_RESERVATION_SECONDS" ]
}
