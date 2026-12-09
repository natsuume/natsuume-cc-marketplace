#!/bin/bash
# enforce-draft-pr.sh
# `gh pr create` に `--draft` を自動付与する PreToolUse フック。
#
# ## 設計
#
# 旧実装は生コマンド文字列への素朴な grep/sed で、draft 強制 (本プラグインの唯一の目的)
# が複数経路で静かに無効化されていた:
#   - `--title "my --draft feature"` のように引数値内の `--draft` を既存フラグと誤検知して
#     draft 付与を skip する (false negative)
#   - 検出 (`\s+`) と書き換え (固定スペース) の不整合で連続空白 / タブ区切りだと `--draft`
#     が付かない
#   - `gh -R owner/repo pr create` (global option) / `cd repo && gh pr create` /
#     `GH_TOKEN=x gh pr create` (env prefix) / 行継続・チェーンを検出できない
#
# 本実装はコマンド全体を **1 回のクォート対応スキャン** でトークン化し、 各 top-level
# コマンドの先頭が `[env]* gh [global-flags]* pr create` のときだけ、 `create` トークンの
# 末尾オフセット直後に ` --draft` を挿入する。 挿入以外の文字 (引数 / body / 空白 / タブ /
# 改行 / 区切り / コメント / heredoc 本文) は **1 バイトも変更しない** (offset insert)。
#
# ## トークン構築 (index ベース、O(n) 保証)
#
# トークン値は `cur+="$c"` の 1 文字連結ではなく、 トークン開始オフセット (`tbeg`) から
# flush 時点の `i` までを `${cmd:$tbeg:$((i-tbeg))}` で 1 回だけ substring 化して得る。
# quote 内は次の quote / escape 文字までの距離を bounded window 内の pattern 除去で測って
# 一括ジャンプする (single quote / コメント / heredoc 本文の改行探索は共通 helper、double
# quote は `"` と `\` の近い方まで)。探索対象を `CHUNK` 単位に区切ることで、短い行や quote
# が密集する入力でも tail 全体の再切り出しを繰り返さず、コピー量を CHUNK 定数に抑える。
# quote 外の行継続 (`\<LF>`) で
# トークンが分断された場合のみ、 それまでの区間を `FRAG` 配列へ退避し、flush 時に
# `printf -v` で 1 回だけ連結する (=「行継続を含むトークンだけ」 O(区間数) の追加コストを
# 払い、増加中の文字列への反復 append は行わない設計)。
#
# ## なぜ 1 回スキャンか (コマンド / PR body を壊さないため)
#
# `--draft` 挿入のためコマンドを書き換える hook なので、 検出が **クォート非対応** だと
# `--body "...gh pr create..."` のように本文内に "gh pr create" を含むケースで本文側に
# 誤挿入し PR 本文を破壊する。 クォート対応スキャンでは quoted な `--body "..."` は
# **不透明な単一トークン** になるため、 本文内の "pr create" / 改行 / 区切り文字 / `#` は
# invocation 検出に一切影響しない。 heredoc 本文も同様に不透明データとして扱う (後述)。
# また segment 分割を中間文字列プロトコルに頼らず offset で直接扱うため、 本文行が偶然
# 区切り文字列に一致しても誤読しない。
#
# ## top-level コメント
#
# `#` が語頭 (= command-start / 空白直後) に現れたら行末までをコメントとして読み飛ばす
# (bash 準拠)。 これによりコメントは保持しつつ、 同一コマンド内の本物の `gh pr create`
# には正しく `--draft` を付与できる。 引用符内の `#` (`--body "fix #1"`) はコメント扱い
# しない。 コメント内の `<<` も heredoc として登録しない (行末までスキップするため
# `<` ハンドラに到達しない)。
#
# ## heredoc 認識 (#144)
#
# quote 外で `<<` (herestring `<<<` は除外) を検出したら、 `-` (strip フラグ) → 空白 →
# delimiter word (`WORD` / `'WORD'` / `"WORD"` / `\WORD`、 WORD = `[A-Za-z0-9_-]+`) の順に
# 読み取り、 pending キュー (`HD_DELIMS`/`HD_STRIPS`/`HD_QUOTED`) へ積む。 delimiter word
# 自体はトークンに含めない。 宣言行の残りは通常どおり引数として走査を続け、 quote 外の
# 生改行に到達した時点でキューが非空なら本文モードへ入る。 本文モードはキューの出現順
# (FIFO) に 1 entry ずつ、 行単位で delimiter 単独行 (`<<-` は行頭タブ除去後に完全一致)
# を探して消費する。 unquoted delimiter の本文では、 行末の連続 backslash が奇数個の行の
# 直後行は terminator 判定をしない (bash の行継続結合が terminator 判定に先行するため)。
# quoted delimiter (`'W'`/`"W"`/`\W` の 3 形式とも) はこの行継続処理をしない。 本文全体は
# トークン化・command-start 設定・引数スキャンの対象にしない不透明データであり、 未終端
# (入力末尾まで delimiter が見つからない) の場合はそのまま走査を終了する (opaque
# fallback ではない — README にも明記)。
#
# ## 算術式スキップ (regression 回避)
#
# heredoc の `<<` 検出はビットシフト演算子 `<<` を誤認しうるため、 `$((...))` / コマンド
# 位置の `((...))` を対応する `))` まで (内部括弧の深度追跡込み、 quote は無視) 丸ごと
# 1 トークンとして取り込み、 内部の `<<` を heredoc 宣言として扱わないようにする。
#
# ## opaque shell scope (#145)
#
# `$(...)` command substitution / legacy backtick / subshell `(...)` 内部は不介入と
# する。paren depth を追跡し、scope 内の空白 / separator で token や command-start
# を分割しない。これは内部 invocation への誤挿入を防ぐだけでなく、
# parameter expansion / 算術展開 / process substitution も独立した quote・comment・
# heredoc 境界で消費する。`TOKEN=$(...) gh pr create ...` の assignment を
# 1 token のまま保ち、後続の
# top-level invocation を env-prefix skip 後に検出するためにも必要である。legacy
# backtick は escaped delimiter を考慮して閉じ backtick まで不透明に消費する。
# 対応済み heredoc が scope 内にある場合も、本文中の `)` を scope の閉じと
# 誤認しないよ delimiter まで丸ごと消費する。
#
# ## opaque fallback (#144)
#
# heredoc 宣言が対応構文 (上記 5 形式) に一致しない場合 (部分 quote 連結 `E"OF"` 等、
# 英数字・アンダースコア・ハイフン以外を含む unquoted word、 word 直後が区切り文字以外など) は
# **それ以降のコマンド文字列を一切解析しない** (opaque fallback、 スキャンループを break)。
# fallback 発動後は、 発動位置 (対象 invocation (`gh ... pr create`) の引数領域内か、
# 別コマンドの領域か) に **依らず常に deny** する (契約 1 本化。 security レビューで
# 「別コマンドの領域で発動 → 不介入」 という旧 2 分岐の一方が bypass と指摘されたため)。
# fallback 以降は解析不能 (opaque) であり、 残余文字列への部分文字列判定による救済は、
# 行継続 (`cre\<改行>ate`) や quote 分断 (`cre""ate`) といった bash の語結合を使う難読化
# で bypass できるため、 解析できない領域が生じた時点で fail-closed に倒す。 冒頭の粗
# フィルタ (`*gh*pr*create*`) を通過した入力のみがこのスキャナに到達するため、
# `gh pr create` 風の文字列を全く含まない無関係コマンドがこの deny に到達することはない。
# fallback より前に separator (`;`/`&&`/`||`/`|`/`&`) で完結した invocation があっても、
# deny が全体に優先するため ` --draft` 挿入は行わない (旧契約の 「完結済み invocation
# への挿入は有効」 は廃止)。
#
# ## 行継続のスキャナ内処理
#
# 解析前の一括 `normalize_line_continuations` 呼び出しは行わない (原文保持を offset
# insert のみで保証するため)。 quote 外 および double quote 内の `\<LF>` は行継続として
# 扱う (トークンを連結し、 行境界にしない = command-start / 物理行フラグを立てない)。
# single quote 内 および quoted heredoc 本文内の `\<LF>` は literal データとして扱う
# (delimiter 行継続判定を除く)。 出力コマンド文字列は原文保持 (挿入のみ) であり、
# 行継続の除去は **トークンの論理値** (フラグ名・`--draft=` 値の判定に使う) にのみ適用
# される。
#
# ## --draft=false (明示的 非 draft) の扱い
#
# `--draft` / `--draft=true` / `-d` は「既に draft 指定あり」として素通しする。 一方
# `--draft=false` (cobra falsy: false/False/FALSE/0/f/F) のように **明示的に非 draft** を
# 指定した PR 作成は、 本プラグインの enforce 方針 (README:「PR は必ず draft で起こす」) に
# 反するため **deny (ブロック)** する。 non-draft を作りたい場合はプラグインを無効化する運用。
#
# ## 単独形式 (#567)
#
# 書き換えには `permissionDecision: "allow"` を返す。allow は permission prompt を飛ばし、
# `updatedInput` はコマンド全体を置き換えるため、allow を返すコマンドに他の処理が含まれると、
# その処理も許可の確認なしに実行される。そこで ` --draft` の挿入が要る invocation (対象
# invocation) を含むコマンドは、次をすべて満たす「単独形式」のときだけ allow を返し、1 つでも
# 満たさなければ deny する (理由文 NOT_STANDALONE_REASON で単独での実行を案内する)。
#
# - top-level のコマンドは対象 invocation の 1 つだけ。先頭に `cd <dir> &&` を 1 つ置いてよい
#   (`cd` はリテラル、`<dir>` は 1 語でコマンド置換を含まない)。改行で始まる行は、先頭が
#   redirect でもコマンドとして数える。コメントは数えない
# - コマンド語はリテラルの `gh`。env prefix は gh 関連の変数 (`GH_TOKEN` / `GITHUB_TOKEN` /
#   `GH_HOST` / `GH_REPO` / `GH_ENTERPRISE_TOKEN` / `GITHUB_ENTERPRISE_TOKEN`) だけで、値は
#   展開を含まない
# - コマンド置換 (`$(...)` / バッククォート) を含まない。例外は、double quote 内の引数値に
#   現れ、中身が quote 付き delimiter の heredoc を `cat` に渡すだけの置換
#   (`"$(cat <<'EOF' ... EOF)"`)
# - 展開は `$NAME` と `${NAME}` だけ。演算子・変換付きのパラメータ展開、算術展開
#   (`$((...))` / `$[...]`)、算術コマンド、ANSI-C quoting (`$'...'`) を含まない (値の
#   再評価や、scanner が bash と同じに解釈できない quote でコマンドを実行しうるため)
# - プロセス置換 (`<(...)` / `>(...)`) とサブシェル (`( ... )`) を含まない
# - リダイレクトは fd の複製 (`N>&M` / `>&M` / `N<&M`、M は数字)、`/dev/null` への出力
#   (`>` / `>>` / `&>` / `&>>` / `>&`)、対象 invocation に付けた quote 付き delimiter の
#   heredoc だけ。quote の無い delimiter の heredoc・here-string・ファイルへの入出力は含めない
#
# 挿入が不要なコマンド (draft 指定済み) は allow を返さないので、連結形式でも従来どおり
# 不介入にする。明示的な非 draft (`--draft=false` 等) と opaque fallback の deny は、単独形式の
# 判定より優先する。
#
# 走査中の記録: 置換・サブシェル・リダイレクト・heredoc・区切り演算子を走査の途中で
# 記録し (どれも上記の判定に必要な情報)、走査の後に単独形式かを判定して RW_STANDALONE に
# 書く (1 = 単独形式、0 = それ以外)。
#
# ## limitations (cooperative 利用前提・README にも明記)
#
# - シェルラッパー (`bash -c "..."`) / `$(...)` 置換 / バッククォート / subshell `(...)` /
#   process substitution `<(...)`・`>(...)` の **内部** の `gh pr create` には介入しない。
# - `gh api` で直接 PR を作成するケースには介入しない。
# - 粗フィルタ (冒頭 case) は生コマンド文字列の `gh` / `pr` / `create` 部分文字列で早期判定する
#   ため、 **キーワードの途中** に行継続を挟む難読化 (`cre\<改行>ate` 等) は検出しない。
#   トークン **間** の行継続 (`gh pr \<改行>create`) は正しく処理する。 これは sibling の
#   block-default-branch-pr.sh も用いる同一の coarse-filter 方針で、 substring フィルタである
#   以上 cooperative 利用前提の制約 (意図的難読化による bypass は対象外)。
# - 未対応の heredoc delimiter 構文 (部分 quote 連結 `E"OF"` 等、 英数字・アンダースコア・
#   ハイフン以外を含む unquoted word 等) を検出したら、 それ以降は一切解析しない (opaque
#   fallback)。 fallback 発動時は発動位置 (対象 invocation の引数領域内か、 別コマンドの
#   領域か) に依らず deny する (draft 付与漏れ方向の fail-safe)。

