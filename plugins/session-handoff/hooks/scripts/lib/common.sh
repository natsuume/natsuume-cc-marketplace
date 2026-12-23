#!/bin/bash
# common.sh
# session-handoff の hook が共有する関数 (設定の読み取り・パスの解決・ディレクトリの検証)。
# source して使う。どの関数も失敗時は非 0 を返すだけで、stderr には何も出さない。

# userConfig `handoff_timing` の値を返す。`threshold` 以外 (未設定・不正値を含む) は
# 既定の `pre-compact` として扱う。
handoff_timing() {
  if [ "${CLAUDE_PLUGIN_OPTION_HANDOFF_TIMING:-}" = "threshold" ]; then
    printf 'threshold\n'
  else
    printf 'pre-compact\n'
  fi
}

# session_id をファイル名に使える文字だけにする。
sanitize_session_id() {
  printf '%s' "$1" | tr -cd 'A-Za-z0-9._-'
}

# cwd が属するリポジトリの handoff ディレクトリの絶対パスを返す。git 管理外なら失敗する。
resolve_handoff_dir() {
  local git_dir
  git_dir=$(git -C "$1" rev-parse --absolute-git-dir 2>/dev/null) || return 1
  [ -n "$git_dir" ] || return 1
  printf '%s/session-handoff\n' "$git_dir"
}

# symlink でなく、実行ユーザーが所有するディレクトリか。
is_owned_directory() {
  [ ! -L "$1" ] && [ -d "$1" ] && [ -O "$1" ]
}

# 実行ユーザーだけが読み書きできるディレクトリを用意する。
prepare_private_directory() {
  (
    umask 077
    mkdir -p "$1" && is_owned_directory "$1" && chmod 700 "$1"
  ) 2>/dev/null
}

# ファイルの mtime を epoch 秒で返す (GNU stat / BSD・macOS stat)。
file_mtime() {
  local mtime
  mtime=$(stat -c %Y "$1" 2>/dev/null || stat -f %m "$1" 2>/dev/null)
  [[ "$mtime" =~ ^[0-9]+$ ]] || return 1
  printf '%s\n' "$mtime"
}

# epoch 秒を「YYYY-MM-DD HH:MM」(ローカル時刻) にする (GNU date / BSD・macOS date)。
format_epoch() {
  date -d "@$1" '+%Y-%m-%d %H:%M' 2>/dev/null || date -r "$1" '+%Y-%m-%d %H:%M' 2>/dev/null
}
