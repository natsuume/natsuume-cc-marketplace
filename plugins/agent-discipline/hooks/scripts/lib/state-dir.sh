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
#   - 実行ユーザーが所有している (`[ -O ]`)
#   - グループとその他のユーザーが書き込めない
#
# 権限は `ls -ld` のモード文字列 (例: `drwx------`) の 6 文字目 (グループの書込) と 9 文字目
# (その他の書込) で見る。GNU / BSD で書式が異なる `stat` や `find -perm` は使わない
# (macOS の bash 3.2 と、外部コマンドを限った環境のテストでも動かすため)。

# agent_discipline_state_dir_trusted DIR
#   DIR が上記をすべて満たすときだけ 0 を返す。DIR が無いときは 1 を返す。
agent_discipline_state_dir_trusted() {
  local dir="$1" listing perms
  [ -d "$dir" ] && [ ! -L "$dir" ] && [ -O "$dir" ] || return 1
  listing=$(ls -ld "$dir" 2>/dev/null) || return 1
  perms=${listing%% *}
  [ "${perms:5:1}" != "w" ] && [ "${perms:8:1}" != "w" ]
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