INPUT=$(cat)

# 大半の Bash 呼び出しは `gh pr create` と無関係。粗フィルタで早期離脱。
case "$INPUT" in
  *"gh"*"pr"*"create"*) ;;
  *) exit 0 ;;
esac

if ! command -v jq >/dev/null 2>&1; then
  exit 0
fi

# bash の `$(...)` は trailing newline を全部 trim するため、 単純に
# `jq -r '.tool_input.command'` で取得すると末尾 LF (複数可) が失われる。 jq 側で
# sentinel (SOH = `\x01`。 shell コマンドに現れない制御文字) を値の末尾に付加してから
# 取得し、 `$(...)` の trim を通過させたあと bash 側でパターン置換により sentinel だけを
# 剥がすことで、 元の末尾 LF をそのままバイト保持する。 sentinel は `--arg` 経由で渡す
# ため、 jq プログラム文字列中に制御文字のエスケープ表記を書く必要がない。
SENTINEL=$'\x01'
COMMAND=$(printf '%s' "$INPUT" | jq -r --arg sentinel "$SENTINEL" '(.tool_input.command // empty) + $sentinel')
COMMAND="${COMMAND%$'\x01'}"
[ -n "$COMMAND" ] || exit 0

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/cmd-parser.sh
source "$SCRIPT_DIR/lib/cmd-parser.sh"

# コマンド全体を quote 対応で 1 回スキャンし、 本物の `gh ... pr create` の create 直後に
# ` --draft` を挿入する。 結果は RW_OUT に、 変更があれば RW_CHANGED=1 を設定する。
# 単独形式 (冒頭コメント「単独形式 (#567)」) なら RW_STANDALONE=1 を設定する。
RW_OUT="$COMMAND"
RW_CHANGED=0
RW_DENY=0
RW_STANDALONE=0

# 挿入が要るコマンドが単独形式でないときの deny の理由文。
NOT_STANDALONE_REASON="enforce-draft-pr: このコマンドは、--draft を付けて自動で許可できる単独の gh pr create ではないため、許可していません (書き換えたコマンドを自動で許可すると、連結したコマンドやコマンド置換も確認なしに実行されるため)。gh pr create を他のコマンドと連結せず、単独で実行してください (先頭の \`cd <dir> &&\` は使えます)。本文は \`--body \"\$(cat <<'EOF' ... EOF)\"\` (quote 付き delimiter の heredoc)、\`--body-file <パス>\`、\`--body-file - <<'EOF'\` のいずれかで渡せます。リダイレクトは \`2>&1\` のような fd の複製と \`/dev/null\` への出力だけ使えます。draft の強制が不要ならこのプラグインを無効化してください。"

# _flush_token: analyze_and_rewrite のトークン走査ループから呼ばれる内部ヘルパー。
# bash の関数呼び出しは動的スコープなので、 呼び出し元 (analyze_and_rewrite) が
# local 宣言した cmd/i/tbeg/FRAG/started/tcs/tnl/trd/trt/trop/TVAL/TEND/TSTART/TNL/
# TREDIR/TRTGT/TROP を、 本関数が
# 同名の local を宣言せずに直接読み書きする。 進行中のトークンが無ければ何もしない。
_flush_token() {
  [ "$started" -eq 1 ] || return 0
  local val
  if [ "${#FRAG[@]}" -gt 0 ]; then
    FRAG+=("${cmd:$tbeg:$((i-tbeg))}")
    printf -v val '%s' "${FRAG[@]}"
  else
    val="${cmd:$tbeg:$((i-tbeg))}"
  fi
  TVAL+=("$val")
  TEND+=("$i")
  TSTART+=("$tcs")
  TNL+=("$tnl")
  TREDIR+=("$trd")
  TRTGT+=("$trt")
  TROP+=("$trop")
  started=0
  FRAG=()
}

# _begin_token: token metadata を初期化する。redirect target は argv から除かれるため
# TREDIR=1 とし、先頭 redirect の target では command-start の pend を後続 word へ残す。
# redirect target には TRTGT=1 と演算子 (TROP) を記録する (単独形式の判定に使う。IO number
# は _mark_io_number が TREDIR=1 にするが、target ではないので TRTGT=0 のまま)。
_begin_token() {
  tbeg=$i
  tnl=$nl
  nl=0
  trd=$redir_next
  trt=$redir_next
  if [ "$trt" -eq 1 ]; then trop=$redir_op; else trop=""; fi
  redir_next=0
  if [ "$trd" -eq 1 ]; then
    tcs=0
  else
    tcs=$pend
    pend=0
  fi
  started=1
}

