#!/bin/bash
# 配送済みマーカーを置く、ユーザーごとの場所を決めて作る helper (#574)。
#
# マーカーは `<base>/state/` (inject-auto.sh / inject-rules-part.sh / inject-temporary.sh の配送済み
# マーカー) と `<base>/markers/` (check-uncommitted-on-session-start.sh の session 初回のチェック済み
# マーカー) に置く。`<base>` は `${XDG_STATE_HOME}/agent-discipline`。`XDG_STATE_HOME` が空か相対
# パスなら (XDG Base Directory の規定どおり無視して) `$HOME/.local/state/agent-discipline` を使う。
#
# 以前は `${TMPDIR:-/tmp}` 配下の固定名のディレクトリに置いていたが、/tmp を他のユーザーと共有する
# ホストでは、他のユーザーが先に作ったディレクトリやファイルでマーカーの配送を止められたり、リンクを
# 辿ってファイルを書き換えられたりした。ホームは他のユーザーが書き込めない前提で、所有者や権限は
# 確かめない (`XDG_STATE_HOME` を共有の場所に向けた環境は対象外)。
#
# 置き場所は再起動で消えないため、inject-always.sh が SessionStart のたびに
# agent_discipline_prune_state_markers で古いマーカーを消す。

# agent_discipline_state_base
#   `<base>` を標準出力に書く。`XDG_STATE_HOME` と `HOME` のどちらも絶対パスでなければ 1 を返す。
agent_discipline_state_base() {
  local state_home="${XDG_STATE_HOME:-}"
  case "$state_home" in
    /*) ;;
    *)
      case "${HOME:-}" in
        /*) state_home="$HOME/.local/state" ;;
        *) return 1 ;;
      esac
      ;;
  esac
  printf '%s\n' "$state_home/agent-discipline"
}

# agent_discipline_prepare_state_dir NAME
#   `<base>/NAME` を、無ければ実行ユーザーだけが読み書きできる権限 (umask 077) で作り、そのパスを
#   標準出力に書く。置き場所を決められないとき、作れないとき、書き込めないときは 1 を返す。
agent_discipline_prepare_state_dir() {
  local base dir
  base=$(agent_discipline_state_base) || return 1
  dir="$base/$1"
  if [ ! -d "$dir" ]; then
    (umask 077 && mkdir -p "$dir") 2>/dev/null || return 1
  fi
  [ -d "$dir" ] && [ -w "$dir" ] || return 1
  printf '%s\n' "$dir"
}

# agent_discipline_existing_state_dir NAME
#   `<base>/NAME` が既にあり書き込めれば、そのパスを標準出力に書く。作らない。無ければ 1 を返す。
agent_discipline_existing_state_dir() {
  local base dir
  base=$(agent_discipline_state_base) || return 1
  dir="$base/$1"
  [ -d "$dir" ] && [ -w "$dir" ] || return 1
  printf '%s\n' "$dir"
}

# agent_discipline_prune_state_markers
#   `<base>/state/` と `<base>/markers/` の直下にある自分の名前のファイル (`delivered-*` と
#   `*.checked`) のうち、更新から 7 日より経ったもの (find の -mtime +7) を消す。それ以外の
#   ファイルとディレクトリには触れない。削除の失敗は無視する。
agent_discipline_prune_state_markers() {
  local name dir
  for name in state markers; do
    dir=$(agent_discipline_existing_state_dir "$name") || continue
    find "$dir" -mindepth 1 -maxdepth 1 -type f \
      \( -name 'delivered-*' -o -name '*.checked' \) -mtime +7 \
      -exec rm -f {} + 2>/dev/null
  done
  return 0
}
