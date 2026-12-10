#!/bin/bash
# 配送済みマーカーを置く一時ディレクトリ (`${TMPDIR:-/tmp}/agent-discipline-state` /
# `${TMPDIR:-/tmp}/agent-discipline-markers`) が、実行ユーザーだけのものかを確かめる helper。
#
# /tmp を他のユーザーと共有するホストでは、他のユーザーが先に作ったディレクトリを使うと、
# マーカーを置かれて配送を止められたり、マーカーの一時ファイルの位置に置かれたリンクを辿って
# 実行ユーザーのファイルを書き換えられたりする (#574)。そのため、次をすべて満たすディレクトリ
# だけをマーカーに使う。満たさないときにどう振る舞うかは呼び出し側が決める。
#
#   - symlink ではないディレクトリである
#   - 実行ユーザーが所有している
#   - グループとその他のユーザーが書き込めない
#
# 3 つの条件は、`ls -ldn` の 1 回の出力 (symlink を辿らない) の種類・所有者の uid・モード文字列で
# まとめて判断する。名前を何度も引き直すと、他のユーザーが作った名前を確認の合間に symlink へ
# 差し替えられうるため。実行ユーザーのエントリと判断できれば、共有の /tmp は sticky bit を持つため、
# 他のユーザーはそれを差し替えられない。GNU / BSD で書式が異なる `stat` や `find -perm` は使わない
# (macOS の bash 3.2 と、外部コマンドを限った環境のテストでも動かすため)。
#
# 実行ユーザーが所有し、グループやその他のユーザーが書き込めるディレクトリは、旧版 (7.0.0) が
# umask のままの権限で作ったものでありうる。書き込めた間に他のユーザーが置いたかもしれない中身
# (symlink や、実行ユーザーのファイルへの hardlink など) は 1 つずつ見ても信頼できないため、
# ディレクトリごと退けて 700 で作り直す。中にあった自分のマーカーも失うが、多く配送される
# だけで済む。退けるのは移動 (rename) なので、途中で止まっても古い中身を信頼することはない。

# _agent_discipline_state_dir_status DIR
#   DIR のエントリを `ls -ldn` で 1 回だけ調べて、次を返す。
#     0: 実行ユーザーが所有し、グループとその他のユーザーが書き込めないディレクトリ
#     2: 実行ユーザーが所有し、グループかその他のユーザーが書き込めるディレクトリ
#     1: それ以外 (無い、symlink、ディレクトリでない、他のユーザーが所有している)
_agent_discipline_state_dir_status() {
  local listing perms uid
  listing=$(ls -ldn "$1" 2>/dev/null) || return 1
  read -r perms _ uid _ <<< "$listing"
  [ "${perms:0:1}" = "d" ] && [ "$uid" = "$EUID" ] || return 1
  if [ "${perms:5:1}" = "w" ] || [ "${perms:8:1}" = "w" ]; then
    return 2
  fi
  return 0
}

# _agent_discipline_state_dir_recreate DIR
#   DIR がまだ「実行ユーザーが所有する書込可能なディレクトリ」なら、mktemp -d で作った実行
#   ユーザー専用のディレクトリの中へ移して退け、DIR を 700 で作り直す。同じプロンプトで並行に
#   走る hook が先に作り直していれば何もしない (作り直したばかりのディレクトリとその中の
#   マーカーを退けないため)。退けたものは 700 にして他のユーザーが書き足せないようにしてから、
#   消せる範囲で消す。結果は呼び出し側が状態を確かめ直して判断する (mkdir が並行する hook
#   との競合で失敗しても、作り直されていれば使える)。退けられなければ 1 を返す。
_agent_discipline_state_dir_recreate() {
  local dir="$1" aside
  _agent_discipline_state_dir_status "$dir"
  [ "$?" -eq 2 ] || return 0
  aside=$(mktemp -d "$dir.discarded.XXXXXX" 2>/dev/null) || return 1
  if ! mv "$dir" "$aside/old" 2>/dev/null; then
    rmdir "$aside" 2>/dev/null
    return 1
  fi
  chmod 700 "$aside/old" 2>/dev/null
  rm -rf "$aside" 2>/dev/null
  mkdir -m 700 "$dir" 2>/dev/null
  return 0
}

# agent_discipline_state_dir_trusted DIR
#   DIR が上記をすべて満たすときだけ 0 を返す。DIR が無いときは 1 を返す。
#   実行ユーザーが所有するディレクトリが書込可能なら、退けて 700 で作り直してから確かめる。
agent_discipline_state_dir_trusted() {
  local dir="$1" status
  _agent_discipline_state_dir_status "$dir"
  status=$?
  if [ "$status" -eq 2 ]; then
    _agent_discipline_state_dir_recreate "$dir" || return 1
    _agent_discipline_state_dir_status "$dir"
    status=$?
  fi
  [ "$status" -eq 0 ]
}

# agent_discipline_prepare_state_dir DIR
#   DIR が無ければ実行ユーザーだけが読み書きできる権限 (700) で作り、
#   agent_discipline_state_dir_trusted の結果を返す。作るのに失敗したときも 1 を返す。
agent_discipline_prepare_state_dir() {
  local dir="$1"
  if [ ! -e "$dir" ] && [ ! -L "$dir" ]; then
    # 親は通常の権限で作り、DIR 自身だけを 700 で作る。
    mkdir -p "${dir%/*}" 2>/dev/null
    mkdir -m 700 "$dir" 2>/dev/null
  fi
  agent_discipline_state_dir_trusted "$dir"
}