# legacy backtick command substitution を閉じ backtick まで 1 token 内へ不透明に
# 取り込む。backtick 内で backslash が特別扱いする `$` / `` ` `` / `\` /
# newline だけを escape pair として消費し、escaped backtick を閉じと誤認しない。
_consume_backtick_substitution() {
  local bt_c bt_nc
  # バッククォートのコマンド置換は単独形式に含めない (どの文脈に現れても)。
  UNSAFE=1
  i=$((i+1))
  while [ "$i" -lt "$n" ]; do
    bt_c="${cmd:$i:1}"
    if [ "$bt_c" = "\\" ]; then
      bt_nc="${cmd:$((i+1)):1}"
      case "$bt_nc" in
        '$'|'`'|'\'|"$NL") i=$((i+2)); continue ;;
      esac
    elif [ "$bt_c" = '`' ]; then
      i=$((i+1))
      return
    fi
    i=$((i+1))
  done
}

# `${...}` 内の literal `(` / `)` は外側 command substitution / subshell の
# paren depth と無関係。nested parameter expansion、quote、escape、backtick を
# 尊重しつつ対応する `}` まで 1 token 内で消費する。
_consume_parameter_expansion() {
  local pe_depth=1 pe_sq=0 pe_dq=0 pe_c pe_nc
  # 単独形式に含めるのは演算子も変換も持たない `${NAME}` だけ (`${x@P}` は値をプロンプト
  # 文字列として評価し、`${x:=...}` は代入した値を後の算術展開に評価させうるため)。
  local pe_start=$i
  i=$((i+2))
  while [ "$i" -lt "$n" ] && [ "$pe_depth" -gt 0 ]; do
    pe_c="${cmd:$i:1}"
    if [ "$pe_sq" -eq 1 ]; then
      # 外側が double quote のとき bash は内側の single quote を quote として扱わず、
      # 中の置換を実行する。quote 区間の `$` と backtick は単独形式に含めない。
      case "$pe_c" in '$'|'`') UNSAFE=1 ;; esac
      [ "$pe_c" = "'" ] && pe_sq=0
      i=$((i+1))
      continue
    fi
    if [ "$pe_dq" -eq 1 ]; then
      case "$pe_c" in '$'|'`') UNSAFE=1 ;; esac
      if [ "$pe_c" = "\\" ]; then
        pe_nc="${cmd:$((i+1)):1}"
        case "$pe_nc" in
          '$'|'`'|'"'|'\'|"$NL") i=$((i+2)); continue ;;
        esac
      elif [ "$pe_c" = '"' ]; then
        pe_dq=0
      fi
      i=$((i+1))
      continue
    fi
    case "$pe_c" in
      "'") pe_sq=1; i=$((i+1)) ;;
      '"') pe_dq=1; i=$((i+1)) ;;
      '\')
        if [ -n "${cmd:$((i+1)):1}" ]; then i=$((i+2)); else i=$((i+1)); fi
        ;;
      '`') _consume_backtick_substitution ;;
      '$')
        if [ "${cmd:$((i+1)):1}" = "{" ]; then
          pe_depth=$((pe_depth+1))
          i=$((i+2))
        elif [ "${cmd:$((i+1)):1}" = "(" ]; then
          if [ "${cmd:$i:3}" = '$((' ]; then
            _consume_arithmetic_scope 3
          else
            _consume_process_substitution
          fi
        else
          if [ "${cmd:$((i+1)):1}" = "'" ]; then UNSAFE=1; fi
          i=$((i+1))
        fi
        ;;
      '}') pe_depth=$((pe_depth-1)); i=$((i+1)) ;;
      *) i=$((i+1)) ;;
    esac
  done
  if ! [[ "${cmd:$pe_start:$((i - pe_start))}" =~ ^\$\{[A-Za-z_][A-Za-z0-9_]*\}$ ]]; then
    UNSAFE=1
  fi
}

# `$((...))` / `((...))` を対応する `))` まで消費する。呼び出し元は
# 先頭の消費文字数 (3 / 2) を渡す。内部の `<<` は bit shift であり
# heredoc として解釈しない。
_consume_arithmetic_scope() {
  local ar_prefix=$1 ar_depth=2 ar_sq=0 ar_dq=0 ar_c ar_nc
  # 算術式は変数の値を式として再帰的に評価し、中身が算術式として閉じなければ bash は
  # `$((` をコマンド置換として解釈し直す。どちらもコマンドを実行しうるため、算術展開と
  # 算術コマンドは単独形式に含めない。
  UNSAFE=1
  i=$((i+ar_prefix))
  while [ "$i" -lt "$n" ] && [ "$ar_depth" -gt 0 ]; do
    ar_c="${cmd:$i:1}"
    if [ "$ar_sq" -eq 1 ]; then
      case "$ar_c" in '$'|'`') UNSAFE=1 ;; esac
      [ "$ar_c" = "'" ] && ar_sq=0
      i=$((i+1))
      continue
    fi
    if [ "$ar_dq" -eq 1 ]; then
      case "$ar_c" in '$'|'`') UNSAFE=1 ;; esac
      if [ "$ar_c" = "\\" ]; then
        ar_nc="${cmd:$((i+1)):1}"
        case "$ar_nc" in
          '$'|'`'|'"'|'\'|"$NL") i=$((i+2)); continue ;;
        esac
      elif [ "$ar_c" = '"' ]; then
        ar_dq=0
      fi
      i=$((i+1))
      continue
    fi
    case "$ar_c" in
      "'") ar_sq=1; i=$((i+1)) ;;
      '"') ar_dq=1; i=$((i+1)) ;;
      '\')
        if [ -n "${cmd:$((i+1)):1}" ]; then i=$((i+2)); else i=$((i+1)); fi
        ;;
      '`') _consume_backtick_substitution ;;
      '$')
        if [ "${cmd:$((i+1)):1}" = "{" ]; then
          _consume_parameter_expansion
        elif [ "${cmd:$((i+1)):1}" = "(" ]; then
          if [ "${cmd:$i:3}" = '$((' ]; then
            _consume_arithmetic_scope 3
          else
            _consume_process_substitution
          fi
        else
          if [ "${cmd:$((i+1)):1}" = "'" ]; then UNSAFE=1; fi
          i=$((i+1))
        fi
        ;;
      '(') ar_depth=$((ar_depth+1)); i=$((i+1)) ;;
      ')') ar_depth=$((ar_depth-1)); i=$((i+1)) ;;
      *) i=$((i+1)) ;;
    esac
  done
}

# redirection operator に空白なしで隣接する数字 token は IO number であり argv ではない。
_mark_io_number() {
  [ "$started" -eq 1 ] || return 0
  [ "${#FRAG[@]}" -eq 0 ] || return 0
  local io_number="${cmd:$tbeg:$((i-tbeg))}"
  if [[ "$io_number" =~ ^[0-9]+$ ]]; then
    trd=1
    if [ "$tcs" -eq 1 ]; then
      tcs=0
      pend=1
    fi
  fi
}

