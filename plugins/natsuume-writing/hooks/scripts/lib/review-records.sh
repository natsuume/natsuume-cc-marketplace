#!/bin/bash
# review-records.sh
# natsuume-writing の review の記録を書き込み・照合する関数集。source して使う。
# record-review.sh (記録を書く hook) と block-unreviewed-doc-push.sh (記録を照合する push gate)
# が共有する。テキスト系文書の判定 (is_text_document_path) のため、同じディレクトリの
# text-paths.sh を自分で source する。
#
# Linux (WSL2) と macOS の bash 3.2 の両方で動く書き方にする (連想配列・`${var,,}` 等の
# 大文字小文字変換の展開・`mapfile`・GNU 固有のコマンドオプションを使わない)。
#
# ## 記録
#
# 置き場所は、記録するファイルが属する work tree の git-dir (`git rev-parse --absolute-git-dir`。
# linked worktree なら `.git/worktrees/<name>`) 直下の `.claude-natsuume-writing-reviewed`。
# 1 行 1 記録で、次の形の行を追記する (同じ内容の行が重複してもよい):
#
#   <branch>\t<記録時点の HEAD の commit OID (unborn なら空)>\t<repo 相対 path>\n
#
# 記録は review を始めたことを示し、指摘を反映したことは示さない (記録を書く hook は skill の
# 読み込みの時点で発火し、skill 内の手順より前に動くため)。
#
# ## 関数の入出力
#
# extract_review_paths <cwd> <args>
#   args の文字列 S から、既存の通常ファイル (`-f`。symlink は辿る) を指す部分文字列を取り出し、
#   解決した path を 1 行 1 件で stdout に出す。終了コードは 0。
#   - 見るのは args の先頭の REVIEW_ARGS_MAX_LENGTH (4096) byte だけで、それより後ろは切り捨てる
#   - path 文字: ASCII の `A`〜`Z` `a`〜`z` `0`〜`9` `.` `_` `/` `~` `-`。照合は文字を明示的に
#     列挙した case のパターンで書く (`[a-z]` の範囲や `[[:alnum:]]` は locale で意味が変わる
#     ため使わない)
#   - 開始位置 i は、i = 0 か、直前の文字 S[i-1] が path 文字でない位置 (空白・日本語・引用符・
#     バッククォート・括弧・`@`・`,` 等の後)。`/` の直後からは始めない
#   - 開始位置 i では、S[i..e) のうち末尾がテキスト系文書の拡張子 (`.md` / `.markdown` / `.rst` /
#     `.adoc`。大文字小文字を区別しない) で終わり、長さが REVIEW_PATH_MAX_LENGTH (1024) byte
#     以下のものを、長い順に試す。LF か TAB を含む候補は試さない
#   - 拡張子の直後 S[e] が `.` 以外の path 文字なら、その e では終わらない (README.md.bak・
#     README.mdx 等の一部を取り出さない)。S[e] が `.` なら、S[e+1] が path 文字でないときだけ
#     終わる (文末の `.` は区切り)
#   - 候補の解決: `/` で始まれば絶対 path、`~/` で始まれば先頭の `~/` を `$HOME/` に置き換え、
#     それ以外は `<cwd>/<候補>`。解決した path が `-f` なら一致
#   - 一致したら解決した path を出し、i = e から走査を続ける。一致しなければ i + 1 に進む
#   - `LC_ALL=C` と UTF-8 の locale で同じ結果になる。path 文字が ASCII だけのため、関数の中では
#     LC_ALL=C にしてバイト単位で走査し、UTF-8 の文字の途中 (2 byte 目以降) からは始めない。
#     UTF-8 の locale で文字単位に走査したときと同じ開始位置になり、呼び出し側の locale に
#     依らず同じバイト列を出す
#
# record_review_path <cwd> <解決済みの file path>
#   file が cwd の work tree の中にあれば、その work tree の記録ファイルに 1 行を追記する。終了
#   コードは 0 (記録しない場合も 0。呼び出し側の hook は fail-open)。git は cwd の work tree の
#   toplevel でだけ実行し、file の directory では起動しない。dir = dirname、base = basename として:
#   - toplevel = `git -C <cwd> rev-parse --show-toplevel` を `pwd -P` で実際の path にしたもの。
#     取れなければ (cwd が repo の外) 記録しない
#   - dir を `pwd -P` で実際の path にし、toplevel の下になければ記録しない。toplevel からの
#     相対 directory に `.git` の要素があるもの (.git の中) と、toplevel より下の directory に
#     `.git` があるもの (入れ子の repo・work tree の中に置いた linked worktree) も記録しない
#   - repo 相対 path = toplevel からの相対 directory + base。git-dir =
#     `git -C <toplevel> rev-parse --absolute-git-dir`
#   - branch = `git -C <toplevel> symbolic-ref --short -q HEAD`。取れなければ (detached HEAD)
#     記録しない
#   - HEAD = `git -C <toplevel> rev-parse -q --verify 'HEAD^{commit}'`。取れなければ空文字
#   - repo 相対 path が TAB か LF を含めば記録しない
#   - `review_record_file <git-dir>` に 1 行を追記する。記録ファイルが symlink か、通常ファイル
#     以外のものとして存在する場合は書かない
#
# doc_paths_requiring_review <target_cwd> <merge_base>
#   merge_base から HEAD までの diff のうち、review の記録を求める文書の repo 相対 path を
#   NUL 区切りで stdout に出す。終了コードは 0。git が失敗したら非 0 を返す。diff は次の形で
#   取る:
#
#     git -C <target_cwd> -c core.quotePath=false -c diff.relative=false diff --name-status -z \
#       -M100% --diff-filter=AMRT --ignore-submodules=none <merge_base> HEAD --
#
#   - 末尾の `--` は、work tree に revision と同じ名前のファイル (`HEAD` 等) があっても引数を
#     revision として扱わせるため
#   - R (内容が完全に同じ rename): rename 元もテキスト系文書なら求めない。rename 元が
#     is_text_document_path を満たさなければ、A と同じく扱う
#   - A: is_text_document_path を満たせば求める
#   - M と T (symlink と通常ファイルの切り替え): is_text_document_path を満たし、かつ
#     is_version_only_change が 0 でなければ求める
#   - A・M・T のうち、HEAD の tree で通常ファイル (mode 100644 / 100755) でないもの (symlink・
#     submodule 等) は求めない (中身が本文ではなく、記録も付けられないため)
#   - D: diff-filter で除くため対象外
#   - 内容も変えた rename は `-M100%` により D と A に分かれ、新しい path の A として扱う
#   - 一時ファイルを作れない場合と、diff の出力に想定外の status があるか途中で切れている
#     場合も非 0 を返す
#
# is_version_only_change <target_cwd> <merge_base> <path>
#   `git -C <target_cwd> cat-file blob <merge_base>:<path>` と `HEAD:<path>` のそれぞれを
#   `sed -E 's/[0-9]+\.[0-9]+\.[0-9]+/@@natsuume-writing-version@@/g'` に通した結果が一致すれば
#   0 (版数だけの変更)、
#   一致しなければ 1。cat-file・sed・一時ファイルの作成が失敗したら 1 (記録を求める側に倒す)。
#   sed は LC_ALL=C で動かす (`[0-9]` を ASCII の数字に限り、UTF-8 として不正なバイト列でも
#   失敗させない)。内容は一時ファイルに受けて比べる (`$(...)` は末尾の改行を落とすため)。
#
# has_review_record <git_dir> <branch> <base_branch> <merge_base> <path>
#   記録ファイルの行 (b, h, p) のうち、p が path と完全に一致し、かつ「b が branch」または
#   「b が base_branch で h が merge_base」のものがあれば 0 (review 済み)、無ければ 1。
#   記録ファイルが無い・読めない場合も 1。比較は文字列の完全一致で行う (glob として解釈しない)。
#   h が空の行を正しく分けるため、行は TAB を IFS にした read ではなく文字列の展開で分ける。
#
# review_record_file <git_dir>
#   記録ファイルの path (`<git_dir>/.claude-natsuume-writing-reviewed`) を stdout に出す。
#
# ## 前提
#
# 利用者は repo の持ち主本人であり、記録ファイルや ref などのローカルの状態を意図的に細工する
# ことは想定しない。

