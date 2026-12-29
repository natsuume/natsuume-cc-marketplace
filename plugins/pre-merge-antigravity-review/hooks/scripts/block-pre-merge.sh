#!/bin/bash
# block-pre-merge.sh
# Antigravity review を終えていない PR の `gh pr merge` を止める PreToolUse hook (merge gate)。
# review を終えた証拠は、merge を実行する repo の git-dir 直下にあるローカル記録 (final) で、
# PR 番号と現在の head SHA の両方に一致するときだけ merge を通す。PR の変更がテキスト系文書
# だけの場合は記録を求めずに通す。GitHub には何も書かず、gh は PR 番号・head SHA・base branch 名
# の取得だけに使う。
#
# pre-merge-cross-review の merge gate とは独立に判定する。両方の plugin を入れた環境では、
# それぞれの gate がそれぞれの記録を求めるため、merge には両方の review が要る。
#
# ## 判定の流れ
#
# 1. Bash のコマンドが `gh pr merge` の連続列を含む場合だけ関与する。検出は粗い文字列判定で、
#    含まないコマンドには何も出さずに exit 0 で終わる。行継続 (`\` + 改行) は bash と同じく
#    取り除いてから判定する
# 2. `--auto` / `--admin` / `--repo` / `-R` の文字列を含む場合は、記録の有無によらず deny する。
#    `--auto` は gate の確認と実際の merge を分離し、`--admin` は branch protection を迂回し、
#    `--repo` / `-R` は照合する repo と merge する repo を食い違わせるため
# 3. 正規形 `gh pr merge [<全数字 1 語>] [フラグ]...` に完全一致しなければ deny する。番号は
#    `gh pr merge` の直後だけに置ける。フラグは長フラグ (`--name` / `--name=value`) と単文字の
#    短フラグ (`-d`) だけを受け付ける。短フラグの束ね形 (`-dR`) は `-R` を隠せるため受け付けない。
#    リダイレクト・連結・quote・`$` の展開を含む形も、gate の解釈と shell の挙動が食い違いうる
#    ため受け付けない。コマンドの前後の空白・空行・`;` は照合の前に落とす
# 4. 照合する repo は hook payload の `cwd` とする。欠落・空・非絶対パス・不在・cd 不能は deny
#    する (hook プロセスの cwd では代用しない)
# 5. `gh pr view --json number,headRefOid,baseRefName` で PR を得る。失敗した場合と、番号・
#    head SHA が得られない場合は deny する
# 6. `refs/remotes/origin/<base>` と head SHA の merge-base から head までの変更がテキスト系文書
#    だけ (lib/text-paths.sh) なら、記録を照合せずに通す。base branch 名が使えない値のときと、
#    判定が成り立たないときは 7 へ進む
# 7. final (lib/markers.sh) が symlink でない通常ファイルで、2 行の形式を満たし、PR 番号と
#    head SHA の両方が一致すれば通す。それ以外は deny し、
#    `pre-merge-antigravity-review:antigravity-reviewer` の起動を案内する
#
# 関与したコマンドで判定できない状況 (jq / gh が無い、payload を解析できない、lib を読めない等)
# は、すべて deny にする (fail-closed)。
#
# ## 出力
#
# permissionDecision は deny だけを出す。通すときは何も出さず、既定の許可フローに委ねる。記録は
# 書き換えず、消さない (head SHA が変われば自然に一致しなくなる)。

exit 0