# i が `<(` / `>(` / `$(` の先頭を指す paren substitution を、quote、
# comment、supported heredoc、parameter / arithmetic expansion、nested paren を尊重して
# 1 token 内へ不透明に取り込む。内部の separator を top-level command boundary
# にせず、comment / heredoc body 内の literal paren で閉じ位置を誤らない。
_consume_process_substitution() {
  local ps_prefix=${1:-2}
  local depth=1 ps_sq=0 ps_dq=0 ps_word_start=1 ps_c ps_nc
  local -a PS_HD_DELIMS=() PS_HD_STRIPS=() PS_HD_QUOTED=()
  # 単独形式の判定: サブシェル (`(`、prefix 1) とプロセス置換 (`<(` / `>(`) は常に含めない。
  # コマンド置換 (`$(`) は、消費し終えた後で quote 付き heredoc を cat に渡すだけの形かを見る。
  # SUBST_CONTEXT は呼び出し元が double quote 内から呼ぶときだけ dq にする。入れ子の呼び出し
  # には引き継がない。
  local ps_start=$i ps_kind=dollar ps_ctx=$SUBST_CONTEXT
  SUBST_CONTEXT=""
  if [ "$ps_prefix" -eq 1 ]; then
    ps_kind=subshell
  elif [ "${cmd:$i:1}" != '$' ]; then
    ps_kind=procsub
  fi
  if [ "$ps_kind" != dollar ]; then UNSAFE=1; fi
  i=$((i+ps_prefix))
  while [ "$i" -lt "$n" ] && [ "$depth" -gt 0 ]; do
    ps_c="${cmd:$i:1}"
    if [ "$ps_sq" -eq 1 ]; then
      [ "$ps_c" = "'" ] && ps_sq=0
      i=$((i+1))
      continue
    fi
    if [ "$ps_dq" -eq 1 ]; then
      if [ "$ps_c" = "\\" ]; then
        ps_nc="${cmd:$((i+1)):1}"
        case "$ps_nc" in
          '$'|'`'|'"'|'\'|"$NL") i=$((i+2)); continue ;;
        esac
      elif [ "$ps_c" = '"' ]; then
        ps_dq=0
      fi
      i=$((i+1))
      continue
    fi
    case "$ps_c" in
      "'") ps_sq=1; ps_word_start=0; i=$((i+1)) ;;
      '"') ps_dq=1; ps_word_start=0; i=$((i+1)) ;;
      '\')
        if [ -n "${cmd:$((i+1)):1}" ]; then i=$((i+2)); else i=$((i+1)); fi
        ps_word_start=0
        ;;
      '`') _consume_backtick_substitution; ps_word_start=0 ;;
      '$')
        if [ "${cmd:$((i+1)):1}" = "{" ]; then
          _consume_parameter_expansion
        elif [ "${cmd:$i:3}" = '$((' ]; then
          _consume_arithmetic_scope 3
        elif [ "${cmd:$((i+1)):1}" = "(" ]; then
          _consume_process_substitution
        else
          i=$((i+1))
        fi
        ps_word_start=0
        ;;
      '#')
        if [ "$ps_word_start" -eq 1 ]; then
          _scan_to_literal "$i" "$NL"
          i=$SCAN_END
        else
          i=$((i+1))
        fi
        ps_word_start=0
        ;;
      '<')
        if [ "${cmd:$((i+1)):1}" = "<" ] && [ "${cmd:$((i+2)):1}" != "<" ]; then
          _parse_heredoc_declaration
          if [ "$HDP_OK" -eq 0 ]; then OPAQUE=1; i=$n; return; fi
          PS_HD_DELIMS+=("$HDP_WORD")
          PS_HD_STRIPS+=("$HDP_STRIP")
          PS_HD_QUOTED+=("$HDP_QUOTED")
          i=$HDP_END
        else
          i=$((i+1))
        fi
        ps_word_start=0
        ;;
      ' '|"$TAB") ps_word_start=1; i=$((i+1)) ;;
      "$NL")
        i=$((i+1))
        if [ "${#PS_HD_DELIMS[@]}" -gt 0 ]; then
          local hb_delim hb_strip hb_quoted
          while [ "${#PS_HD_DELIMS[@]}" -gt 0 ] && [ "$i" -lt "$n" ]; do
            hb_delim="${PS_HD_DELIMS[0]}"
            hb_strip="${PS_HD_STRIPS[0]}"
            hb_quoted="${PS_HD_QUOTED[0]}"
            _scan_heredoc_body
            i=$((i+HB_CONSUMED))
            if [ "$HB_FOUND" -eq 1 ]; then
              PS_HD_DELIMS=("${PS_HD_DELIMS[@]:1}")
              PS_HD_STRIPS=("${PS_HD_STRIPS[@]:1}")
              PS_HD_QUOTED=("${PS_HD_QUOTED[@]:1}")
            else
              break
            fi
          done
        fi
        ps_word_start=1
        ;;
      ';') ps_word_start=1; i=$((i+1)) ;;
      '&'|'|')
        ps_nc="${cmd:$((i+1)):1}"
        if [ "$ps_nc" = "$ps_c" ]; then i=$((i+2)); else i=$((i+1)); fi
        ps_word_start=1
        ;;
      '(')
        if [ "${cmd:$((i+1)):1}" = "(" ]; then
          _consume_arithmetic_scope 2
          ps_word_start=0
        else
          depth=$((depth+1)); ps_word_start=1; i=$((i+1))
        fi
        ;;
      ')') depth=$((depth-1)); ps_word_start=0; i=$((i+1)) ;;
      *) ps_word_start=0; i=$((i+1)) ;;
    esac
  done
  if [ "$ps_kind" = dollar ] \
    && { [ "$ps_ctx" != dq ] || ! _is_cat_heredoc_substitution "$ps_start" "$i"; }; then
    UNSAFE=1
  fi
}

# _is_cat_heredoc_substitution <start> <end>: cmd の [start, end) が、quote 付き delimiter
# (`'W'` / `"W"` / `\W`、`<<-` を含む) の heredoc を cat に渡すだけのコマンド置換
# (`$(cat <<'EOF'` + 改行 + 本文 + 改行 + `EOF` + 空白 + `)`) なら 0 を返す。本文は展開も
# 実行もされない。本文の行数に比例した bash の文字列操作を避けるため、判定は awk 1 回で行う。
_is_cat_heredoc_substitution() {
  local hs_text="${cmd:$1:$(($2 - $1))}" hs_inner hs_result
  [ "${hs_text:0:2}" = '$(' ] || return 1
  [ "${hs_text: -1}" = ')' ] || return 1
  hs_inner="${hs_text:2:$((${#hs_text} - 3))}"
  hs_result=$(
    printf '%s\n' "$hs_inner" |
      LC_ALL=C awk -v sq="'" -v dq='"' -v bs='\\' -v tab="$TAB" '
        BEGIN { state = 0; ok = 1 }
        state == 0 {
          if ($0 ~ /^[ \t]*$/) next
          if (!match($0, /^[ \t]*cat[ \t]+<<-?[ \t]*/)) { ok = 0; exit }
          head = substr($0, 1, RLENGTH)
          decl = substr($0, RLENGTH + 1)
          strip = (head ~ /<<-/) ? 1 : 0
          q = substr(decl, 1, 1)
          if (q == sq || q == dq) {
            rest = substr(decl, 2)
            p = index(rest, q)
            if (p <= 1) { ok = 0; exit }
            word = substr(rest, 1, p - 1)
            tail = substr(rest, p + 1)
          } else if (q == bs) {
            rest = substr(decl, 2)
            if (!match(rest, /^[A-Za-z0-9_-]+/)) { ok = 0; exit }
            word = substr(rest, 1, RLENGTH)
            tail = substr(rest, RLENGTH + 1)
          } else { ok = 0; exit }
          if (word !~ /^[A-Za-z0-9_-]+$/ || tail !~ /^[ \t]*$/) { ok = 0; exit }
          state = 1
          next
        }
        state == 1 {
          check = $0
          if (strip) { while (substr(check, 1, 1) == tab) check = substr(check, 2) }
          if (check == word) state = 2
          next
        }
        state == 2 {
          if ($0 !~ /^[ \t]*$/) { ok = 0; exit }
        }
        END { print ((ok && state == 2) ? "1" : "0") }
      '
  )
  [ "$hs_result" = "1" ]
}