_REVIEW_RECORDS_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=text-paths.sh
source "$_REVIEW_RECORDS_LIB_DIR/text-paths.sh"

REVIEW_RECORD_FILE_NAME=".claude-natsuume-writing-reviewed"

# extract_review_paths が見る args の長さと、取り出す 1 つの path の長さの上限 (byte)。
REVIEW_ARGS_MAX_LENGTH=4096
REVIEW_PATH_MAX_LENGTH=1024

# _review_records_mktemp
# 一時ファイルを作り、その path を stdout に出す。作れなければ非 0。
_review_records_mktemp() {
  mktemp "${TMPDIR:-/tmp}/natsuume-writing-review.XXXXXX" 2>/dev/null
}

# _review_records_is_continuation_byte <1 byte の文字列>
# UTF-8 の 2 byte 目以降 (0x80〜0xBF) なら 0。LC_ALL=C の中で呼ぶ。printf の `'c` の値が符号付きの
# char として返された場合に備えて、負の値の範囲 (-128〜-65) も見る。
_review_records_is_continuation_byte() {
  local code
  printf -v code '%d' "'$1" 2>/dev/null || return 1
  ((code >= 128 && code <= 191)) || ((code >= -128 && code <= -65))
}

# extract_review_paths <cwd> <args> (契約はファイルヘッダ)
# 本体を subshell にして、LC_ALL=C の設定を関数の中だけに留める。候補の終端になりうる位置
# (拡張子で終わる位置) を先に 1 回の走査で集め、開始位置ごとにその中から長い順に試す。
extract_review_paths() (
  LC_ALL=C
  local cwd="$1"
  local text="${2:0:REVIEW_ARGS_MAX_LENGTH}"
  local length=${#text}
  local tab=$'\t'
  local newline=$'\n'

  local -a ends=()
  local position=0
  while ((position < length)); do
    if [ "${text:position:1}" = "." ]; then
      case "${text:position+1:8}" in
        [mM][aA][rR][kK][dD][oO][wW][nN]*) ends+=("$((position + 9))") ;;
        [aA][dD][oO][cC]*) ends+=("$((position + 5))") ;;
        [rR][sS][tT]*) ends+=("$((position + 4))") ;;
        [mM][dD]*) ends+=("$((position + 3))") ;;
      esac
    fi
    position=$((position + 1))
  done

  local start=0 next index end candidate resolved
  while ((start < length)); do
    next=$((start + 1))
    if ((start > 0)); then
      case "${text:start-1:1}" in
        [ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._/~-]) start=$next; continue ;;
      esac
    fi
    if _review_records_is_continuation_byte "${text:start:1}"; then
      start=$next
      continue
    fi
    index=$((${#ends[@]} - 1))
    while ((index >= 0)); do
      end=${ends[index]}
      index=$((index - 1))
      ((end > start)) || break
      ((end - start <= REVIEW_PATH_MAX_LENGTH)) || continue
      candidate="${text:start:end-start}"
      case "$candidate" in
        *"$tab"* | *"$newline"*) continue ;;
        *.[mM][dD] | *.[mM][aA][rR][kK][dD][oO][wW][nN] | *.[rR][sS][tT] | *.[aA][dD][oO][cC]) ;;
        *) continue ;;
      esac
      # 拡張子の直後が path 文字なら (README.md.bak・README.mdx 等の一部)、その位置では終わらない。
      # `.` だけは、その次が path 文字でないとき (文末の `.` 等) に区切りとみなす。
      case "${text:end:1}" in
        [ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_/~-]) continue ;;
        .)
          case "${text:end+1:1}" in
            [ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._/~-]) continue ;;
          esac
          ;;
      esac
      case "$candidate" in
        /*) resolved="$candidate" ;;
        \~/*) resolved="$HOME/${candidate:2}" ;;
        *) resolved="$cwd/$candidate" ;;
      esac
      if [ -f "$resolved" ]; then
        printf '%s\n' "$resolved"
        next=$end
        break
      fi
    done
    start=$next
  done
  return 0
)

# record_review_path <cwd> <解決済みの file path> (契約はファイルヘッダ)
# git は cwd の work tree の toplevel でだけ実行し、file の directory では起動しない (別の repo の
# 設定で git が外部のプログラムを起動しないようにするため)。file の位置は `pwd -P` で求めた実際の
# path を toplevel と文字列で比べて判定する。
record_review_path() {
  local cwd="$1"
  local file="$2"
  local dir="${file%/*}"
  local base="${file##*/}"
  case "$file" in
    */*) [ -n "$dir" ] || dir="/" ;;
    *) dir="." ;;
  esac
  [ -n "$base" ] || return 0

  local toplevel
  toplevel=$(git -C "$cwd" rev-parse --show-toplevel 2>/dev/null) || return 0
  [ -n "$toplevel" ] || return 0
  toplevel=$(cd "$toplevel" 2>/dev/null && pwd -P) || return 0
  local real_dir
  real_dir=$(cd "$dir" 2>/dev/null && pwd -P) || return 0

  # file が toplevel の下になければ記録しない。toplevel からの相対 directory を求める。
  local relative_dir=""
  if [ "$real_dir" != "$toplevel" ]; then
    case "$real_dir" in
      "$toplevel"/*) relative_dir="${real_dir#"$toplevel"/}/" ;;
      *) return 0 ;;
    esac
  fi
  # .git の中のファイルと、toplevel より下に `.git` を持つ directory (入れ子の repo・linked
  # worktree) の中のファイルは記録しない。
  case "/$relative_dir" in
    */.git/*) return 0 ;;
  esac
  local probe="$real_dir"
  while [ -n "$probe" ] && [ "$probe" != "$toplevel" ]; do
    [ -e "$probe/.git" ] && return 0
    probe="${probe%/*}"
  done

  local git_dir
  git_dir=$(git -C "$toplevel" rev-parse --absolute-git-dir 2>/dev/null) || return 0
  [ -n "$git_dir" ] || return 0
  local branch
  branch=$(git -C "$toplevel" symbolic-ref --short -q HEAD 2>/dev/null) || return 0
  [ -n "$branch" ] || return 0
  local head
  head=$(git -C "$toplevel" rev-parse -q --verify 'HEAD^{commit}' 2>/dev/null) || head=""

  local relative="${relative_dir}${base}"
  local tab=$'\t'
  local newline=$'\n'
  case "$relative" in
    *"$tab"* | *"$newline"*) return 0 ;;
  esac

  local record_file
  record_file=$(review_record_file "$git_dir")
  # 記録ファイルが symlink か通常ファイル以外なら、その先に書かない。
  if [ -L "$record_file" ] || { [ -e "$record_file" ] && [ ! -f "$record_file" ]; }; then
    return 0
  fi
  printf '%s\t%s\t%s\n' "$branch" "$head" "$relative" >>"$record_file" 2>/dev/null || return 0
  return 0
}

# _review_records_is_non_regular_in_head <target_cwd> <repo 相対 path>
# HEAD の tree で path が通常ファイル (mode 100644 / 100755) 以外 (symlink の 120000・submodule の
# 160000 等) なら 0。ls-tree が失敗した場合と path が HEAD に無い場合は 1 (記録を求める側に倒す)。
_review_records_is_non_regular_in_head() {
  local entry
  entry=$(git -C "$1" --literal-pathspecs ls-tree --full-tree HEAD -- "$2" 2>/dev/null) || return 1
  [ -n "$entry" ] || return 1
  case "${entry%% *}" in
    100644 | 100755) return 1 ;;
  esac
  return 0
}

# doc_paths_requiring_review <target_cwd> <merge_base> (契約はファイルヘッダ)
# diff の出力は NUL 区切りで、shell の変数には NUL を入れられないため、一時ファイルに受けて
# から読む。一時ファイルは関数を抜ける前に消す (source する script の trap には触れない)。
doc_paths_requiring_review() {
  local target_cwd="$1"
  local merge_base="$2"
  local listing
  listing=$(_review_records_mktemp) || return 1
  if ! git -C "$target_cwd" -c core.quotePath=false -c diff.relative=false \
    diff --name-status -z -M100% --diff-filter=AMRT --ignore-submodules=none \
    "$merge_base" HEAD -- >"$listing" 2>/dev/null; then
    rm -f "$listing"
    return 1
  fi

  local status_code=0
  local change path source_path
  while IFS= read -r -d '' change; do
    case "$change" in
      R*)
        # 内容が同じ rename (`-M100%` で R になるもの) は、rename 元もテキスト系文書なら記録を
        # 求めない。rename 元がテキスト系文書でなければ (txt を md にした・除外 directory から
        # 移した等)、追加と同じく扱う。
        if ! IFS= read -r -d '' source_path || ! IFS= read -r -d '' path; then
          status_code=1
          break
        fi
        is_text_document_path "$source_path" && continue
        is_text_document_path "$path" || continue
        _review_records_is_non_regular_in_head "$target_cwd" "$path" && continue
        printf '%s\0' "$path"
        ;;
      A | M | T)
        if ! IFS= read -r -d '' path; then
          status_code=1
          break
        fi
        is_text_document_path "$path" || continue
        _review_records_is_non_regular_in_head "$target_cwd" "$path" && continue
        if [ "$change" != "A" ] && is_version_only_change "$target_cwd" "$merge_base" "$path"; then
          continue
        fi
        printf '%s\0' "$path"
        ;;
      *)
        status_code=1
        break
        ;;
    esac
  done <"$listing"
  rm -f "$listing"
  return "$status_code"
}

# is_version_only_change <target_cwd> <merge_base> <path> (契約はファイルヘッダ)
is_version_only_change() {
  local target_cwd="$1"
  local merge_base="$2"
  local path="$3"
  local before after
  before=$(_review_records_mktemp) || return 1
  if ! after=$(_review_records_mktemp); then
    rm -f "$before"
    return 1
  fi

  local status_code=1
  if _review_records_normalized_blob "$target_cwd" "${merge_base}:${path}" "$before" &&
    _review_records_normalized_blob "$target_cwd" "HEAD:${path}" "$after" &&
    cmp -s "$before" "$after"; then
    status_code=0
  fi
  rm -f "$before" "$after"
  return "$status_code"
}

# _review_records_normalized_blob <target_cwd> <object> <output_file>
# blob の内容の版数 (X.Y.Z の形の数字) を、本文に現れない文字列に置き換えて output_file に書く
# (`X.Y.Z` のような文字そのものを版数に書き換えた変更を、版数だけの変更とみなさないため)。
# git と sed のどちらかが失敗したら非 0。
_review_records_normalized_blob() {
  git -C "$1" cat-file blob "$2" 2>/dev/null |
    LC_ALL=C sed -E 's/[0-9]+\.[0-9]+\.[0-9]+/@@natsuume-writing-version@@/g' >"$3" 2>/dev/null
  local -a statuses=("${PIPESTATUS[@]}")
  [ "${statuses[0]}" -eq 0 ] && [ "${statuses[1]}" -eq 0 ]
}

# has_review_record <git_dir> <branch> <base_branch> <merge_base> <path> (契約はファイルヘッダ)
has_review_record() {
  local git_dir="$1"
  local branch="$2"
  local base_branch="$3"
  local merge_base="$4"
  local path="$5"
  local record_file
  record_file=$(review_record_file "$git_dir")
  [ -f "$record_file" ] || return 1

  local tab=$'\t'
  local line rest recorded_branch recorded_head recorded_path
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      *"$tab"*"$tab"*) ;;
      *) continue ;;
    esac
    recorded_branch="${line%%"$tab"*}"
    rest="${line#*"$tab"}"
    recorded_head="${rest%%"$tab"*}"
    recorded_path="${rest#*"$tab"}"
    [ "$recorded_path" = "$path" ] || continue
    if [ "$recorded_branch" = "$branch" ]; then
      return 0
    fi
    if [ "$recorded_branch" = "$base_branch" ] && [ "$recorded_head" = "$merge_base" ]; then
      return 0
    fi
  done <"$record_file"
  return 1
}

# review_record_file <git_dir> (契約はファイルヘッダ)
review_record_file() {
  printf '%s\n' "$1/$REVIEW_RECORD_FILE_NAME"
}
