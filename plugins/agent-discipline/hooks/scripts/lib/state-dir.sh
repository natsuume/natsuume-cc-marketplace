#!/bin/bash
# 配送済みマーカーを置く一時ディレクトリ (`${TMPDIR:-/tmp}/agent-discipline-state` /
# `${TMPDIR:-/tmp}/agent-discipline-markers`) が、実行ユーザーだけのものかを確かめる helper。
#
# /tmp を他のユーザーと共有するホストでは、他のユーザーが先に作ったディレクトリを使うと、
# マーカーを置かれて配送を止められたり、マーカーの一時ファイルの位置に置かれたリンクを辿って
# 実行ユーザーのファイルを書き換えられたりする (#574)。そのため、次をすべて満たすディレクトリ
# だけをマーカーに使う。満たさないときにどう振る舞うかは呼び出し側が決める。
# 実行ユーザーが所有し、グループやその他のユーザーが書き込めるディレクトリは、旧版 (7.0.0) が
# umask のままの権限で作ったものでありうるため、700 に絞り直してから確かめる。絞り直したときは、
# 書き込めた間に他のユーザーが置いたかもしれない中身 (symlink と、実行ユーザーが所有していない
# エントリ) を消す。絞り直した後は他のユーザーが中に書き込めないため、それ以降は置かれない。
#
#   - symlink ではないディレクトリである
#   - 実行ユーザーが所有している (`[ -O ]`)
#   - グループとその他のユーザーが書き込めない
#
# 権限は `ls -ld` のモード文字列 (例: `drwx------`) の 6 文字目 (グループの書込) と 9 文字目
# (その他の書込) で見る。GNU / BSD で書式が異なる `stat` や `find -perm` は使わない
# (macOS の bash 3.2 と、外部コマンドを限った環境のテストでも動かすため)。

# _agent_discipline_state_dir_private DIR
#   DIR のグループとその他のユーザーが書き込めないときだけ 0 を返す。
_agent_discipline_state_dir_private() {
  local listing perms
  listing=$(ls -ld "$1" 2>/dev/null) || return 1
  perms=${listing%% *}
  [ "${perms:5:1}" != "w" ] && [ "${perms:8:1}" != "w" ]
}

# _agent_discipline_state_dir_scrub DIR
#   DIR 直下の symlink と、実行ユーザーが所有していないエントリを消す。実行ユーザーが所有する
#   ファイルは他のユーザーには作れないため残す。消せないもの (他のユーザーのディレクトリ等) は
#   そのままにする。
_agent_discipline_state_dir_scrub() {
  local entry
  for entry in "$1"/* "$1"/.[!.]* "$1"/..?*; do
    if [ -L "$entry" ] || { [ -e "$entry" ] && [ ! -O "$entry" ]; }; then
      rm -f "$entry" 2>/dev/null
    fi
  done
}

# agent_discipline_state_dir_trusted DIR
#   DIR が上記をすべて満たすときだけ 0 を返す。DIR が無いときは 1 を返す。
#   実行ユーザーが所有するディレクトリが書込可能なら、700 に絞り直して中身を片付けてから確かめる。
agent_discipline_state_dir_trusted() {
  local dir="$1"
  [ -d "$dir" ] && [ ! -L "$dir" ] && [ -O "$dir" ] || return 1
  if ! _agent_discipline_state_dir_private "$dir"; then
    chmod 700 "$dir" 2>/dev/null || return 1
    _agent_discipline_state_dir_scrub "$dir"
  fi
  _agent_discipline_state_dir_private "$dir"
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