# _scan_to_literal: cmd の start 以降で needle 1 文字を bounded window 検索する。
# 呼び出し元の動的 scope にある cmd/n/CHUNK を読み、SCAN_END (needle の位置または n) と
# SCAN_FOUND (0/1) を書き戻す。残り全文 `${cmd:$start}` を行・quote ごとに作ると O(n^2) に
# なるため、各 window の最大コピー量を CHUNK に制限する。
_scan_to_literal() {
  local scan=$1 needle=$2 piece plen head
  SCAN_FOUND=0
  while [ "$scan" -lt "$n" ]; do
    piece="${cmd:$scan:$CHUNK}"
    plen=${#piece}
    head="${piece%%"$needle"*}"
    if [ "${#head}" -lt "$plen" ]; then
      SCAN_END=$((scan+${#head}))
      SCAN_FOUND=1
      return
    fi
    scan=$((scan+plen))
  done
  SCAN_END=$n
}

# i が `<<` の先頭を指す heredoc 宣言の delimiter を解析する。
# 呼び出し元の dynamic scope に HDP_OK / HDP_END / HDP_WORD / HDP_STRIP /
# HDP_QUOTED を書き戻す。main scanner と opaque paren scope で同一の対応
# delimiter 契約を使い、片方だけが本文を paren と誤解釈しないようにする。
_parse_heredoc_declaration() {
  local hj=$((i+2)) hd_wstart hd_wc hd_next
  HDP_OK=0
  HDP_END=$i
  HDP_WORD=""
  HDP_STRIP=0
  HDP_QUOTED=0
  if [ "${cmd:$hj:1}" = "-" ]; then HDP_STRIP=1; hj=$((hj+1)); fi
  while :; do
    case "${cmd:$hj:1}" in
      ' '|"$TAB") hj=$((hj+1)) ;;
      *) break ;;
    esac
  done
  case "${cmd:$hj:1}" in
    "'")
      hj=$((hj+1))
      _scan_to_literal "$hj" "'"
      HDP_WORD="${cmd:$hj:$((SCAN_END-hj))}"
      if [ "$SCAN_FOUND" -eq 0 ] || ! [[ "$HDP_WORD" =~ ^[A-Za-z0-9_-]+$ ]]; then return; fi
      hj=$((SCAN_END+1)); HDP_QUOTED=1
      ;;
    '"')
      hj=$((hj+1))
      _scan_to_literal "$hj" '"'
      HDP_WORD="${cmd:$hj:$((SCAN_END-hj))}"
      if [ "$SCAN_FOUND" -eq 0 ] || ! [[ "$HDP_WORD" =~ ^[A-Za-z0-9_-]+$ ]]; then return; fi
      hj=$((SCAN_END+1)); HDP_QUOTED=1
      ;;
    '\')
      hj=$((hj+1)); hd_wstart=$hj
      while :; do
        hd_wc="${cmd:$hj:1}"
        case "$hd_wc" in
          [A-Za-z0-9_-]) hj=$((hj+1)) ;;
          *) break ;;
        esac
      done
      if [ "$hj" -eq "$hd_wstart" ]; then return; fi
      HDP_WORD="${cmd:$hd_wstart:$((hj-hd_wstart))}"; HDP_QUOTED=1
      ;;
    *)
      hd_wstart=$hj
      while :; do
        hd_wc="${cmd:$hj:1}"
        case "$hd_wc" in
          [A-Za-z0-9_-]) hj=$((hj+1)) ;;
          *) break ;;
        esac
      done
      if [ "$hj" -eq "$hd_wstart" ]; then return; fi
      HDP_WORD="${cmd:$hd_wstart:$((hj-hd_wstart))}"; HDP_QUOTED=0
      ;;
  esac
  hd_next="${cmd:$hj:1}"
  case "$hd_next" in
    ""|' '|"$TAB"|"$NL"|';'|'&'|'|'|'('|')'|'<'|'>')
      HDP_OK=1
      HDP_END=$hj
      ;;
  esac
}

# _scan_heredoc_body: i から始まる 1 entry 分の heredoc 本文を POSIX awk で行走査する。
# Bash の loop で各行を切り出すと、短い行が密集する body では interpreter overhead が
# 5 秒契約を超えるため、本文 tail を 1 回だけ awk へ渡す。HB_CONSUMED は terminator 行の
# 直後 (未終端なら入力末尾) までの byte 数、HB_FOUND は terminator 検出の 0/1。
_scan_heredoc_body() {
  local tail_len=$((n-i)) scan_line
  scan_line=$(
    printf '%s' "${cmd:$i}" |
      LC_ALL=C awk \
        -v delim="$hb_delim" \
        -v strip="$hb_strip" \
        -v quoted="$hb_quoted" \
        -v tab="$TAB" '
          BEGIN { consumed = 0; defer_next = 0; found = 0 }
          {
            line = $0
            check = line
            if (strip) {
              while (substr(check, 1, 1) == tab) check = substr(check, 2)
            }
            is_term = (!defer_next && check == delim)
            consumed += length(line) + 1
            if (is_term) {
              print "1 " consumed
              found = 1
              exit
            }
            if (!quoted && match(line, /\\+$/)) {
              defer_next = RLENGTH % 2
            } else {
              defer_next = 0
            }
          }
          END { if (!found) print "0 " consumed }
        '
  )
  HB_FOUND=${scan_line%% *}
  HB_CONSUMED=${scan_line#* }
  # 最終行に LF が無い場合も awk の record 長では +1 されるため入力長へ clamp する。
  if [ "$HB_CONSUMED" -gt "$tail_len" ]; then HB_CONSUMED=$tail_len; fi
}

# _judge_standalone: analyze_and_rewrite の走査結果 (TVAL / TSTART / TNL / TREDIR / TRTGT /
# TROP / SEPS / UNSAFE) から単独形式かを判定し、RW_STANDALONE に 1 / 0 を書く
# (冒頭コメント「単独形式 (#567)」)。呼び出し元の local を動的スコープで読む。
_judge_standalone() {
  RW_STANDALONE=0
  [ "$UNSAFE" -eq 0 ] || return 0

  local js_t js_n=${#TVAL[@]} js_v js_op
  local -a js_starts=()
  for ((js_t = 0; js_t < js_n; js_t++)); do
    # 改行で始まる行もコマンドとして数える (行頭が redirect / IO number でも数える)。
    # コメントはトークンにならない。
    if [ "${TNL[$js_t]}" -eq 1 ] \
      || { [ "${TSTART[$js_t]}" -eq 1 ] && [ "${TREDIR[$js_t]}" -eq 0 ]; }; then
      js_starts+=("$js_t")
    fi
    if [ "${TRTGT[$js_t]}" -eq 1 ]; then
      # リダイレクトは fd の複製と /dev/null への出力だけ。
      js_v="$(unquote_token "${TVAL[$js_t]}")"
      js_op="${TROP[$js_t]}"
      case "$js_op" in
        '>&')
          [[ "$js_v" =~ ^[0-9]+$ ]] || [ "$js_v" = "/dev/null" ] || return 0
          ;;
        '<&')
          [[ "$js_v" =~ ^[0-9]+$ ]] || return 0
          ;;
        '>'|'>>'|'&>'|'&>>')
          [ "$js_v" = "/dev/null" ] || return 0
          ;;
        *)
          return 0
          ;;
      esac
    fi
  done

  local js_cmd
  if [ "${#js_starts[@]}" -eq 1 ] && [ "${#SEPS[@]}" -eq 0 ]; then
    js_cmd=${js_starts[0]}
  elif [ "${#js_starts[@]}" -eq 2 ] && [ "${#SEPS[@]}" -eq 1 ] && [ "${SEPS[0]}" = "&&" ] \
    && [ "${js_starts[0]}" -eq 0 ] && [ "${js_starts[1]}" -eq 2 ] \
    && [ "${TREDIR[1]}" -eq 0 ] && [ "${TVAL[0]}" = "cd" ]; then
    # 先頭に `cd <dir> &&` を 1 つだけ置いた形。cd はリテラルで、<dir> は redirect でも
    # コマンド置換でもない 1 語。
    case "${TVAL[1]}" in *'$('*) return 0 ;; esac
    js_cmd=${js_starts[1]}
  else
    return 0
  fi

  # env prefix は gh 関連の変数だけで、値は展開を含まない。コマンド語はリテラルの gh。
  while [ "$js_cmd" -lt "$js_n" ]; do
    if [ "${TREDIR[$js_cmd]}" -eq 1 ]; then
      js_cmd=$((js_cmd + 1))
      continue
    fi
    if [[ "${TVAL[$js_cmd]}" =~ ^([A-Za-z_][A-Za-z0-9_]*)= ]]; then
      case "${BASH_REMATCH[1]}" in
        GH_TOKEN|GITHUB_TOKEN|GH_HOST|GH_REPO|GH_ENTERPRISE_TOKEN|GITHUB_ENTERPRISE_TOKEN) ;;
        *) return 0 ;;
      esac
      case "${TVAL[$js_cmd]}" in *'$'*|*'`'*) return 0 ;; esac
      js_cmd=$((js_cmd + 1))
      continue
    fi
    break
  done
  [ "$js_cmd" -lt "$js_n" ] && [ "${TVAL[$js_cmd]}" = "gh" ] || return 0
  RW_STANDALONE=1
  return 0
}

