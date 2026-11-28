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
#   - path 文字: ASCII の `A`〜`Z` `a`〜`z` `0`〜`9` `.` `_` `/` `~` `-`。照合は文字を明示的に
#     列挙した case のパターンで書く (`[a-z]` の範囲や `[[:alnum:]]` は locale で意味が変わる
#     ため使わない)
#   - 開始位置 i は、i = 0 か、直前の文字 S[i-1] が path 文字でない位置 (空白・日本語・引用符・
#     バッククォート・括弧・`@`・`,` 等の後)。`/` の直後からは始めない
#   - 開始位置 i では、S[i..e) のうち末尾がテキスト系文書の拡張子 (`.md` / `.markdown` / `.rst` /
#     `.adoc`。大文字小文字を区別しない) で終わるものを、長い順に試す。LF か TAB を含む候補は
#     試さない
#   - 候補の解決: `/` で始まれば絶対 path、`~/` で始まれば先頭の `~/` を `$HOME/` に置き換え、
#     それ以外は `<cwd>/<候補>`。解決した path が `-f` なら一致
#   - 一致したら解決した path を出し、i = e から走査を続ける。一致しなければ i + 1 に進む
#   - `LC_ALL=C` と UTF-8 の locale で同じ結果になる (path 文字が ASCII だけのため)
#
# record_review_path <解決済みの file path>
#   file が属する work tree の記録ファイルに 1 行を追記する。終了コードは 0 (記録しない場合も
#   0。呼び出し側の hook は fail-open)。dir = dirname、base = basename として:
#   - `git -C <dir> rev-parse --is-inside-work-tree` が `true` でなければ記録しない (repo の外・
#     .git の中)
#   - repo 相対 path = `git -C <dir> rev-parse --show-prefix` + base。git-dir =
#     `git -C <dir> rev-parse --absolute-git-dir`
#   - branch = `git -C <dir> symbolic-ref --short -q HEAD`。取れなければ (detached HEAD)
#     記録しない
#   - HEAD = `git -C <dir> rev-parse -q --verify 'HEAD^{commit}'`。取れなければ空文字
#   - repo 相対 path が TAB か LF を含めば記録しない
#   - `review_record_file <git-dir>` に 1 行を追記する
#
# doc_paths_requiring_review <target_cwd> <merge_base>
#   merge_base から HEAD までの diff のうち、review の記録を求める文書の repo 相対 path を
#   NUL 区切りで stdout に出す。終了コードは 0。git が失敗したら非 0 を返す。diff は次の形で
#   取る:
#
#     git -C <target_cwd> -c core.quotePath=false -c diff.relative=false diff --name-status -z \
#       -M100% --diff-filter=AMR --ignore-submodules=none <merge_base> HEAD
#
#   - R (内容が完全に同じ rename): 求めない
#   - A: is_text_document_path を満たせば求める
#   - M: is_text_document_path を満たし、かつ is_version_only_change が 0 でなければ求める
#   - D: diff-filter で除くため対象外
#   - 内容も変えた rename は `-M100%` により D と A に分かれ、新しい path の A として扱う
#
# is_version_only_change <target_cwd> <merge_base> <path>
#   `git -C <target_cwd> cat-file blob <merge_base>:<path>` と `HEAD:<path>` のそれぞれを
#   `sed -E 's/[0-9]+\.[0-9]+\.[0-9]+/X.Y.Z/g'` に通した結果が一致すれば 0 (版数だけの変更)、
#   一致しなければ 1。cat-file が失敗したら 1 (記録を求める側に倒す)。
#
# has_review_record <git_dir> <branch> <base_branch> <merge_base> <path>
#   記録ファイルの行 (b, h, p) のうち、p が path と完全に一致し、かつ「b が branch」または
#   「b が base_branch で h が merge_base」のものがあれば 0 (review 済み)、無ければ 1。
#   記録ファイルが無い・読めない場合も 1。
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

# extract_review_paths <cwd> <args> (契約はファイルヘッダ)
extract_review_paths() {
  return 0
}

# record_review_path <解決済みの file path> (契約はファイルヘッダ)
record_review_path() {
  return 0
}

# doc_paths_requiring_review <target_cwd> <merge_base> (契約はファイルヘッダ)
doc_paths_requiring_review() {
  return 0
}

# is_version_only_change <target_cwd> <merge_base> <path> (契約はファイルヘッダ)
is_version_only_change() {
  return 1
}

# has_review_record <git_dir> <branch> <base_branch> <merge_base> <path> (契約はファイルヘッダ)
has_review_record() {
  return 1
}

# review_record_file <git_dir> (契約はファイルヘッダ)
review_record_file() {
  printf '%s\n' "$1/$REVIEW_RECORD_FILE_NAME"
}