analyze_and_rewrite() {
  local LC_ALL=C
  local cmd="$1"
  local n=${#cmd} i=0
  local sq=0 dq=0 started=0 pend=1 tcs=0 nl=0 tnl=0
  local redir_next=0 trd=0
  local tbeg=0
  local -a FRAG=()
  local c nc
  local NL=$'\n' TAB=$'\t'
  local DBS='\\' BS_DQ='\"'
  # 各トークンの value / 末尾オフセット / command-start フラグ / 物理行頭フラグ (直前に
  # 改行があったか = here-doc 本文など別行のトークンか) を記録する。
  local -a TVAL=() TEND=() TSTART=() TNL=() TREDIR=()
  # heredoc pending キュー (出現順 FIFO)。
  local -a HD_DELIMS=() HD_STRIPS=() HD_QUOTED=()
  local OPAQUE=0
  # 単独形式の判定に使う走査中の記録 (冒頭コメント「単独形式 (#567)」)。UNSAFE は置換・
  # サブシェル・quote の無い heredoc など単独形式に含めない構文を見たら 1 にする。SEPS は
  # top-level の区切り演算子、TRTGT / TROP は redirect target とその演算子、redir_op は
  # 次の redirect target の演算子。
  local UNSAFE=0 redir_op="" trt=0 trop="" SUBST_CONTEXT=""
  local -a SEPS=() TRTGT=() TROP=()
  local HDP_OK=0 HDP_END=0 HDP_WORD="" HDP_STRIP=0 HDP_QUOTED=0
  local SCAN_END=0 SCAN_FOUND=0
  local HB_FOUND=0 HB_CONSUMED=0
  # double quote 内ジャンプの bounded window サイズ。 backslash が密集する入力でも
  # 1 回の window 抽出コストを定数に抑え、 全体を O(n) に保つ (tail 全体を毎回
  # 切り出す設計だと、 backslash が 1 文字おきに現れる入力で O(n^2) に劣化する)。
  local CHUNK=128

  while [ "$i" -lt "$n" ]; do
    if [ "$sq" -eq 1 ]; then
      _scan_to_literal "$i" "'"
      i=$SCAN_END
      if [ "$SCAN_FOUND" -eq 1 ]; then
        i=$((i+1)); sq=0
      fi
      continue
    fi

    if [ "$dq" -eq 1 ]; then
      local dq_piece dq_plen dq_cq dq_cb dq_cd dq_ct
      local dq_lq dq_lb dq_ld dq_lt dq_min dq_kind
      dq_piece="${cmd:$i:$CHUNK}"
      dq_plen=${#dq_piece}
      dq_cq="${dq_piece%%\"*}"
      dq_cb="${dq_piece%%\\*}"
      dq_cd="${dq_piece%%\$*}"
      dq_ct="${dq_piece%%\`*}"
      dq_lq=${#dq_cq}
      dq_lb=${#dq_cb}
      dq_ld=${#dq_cd}
      dq_lt=${#dq_ct}
      dq_min=$dq_plen
      dq_kind=""
      if [ "$dq_lq" -lt "$dq_min" ]; then dq_min=$dq_lq; dq_kind=quote; fi
      if [ "$dq_lb" -lt "$dq_min" ]; then dq_min=$dq_lb; dq_kind=backslash; fi
      if [ "$dq_ld" -lt "$dq_min" ]; then dq_min=$dq_ld; dq_kind=dollar; fi
      if [ "$dq_lt" -lt "$dq_min" ]; then dq_min=$dq_lt; dq_kind=backtick; fi
      if [ "$dq_min" -ge "$dq_plen" ]; then
        # window 内に `"` / `\` / `$` / backtick が無い。
        # window 分だけ進めて再スキャンする (末尾なら次ループの `i<n` で自然終了)。
        i=$((i+dq_plen))
        continue
      fi
      i=$((i+dq_min))
      case "$dq_kind" in
        quote) i=$((i+1)); dq=0 ;;
        backtick) _consume_backtick_substitution ;;
        dollar)
          if [ "${cmd:$((i+1)):1}" = "(" ]; then
            if [ "${cmd:$i:3}" = '$((' ]; then
              _consume_arithmetic_scope 3
            else
              SUBST_CONTEXT=dq
              _consume_process_substitution
            fi
          elif [ "${cmd:$((i+1)):1}" = "{" ]; then
            _consume_parameter_expansion
          else
            # `$[` は旧形式の算術展開。
            if [ "${cmd:$((i+1)):1}" = "[" ]; then UNSAFE=1; fi
            i=$((i+1))
          fi
          ;;
        backslash)
          nc="${cmd:$((i+1)):1}"
          case "$nc" in
            '$'|'`'|'"'|'\') i=$((i+2)) ;;
            "$NL")
              # dq 内の行継続。論理 token 値からのみ除去する。
              FRAG+=("${cmd:$tbeg:$((i-tbeg))}")
              i=$((i+2))
              tbeg=$i
              ;;
            *) i=$((i+1)) ;;
          esac
          ;;
      esac
      continue
    fi

    c="${cmd:$i:1}"
    case "$c" in
      "'")
        if [ "$started" -eq 0 ]; then _begin_token; fi
        sq=1; i=$((i+1))
        ;;
      '"')
        if [ "$started" -eq 0 ]; then _begin_token; fi
        # line continuation が密集する巨大な double quote は、1 件ずつ Bash loop で処理すると
        # 線形でも interpreter overhead が大きい。最初の `"` までに escaped quote (`\"`) と
        # 連続 backslash (`\\`) が無い安全な形は、quote 全体を 1 回だけ sed 正規化して飛ばす。
        # いずれかがある場合は直上の通常 dq scanner へ委ね、escape parity を維持する。
        local dq_open=$i dq_end dq_raw dq_norm
        _scan_to_literal "$((i+1))" '"'
        if [ "$SCAN_FOUND" -eq 1 ]; then
          dq_end=$((SCAN_END+1))
          dq_raw="${cmd:$dq_open:$((dq_end-dq_open))}"
          case "$dq_raw" in
            *\\$'\n'*)
              case "$dq_raw" in
                *"$DBS"*|*"$BS_DQ"*|*'$'*|*'`'*) ;;
                *)
                  FRAG+=("${cmd:$tbeg:$((dq_open-tbeg))}")
                  dq_norm="$(normalize_line_continuations "$dq_raw")"
                  FRAG+=("$dq_norm")
                  i=$dq_end
                  tbeg=$i
                  dq=0
                  continue
                  ;;
              esac
              ;;
          esac
        fi
        dq=1; i=$((i+1))
        ;;
      '`')
        if [ "$started" -eq 0 ]; then _begin_token; fi
        _consume_backtick_substitution
        ;;
      '$')
        if [ "$started" -eq 0 ]; then _begin_token; fi
        if [ "${cmd:$((i+1)):1}" = "{" ]; then
          _consume_parameter_expansion
        elif [ "${cmd:$i:3}" = '$((' ]; then
          _consume_arithmetic_scope 3
        elif [ "${cmd:$((i+1)):1}" = "(" ]; then
          _consume_process_substitution
        else
          # ANSI-C quoting (`$'...'`) は backslash escape を解釈しないと閉じ quote を
          # 誤るため、`$[` は旧形式の算術展開のため、単独形式に含めない。
          case "${cmd:$((i+1)):1}" in "'"|'[') UNSAFE=1 ;; esac
          i=$((i+1))
        fi
        ;;
      '\')
        # クォート外の `\`。 次の 1 文字が LF なら行継続 (トークン連結・行境界にしない)。
        # それ以外は bash 準拠の 1 文字 escape として同一トークンに取り込む。
        nc="${cmd:$((i+1)):1}"
        if [ "$nc" = "$NL" ]; then
          if [ "$started" -eq 1 ]; then
            FRAG+=("${cmd:$tbeg:$((i-tbeg))}")
            i=$((i+2)); tbeg=$i
          else
            # トークン境界での行継続 (`gh pr \<LF>create` 等) は完全に不可視。
            i=$((i+2))
          fi
        else
          if [ "$started" -eq 0 ]; then _begin_token; fi
          if [ -n "$nc" ]; then i=$((i+2)); else i=$((i+1)); fi
        fi
        ;;
      '#')
        if [ "$started" -eq 0 ]; then
          # 語頭の `#` は行末までコメント (改行自体は次ループで区切りとして処理)。
          _scan_to_literal "$i" "$NL"
          i=$SCAN_END
        else
          started=1; i=$((i+1))
        fi
        ;;
      ' '|"$TAB")
        # トークン区切り (コマンド区切りではない)。
        _flush_token
        i=$((i+1))
        ;;
      '>')
        if [ "${cmd:$((i+1)):1}" = "(" ]; then
          if [ "$started" -eq 0 ]; then _begin_token; fi
          _consume_process_substitution
          continue
        fi
        # 出力リダイレクト。次の token は gh の引数ではなく redirect target なので
        # TREDIR を立て、`>--draft` を draft flag と誤認しないようにする。`>>` / `>|` /
        # `>&` は operator 全体を消費し、後半を command separator と誤認しない。
        _mark_io_number
        _flush_token
        redir_next=1
        nc="${cmd:$((i+1)):1}"
        case "$nc" in
          '>'|'|'|'&') redir_op=">$nc"; i=$((i+2)) ;;
          *) redir_op=">"; i=$((i+1)) ;;
        esac
        ;;
      '<')
        if [ "${cmd:$((i+1)):1}" = "(" ]; then
          if [ "$started" -eq 0 ]; then _begin_token; fi
          _consume_process_substitution
          continue
        fi
        # `<` はリダイレクト演算子だが、 `<<`/`<<<` は heredoc / herestring の可能性が
        # あるため個別に判定する。
        _mark_io_number
        _flush_token
        if [ "${cmd:$((i+1)):1}" != "<" ]; then
          redir_next=1
          nc="${cmd:$((i+1)):1}"
          case "$nc" in
            '&'|'>') redir_op="<$nc"; i=$((i+2)) ;;
            *) redir_op="<"; i=$((i+1)) ;;
          esac
        elif [ "${cmd:$((i+2)):1}" = "<" ]; then
          # herestring `<<<`。 heredoc ではない。 3 文字進めて通常のトークン境界にする。
          redir_next=1
          redir_op="<<<"
          i=$((i+3))
        else
          _parse_heredoc_declaration
          if [ "$HDP_OK" -eq 0 ]; then OPAQUE=1; break; fi
          # quote の無い delimiter の本文では $(...) が展開されるため単独形式に含めない。
          if [ "$HDP_QUOTED" -eq 0 ]; then UNSAFE=1; fi
          HD_DELIMS+=("$HDP_WORD")
          HD_STRIPS+=("$HDP_STRIP")
          HD_QUOTED+=("$HDP_QUOTED")
          i=$HDP_END
        fi
        ;;
      "$NL")
        # **改行は command-start にしない** (pend は立てない): here-doc 本文の各行を
        # 新規コマンドと誤認して本文に --draft を挿入し破壊するのを防ぐため。 代わりに
        # nl=1 を立て、 次のトークンに「物理行頭」フラグ (TNL) を付ける。 pending
        # heredoc があれば、 ここから本文モードに入り delimiter 行まで丸ごとスキップする。
        _flush_token
        i=$((i+1))
        if [ "${#HD_DELIMS[@]}" -gt 0 ]; then
          local hb_delim hb_strip hb_quoted
          while [ "${#HD_DELIMS[@]}" -gt 0 ] && [ "$i" -lt "$n" ]; do
            hb_delim="${HD_DELIMS[0]}"; hb_strip="${HD_STRIPS[0]}"; hb_quoted="${HD_QUOTED[0]}"
            _scan_heredoc_body
            i=$((i+HB_CONSUMED))
            if [ "$HB_FOUND" -eq 1 ]; then
              HD_DELIMS=("${HD_DELIMS[@]:1}")
              HD_STRIPS=("${HD_STRIPS[@]:1}")
              HD_QUOTED=("${HD_QUOTED[@]:1}")
            else
              # 未終端 entry は入力末尾まで本文として消費し、走査を終了する。
              break
            fi
          done
        fi
        nl=1
        ;;
      ';')
        _flush_token
        SEPS+=(";")
        pend=1
        i=$((i+1))
        ;;
      '&'|'|')
        _flush_token
        nc="${cmd:$((i+1)):1}"
        if [ "$c" = "&" ] && [ "$nc" = ">" ]; then
          # Bash の combined redirect `&>` / `&>>`。command boundary ではない。
          redir_next=1
          if [ "${cmd:$((i+2)):1}" = ">" ]; then
            redir_op="&>>"; i=$((i+3))
          else
            redir_op="&>"; i=$((i+2))
          fi
        else
          if [ "$nc" = "$c" ]; then
            SEPS+=("$c$c"); i=$((i+2))
          else
            SEPS+=("$c"); i=$((i+1))
          fi
          pend=1
        fi
        ;;
      '(')
        if [ "$started" -eq 1 ]; then
          # `$()` / `$((...))` は直前の `$` branch で丸ごと消費済み。
          # ここに到達するトークン途中の `(` は関数定義 / 配列代入等の
          # 構文として 1 文字進める (単独形式には含めない)。
          UNSAFE=1
          i=$((i+1))
        else
          # コマンド位置の `((...))` は算術コマンド、`(...)` は
          # documented opaque subshell。generic paren-scope consumer で token 内へ
          # 丸ごと取り込む。
          _begin_token
          if [ "${cmd:$((i+1)):1}" = "(" ]; then
            _consume_arithmetic_scope 2
          else
            _consume_process_substitution 1
          fi
        fi
        ;;
      ')')
        # top-level の閉じ括弧は単独形式に含めない。
        _flush_token
        UNSAFE=1
        pend=1; i=$((i+1))
        ;;
      *)
        if [ "$started" -eq 0 ]; then _begin_token; fi
        i=$((i+1))
        ;;
    esac
  done
  _flush_token

  local ntok=${#TVAL[@]} t=0 v
  local -a INS=()   # ` --draft` を挿入するオフセット (昇順)
  while [ "$t" -lt "$ntok" ]; do
    if [ "${TSTART[$t]}" -eq 1 ] && [ "${TREDIR[$t]}" -eq 0 ]; then
      local k=$t
      local boundary_hit=0
      # 先頭の env-var assignment (`NAME=VALUE`) を skip。
      # **境界越境ガード (v0.2.1 fix)**: env-skip ループは現在のコマンド境界 (token $t) 内のみで
      # 動かす。 $k > $t で次の command-start (`TSTART=1`) または next-line (`TNL=1`) に達したら
      # boundary_hit=1 で記録して break する。 これが無いと `FOO=bar; gh pr create` のような
      # 連結で、 `FOO=bar` を skip した後 boundary を越境して次の `gh` 段の `pr create` まで
      # env-skip 走査が伸び、 同じ `create` オフセットに **2 度** ` --draft` を挿入する重複付与
      # バグになる。 `gh` は重複 `--draft` を寛容に扱うため機能破壊は無いが parser bug として
      # は明確。 **boundary_hit を flag に立てる理由 (v0.2.1 fix #2 — codex review 指摘)**: 単に
      # break するだけでは `k` は次コマンドの `gh` を指したまま落下し、 後段の `gh|*/gh)`
      # matcher が走って ` --draft` を 1 回挿入してしまう。 さらに outer while が `t=$((t+1))`
      # で次イテレーションに進み、 `TSTART[$t]=1` の `gh` で改めて正規処理が走るため、 同じ
      # オフセットに 2 度 INS が push される。 boundary_hit を立てて outer iteration を直接
      # skip すれば、 outer の次イテレーション (= t=1 の `gh`) で 1 回だけ正規処理が走る。
      while [ "$k" -lt "$ntok" ]; do
        if [ "$k" -gt "$t" ] && { [ "${TSTART[$k]}" -eq 1 ] || [ "${TNL[$k]}" -eq 1 ]; }; then
          boundary_hit=1
          break
        fi
        if [ "${TREDIR[$k]}" -eq 1 ]; then
          k=$((k+1))
          continue
        fi
        v="$(unquote_token "${TVAL[$k]}")"
        if [[ "$v" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then k=$((k+1)); else break; fi
      done
      if [ "$boundary_hit" -eq 1 ]; then
        t=$((t+1))
        continue
      fi
      if [ "$k" -lt "$ntok" ]; then
        v="$(unquote_token "${TVAL[$k]}")"
        case "$v" in
          gh|*/gh)
            k=$((k+1))
            # gh と subcommand の間に置ける、 値を取る global option は `-R` / `--repo` のみ。
            # 分離形 `-R x` は値も skip、 連結形 `-R=x` / `--repo=x` と attached 短縮形 `-Rx`
            # (実機確認: `gh -Rcli/cli pr list` は有効) は自己完結なので flag のみ skip する。
            # 汎用 glob で skip すると `gh extension exec myext pr create` の引数を subcommand と
            # 取り違えるため、 明示的に `-R` / `--repo` 系だけを扱う。
            while [ "$k" -lt "$ntok" ] && [ "${TSTART[$k]}" -eq 0 ] && [ "${TNL[$k]}" -eq 0 ]; do
              if [ "${TREDIR[$k]}" -eq 1 ]; then k=$((k+1)); continue; fi
              v="$(unquote_token "${TVAL[$k]}")"
              case "$v" in
                -R=*|--repo=*) k=$((k+1)) ;;                                   # 連結 = 形 (自己完結)
                -R|--repo)
                  k=$((k+1))
                  while [ "$k" -lt "$ntok" ] && [ "${TSTART[$k]}" -eq 0 ] && [ "${TNL[$k]}" -eq 0 ] && [ "${TREDIR[$k]}" -eq 1 ]; do k=$((k+1)); done
                  [ "$k" -lt "$ntok" ] && [ "${TSTART[$k]}" -eq 0 ] && [ "${TNL[$k]}" -eq 0 ] && k=$((k+1))
                  ;;  # 分離形: redirect を除く値 (repo) も skip
                -R?*) k=$((k+1)) ;;                                            # attached 短縮形 -Rvalue (gh で有効・自己完結)
                *) break ;;
              esac
            done
            # subcommand が `pr`、 次が `create` のときだけ対象。 gh と **同一コマンド・同一行**
            # の token に限定し (TSTART=0 && TNL=0)、 `gh && pr create` のように別コマンドの
            # pr/create を境界を跨いで誤マッチしない。
            if [ "$k" -lt "$ntok" ]; then
              v="$(unquote_token "${TVAL[$k]}")"
              if [ "${TSTART[$k]}" -eq 0 ] && [ "${TNL[$k]}" -eq 0 ] && [ "${TREDIR[$k]}" -eq 0 ] && [ "$v" = "pr" ]; then
                k=$((k+1))
                # `pr` と `create` の間にも repo flag を置ける (`gh pr -R owner/repo create` は
                # gh が許容する有効形) ので、 ここでも `-R` / `--repo` (+ 値) を skip する。
                while [ "$k" -lt "$ntok" ] && [ "${TSTART[$k]}" -eq 0 ] && [ "${TNL[$k]}" -eq 0 ]; do
                  if [ "${TREDIR[$k]}" -eq 1 ]; then k=$((k+1)); continue; fi
                  v="$(unquote_token "${TVAL[$k]}")"
                  case "$v" in
                    -R=*|--repo=*) k=$((k+1)) ;;
                    -R|--repo)
                      k=$((k+1))
                      while [ "$k" -lt "$ntok" ] && [ "${TSTART[$k]}" -eq 0 ] && [ "${TNL[$k]}" -eq 0 ] && [ "${TREDIR[$k]}" -eq 1 ]; do k=$((k+1)); done
                      [ "$k" -lt "$ntok" ] && [ "${TSTART[$k]}" -eq 0 ] && [ "${TNL[$k]}" -eq 0 ] && k=$((k+1))
                      ;;
                    -R?*) k=$((k+1)) ;;
                    *) break ;;
                  esac
                done
                if [ "$k" -lt "$ntok" ] && [ "${TSTART[$k]}" -eq 0 ] && [ "${TNL[$k]}" -eq 0 ] && [ "${TREDIR[$k]}" -eq 0 ] && [ "$(unquote_token "${TVAL[$k]}")" = "create" ]; then
                  local cidx=$k j=$((k+1)) on=0 off=0 dval
                  # この invocation の引数 (次の command-start まで) の draft 指定を判定する。
                  #   on  : --draft / --draft=<truthy> / -d / -d=<truthy>  (既に draft 指定あり)
                  #   off : --draft=<falsy> / -d=<falsy>                    (= 明示的 非 draft)
                  # falsy は cobra (strconv.ParseBool) の偽値: false/False/FALSE/0/f/F。
                  # **値を取るフラグ (--title 等) の分離形の値は skip** する。 これをしないと
                  # `--title "--draft"` / `--body "--draft=false"` のように値が draft-flag 風の
                  # 文字列のとき、 値をフラグと誤認して付与漏れ / 誤 deny する。 連結形
                  # (`--title=...`) は自己完結なので値 skip 不要。
                  # 引数スキャンは「コマンド行内」に限定する: 次の command-start (TSTART=1) または
                  # 次の物理行 (TNL=1 = here-doc 本文など) で停止し、 別行のトークンを引数と誤認しない。
                  while [ "$j" -lt "$ntok" ] && [ "${TSTART[$j]}" -eq 0 ] && [ "${TNL[$j]}" -eq 0 ]; do
                    if [ "${TREDIR[$j]}" -eq 1 ]; then
                      j=$((j+1))
                      continue
                    fi
                    v="$(unquote_token "${TVAL[$j]}")"
                    case "$v" in
                      -t|--title|-b|--body|-F|--body-file|-B|--base|-H|--head|-a|--assignee|-l|--label|-m|--milestone|-p|--project|-r|--reviewer|-T|--template|--recover|-R|--repo)
                        # 値消費フラグ: redirect と target は argv に入らないため飛ばし、
                        # 同一行の次の非 redirect token (= 値) を skip する。
                        j=$((j+1))
                        while [ "$j" -lt "$ntok" ] && [ "${TSTART[$j]}" -eq 0 ] && [ "${TNL[$j]}" -eq 0 ] && [ "${TREDIR[$j]}" -eq 1 ]; do
                          j=$((j+1))
                        done
                        [ "$j" -lt "$ntok" ] && [ "${TSTART[$j]}" -eq 0 ] && [ "${TNL[$j]}" -eq 0 ] && j=$((j+1))
                        continue ;;
                      --draft|-d) on=1 ;;
                      --draft=*|-d=*)
                        # 値部のクォートを剥がす (`--draft="false"` は bash が --draft=false を
                        # 渡すため falsy 判定が必要)。
                        dval="$(unquote_token "${v#*=}")"
                        case "$dval" in
                          false|False|FALSE|0|f|F) off=1 ;;
                          *) on=1 ;;
                        esac ;;
                    esac
                    j=$((j+1))
                  done
                  # `--draft=false` 等の明示的 非 draft は enforce 方針違反として deny する
                  # (truthy / 未指定より優先)。 README『PR は必ず draft で起こす』に合わせる。
                  # opaque fallback (#144) の deny 判定はここでは行わない: fallback は発動
                  # 位置に依らず常に deny する契約のため、 ループ終了後に OPAQUE を 1 回
                  # 全体判定する (このループ内で per-invocation に判定すると、 fallback が
                  # 対象 invocation の外側で発動したケースを見逃す)。
                  if [ "$off" -eq 1 ]; then
                    RW_DENY=1
                  elif [ "$on" -eq 0 ]; then
                    INS+=("${TEND[$cidx]}")
                  fi
                fi
              fi
            fi
            ;;
        esac
      fi
    fi
    t=$((t+1))
  done

  # opaque fallback (#144) が発動していたら、 発動位置 (対象 invocation の引数領域内か、
  # 別コマンドの領域か) に依らず常に deny する (契約 1 本化。 fallback 以降は解析不能な
  # ため、 挿入対象があっても書き換えを返さず、 コマンド文字列は原文のまま返す)。
  if [ "$OPAQUE" -eq 1 ]; then
    RW_DENY=1
    RW_CHANGED=0
    RW_OUT="$cmd"
    return
  fi

  _judge_standalone

  local m=${#INS[@]}
  if [ "$m" -eq 0 ]; then RW_CHANGED=0; RW_OUT="$cmd"; return; fi
  # オフセットは昇順なので、 後ろから挿入して前方オフセットの不変性を保つ。
  local result="$cmd" idx=$((m-1)) off
  while [ "$idx" -ge 0 ]; do
    off="${INS[$idx]}"
    result="${result:0:$off} --draft${result:$off}"
    idx=$((idx-1))
  done
  RW_CHANGED=1; RW_OUT="$result"
}

analyze_and_rewrite "$COMMAND"

# `--draft=false` 等の明示的 非 draft 指定、 または未対応 heredoc delimiter 構文による
# opaque fallback (発動位置に依らず) は enforce 方針違反 / 解析不能として deny する。
if [ "$RW_DENY" -eq 1 ]; then
  jq -n '{
    "hookSpecificOutput": {
      "hookEventName": "PreToolUse",
      "permissionDecision": "deny",
      "permissionDecisionReason": "enforce-draft-pr: `--draft=false` のように非 draft を明示する PR 作成、または未対応の heredoc delimiter 構文のため draft 指定を解析できないコマンドはこのプラグインの方針 (PR は必ず draft で起こす) で許可していません。`--draft=false` を外して draft PR を作成するか、heredoc の delimiter を単純な形 (`<<EOF` / `<<'"'"'EOF'"'"'` 等) に書き直すか、draft 強制が不要ならこのプラグインを無効化してください。"
    }
  }'
  exit 0
fi

# どの invocation も既に draft 指定済みなら書き換え不要。
[ "$RW_CHANGED" -eq 1 ] || exit 0

# 書き換えが要るコマンドは、単独形式のときだけ allow を返す。
if [ "$RW_STANDALONE" -ne 1 ]; then
  jq -n --arg reason "$NOT_STANDALONE_REASON" '{
    "hookSpecificOutput": {
      "hookEventName": "PreToolUse",
      "permissionDecision": "deny",
      "permissionDecisionReason": $reason
    }
  }'
  exit 0
fi

jq -n --arg cmd "$RW_OUT" '{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "allow",
    "permissionDecisionReason": "PR は draft として作成されます",
    "updatedInput": {
      "command": $cmd
    }
  }
}'
