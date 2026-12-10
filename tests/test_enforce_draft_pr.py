"""enforce-draft-pr hook (plugins/enforce-draft-pr) の受入テスト。

issue #144 / #143 の spec-first Phase A で固定し、Phase B で実装済みの契約を検証する
regression suite である。テストの期待値は hook の公開契約であり、実装都合で変更しない。

## 対象 hook のプロトコル

- `bash <script>` に stdin で JSON `{"tool_input": {"command": "<bash コマンド文字列>"}}`
  を渡して起動する。
- stdout の契約:
  - 不介入: 空出力、exit 0
  - deny: JSON。`.hookSpecificOutput.permissionDecision == "deny"`、`updatedInput` なし
  - hook は allow を返さず、コマンドを書き換えない (#567)。許可は Claude Code の通常の
    許可フローに任せる
- draft 指定の無い `gh ... pr create` invocation (対象 invocation) が 1 つでもあれば、
  `--draft` を付けて実行し直すよう案内して deny する。理由文は `DRAFT_REQUIRED_MARKER` を
  含む。明示的な非 draft と opaque fallback の deny は従来の理由文を使い、
  `DRAFT_REQUIRED_MARKER` を含まない。draft 指定の無い invocation が同じコマンドにあっても、
  こちらの理由文を優先する。

## 新仕様の契約 (heredoc / 行継続 / 性能)

1. **heredoc 認識**: quote 外で `<<` を検出したら delimiter を読み取り pending キューに
   積む。次の生改行から heredoc 本文モードに入り、delimiter 単独行 (`<<-` は行頭タブ除去後
   に完全一致) が来るまで本文全体を不透明データとして扱う (トークン化・command-start 設定・
   引数スキャンの対象にしない)。同一行に複数 heredoc があれば出現順に本文を消費する。fd
   番号付き `3<<EOF` も heredoc。`<<<` (herestring) は heredoc ではない。unquoted
   delimiter の本文では、行末の連続 backslash が奇数個の行の直後行は terminator と
   判定しない (bash の行継続結合が terminator 判定に先行する)。偶数個なら terminator
   は有効。quote 外で語頭 (command-start または空白直後) の `#` から行末まではコメント
   であり、コメント内の `<<` は heredoc として扱わない。heredoc 本文モードの開始は
   quote 外の生改行に限る。quote 内の改行はデータであり本文モードを開始しない。
   pending 登録後も quote 外の生改行までは宣言行の引数走査を継続する。
2. **対応 delimiter 形式**: `<<WORD` / `<< WORD` / `<<-WORD` / `<<'WORD'` / `<<"WORD"` /
   `<<\\WORD` (WORD は `[A-Za-z0-9_-]+`)。該当しない構文を検出したら opaque fallback: それ
   以降のコマンド文字列を一切解析しない。fallback 発動後は、発動位置 (対象 invocation
   (`gh pr create`) の引数領域内か、別コマンドの領域か) に依らず **常に deny** する。
   fallback 以降は解析不能 (opaque) であり、残余文字列への部分文字列判定による救済は、
   行継続 (`cre\\` + 改行 + `ate`) や quote 分断 (`cre""ate`) といった bash の語結合を
   使う難読化で bypass できるため、解析できない領域が生じた時点で fail-closed に倒す。
   冒頭の粗フィルタ (`*gh*pr*create*`) を通過した入力のみがスキャナに到達するため、
   `gh pr create` 風文字列を全く含まない無関係コマンドがこの deny に到達することはない。
   fallback より前に separator で完結した invocation に draft 指定が無くても、opaque
   fallback の deny が全体に優先する。
   `<<'WORD'` / `<<"WORD"` / `<<\\WORD` はいずれも quoted delimiter であり、本文で
   行継続処理を行わない。
3. **算術式スキップ**: `$((...))` / コマンド位置の `((...))` は対応する `))` まで (内部括弧
   の深度追跡込み) を不透明に取り込み、内部の `<<` (ビットシフト) を heredoc と誤認しない。
4. **行継続のスキャナ内処理**: 解析前の一括削除 (normalize) を廃止し、スキャナが文脈依存で
   処理する。quote 外・double quote 内の `\\<LF>` は行継続 (トークンを連結し、行境界にしな
   い)。single quote 内・quoted heredoc 本文内の `\\<LF>` は literal データ。double quote
   内の行継続はトークン値の解釈にも適用され、`--draft=` 値の falsy 判定は行継続除去後の値で行う。
5. **性能**: 数十 KB の body を持つコマンドは、入力パターン (通常 quoted body / escape
   密集 / 短い行が密集する heredoc / 行継続密集) に依らず 5 秒以内に完了する。

#567 より前は対象 invocation の `create` 直後に ` --draft` を挿入して allow を返していたため、
多くのテストは書き換え後のコマンドを期待値にしていた。書き換えて allow を返すと、同じ
コマンドに連結した処理まで許可の確認なしに実行されうる (scanner の解釈と bash の解釈が
ずれた箇所がそのまま許可のすり抜けになる) ため、対象 invocation の検出だけを残して deny
する契約に変えた。各テストは、対象 invocation を検出できること (deny) を確かめる。

## テストグループ

- グループ R: 既存挙動 regression と redirection 境界
- グループ S: command substitution / backtick / subshell の不介入境界
- グループ H: heredoc 認識・opaque fallback
- グループ A: 算術式と heredoc の識別
- グループ L: 行継続と論理 token 値
- グループ B: 末尾 LF を含む入力
- グループ P: 入力パターン別の性能契約
- グループ T: allow を返さない契約 (#567)
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = (
    ROOT
    / "plugins"
    / "enforce-draft-pr"
    / "hooks"
    / "scripts"
    / "enforce-draft-pr.sh"
)

NL = "\n"
TAB = "\t"
BS = "\\"

# draft 指定の無い invocation を deny するときの理由文に含まれる文字列。
DRAFT_REQUIRED_MARKER = "--draft を付けて実行し直してください"

# 明示的な非 draft の deny の理由文に含まれる文字列 (`--draft` への置き換えの案内)。
NON_DRAFT_REPLACE_MARKER = "`--draft` に置き換えて"

# 後続行の invocation。draft 指定の無い形と、draft 指定を付けた形。
TRAILING_WITHOUT_DRAFT = ':; gh pr create --title "t2" --body "b2"'
TRAILING_WITH_DRAFT = ':; gh pr create --draft --title "t2" --body "b2"'


def run_hook(command: str, timeout: float = 30.0) -> tuple[int, str]:
    """enforce-draft-pr.sh を起動し (returncode, stdout) を返す。"""
    payload = json.dumps({"tool_input": {"command": command}})
    result = subprocess.run(
        ["bash", str(HOOK)],
        input=payload.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    return result.returncode, result.stdout.decode("utf-8")


@unittest.skipUnless(shutil.which("jq"), "hook integration requires jq")
class EnforceDraftPrTest(unittest.TestCase):
    def assert_draft_required(self, command: str) -> None:
        """draft 指定の無い invocation を検出して deny し、--draft を付けた再実行を案内することを確認する。"""
        returncode, stdout = run_hook(command)
        self.assertEqual(returncode, 0, stdout)
        self.assertNotEqual(stdout, "", "deny を期待したが hook は不介入 (空出力) だった")
        payload = json.loads(stdout)
        hook_output = payload["hookSpecificOutput"]
        self.assertEqual(hook_output["permissionDecision"], "deny", stdout)
        self.assertNotIn("updatedInput", hook_output)
        self.assertIn(DRAFT_REQUIRED_MARKER, hook_output["permissionDecisionReason"], stdout)

    def assert_no_intervention(self, command: str) -> None:
        """不介入 (空出力、exit 0) であることを確認する。"""
        returncode, stdout = run_hook(command)
        self.assertEqual(returncode, 0, stdout)
        self.assertEqual(stdout, "")

    def assert_body_and_trailing_line_read_correctly(self, command: str) -> None:
        """heredoc 本文の終わりと始まりの両方を正しく読めることを確認する。

        command は、本文に draft 指定の無い invocation を含み、最後の行が
        TRAILING_WITHOUT_DRAFT であること。そのままの command では、本文の終わりを
        見逃す実装は後続行を本文に含めて不介入になるため、deny を期待して区別する。
        後続行を draft 指定済みにした command では、本文に入らない実装や最初の
        delimiter で本文を抜ける実装は本文の invocation を検出して deny するため、
        不介入を期待して区別する。
        """
        self.assertIn(TRAILING_WITHOUT_DRAFT, command)
        self.assert_draft_required(command)
        self.assert_no_intervention(
            command.replace(TRAILING_WITHOUT_DRAFT, TRAILING_WITH_DRAFT)
        )

    def assert_denied(self, command: str) -> None:
        """明示的な非 draft または opaque fallback の理由で deny することを確認する。

        draft 指定が無いことだけを理由にした deny (DRAFT_REQUIRED_MARKER を含む理由文) は
        失敗とする。falsy な draft 指定を見逃す実装は付け直しを案内するが、案内どおり
        `--draft` を付けても後着の falsy が勝ち、非 draft PR が作られるため。
        """
        returncode, stdout = run_hook(command)
        self.assertEqual(returncode, 0, stdout)
        self.assertNotEqual(stdout, "", "deny を期待したが hook は不介入 (空出力) だった")
        payload = json.loads(stdout)
        hook_output = payload["hookSpecificOutput"]
        self.assertEqual(hook_output["permissionDecision"], "deny", stdout)
        self.assertNotIn("updatedInput", hook_output)
        self.assertNotIn(
            DRAFT_REQUIRED_MARKER, hook_output["permissionDecisionReason"], stdout
        )

    # ------------------------------------------------------------------
    # グループ R: 既存挙動 regression と redirection 境界
    # ------------------------------------------------------------------

    def test_r01_normal_insertion(self) -> None:
        command = 'gh pr create --title "t" --body "b"'
        self.assert_draft_required(command)

    def test_r02_existing_draft_passthrough(self) -> None:
        command = 'gh pr create --draft --title "t" --body "b"'
        self.assert_no_intervention(command)

    def test_r03_short_flag_passthrough(self) -> None:
        command = 'gh pr create -d --title "t" --body "b"'
        self.assert_no_intervention(command)

    def test_r04_explicit_non_draft_denied(self) -> None:
        command = 'gh pr create --draft=false --title "t" --body "b"'
        self.assert_denied(command)

    def test_r05_quoted_falsy_value_denied(self) -> None:
        command = 'gh pr create --draft="false" --title "t" --body "b"'
        self.assert_denied(command)

    def test_r06_multiple_invocations_each_inserted(self) -> None:
        command = (
            'gh pr create --title "a" --body "b"; '
            'gh pr create --title "c" --body "d"'
        )
        self.assert_draft_required(command)

    def test_r07_quoted_body_contains_gh_pr_create_not_intervened(self) -> None:
        command = (
            'gh pr create --title "t" '
            '--body "see: gh pr create --draft=false example"'
        )
        self.assert_draft_required(command)

    def test_r08_env_prefix(self) -> None:
        command = 'GH_TOKEN=x gh pr create --title "t" --body "b"'
        self.assert_draft_required(command)

    def test_r09_global_repo_option(self) -> None:
        command = 'gh -R owner/repo pr create --title "t" --body "b"'
        self.assert_draft_required(command)

    def test_r10_cd_chain(self) -> None:
        command = 'cd repo && gh pr create --title "t" --body "b"'
        self.assert_draft_required(command)

    def test_r11_non_target_command(self) -> None:
        command = "echo hello"
        self.assert_no_intervention(command)

    def test_r12_pipe_right_hand_side(self) -> None:
        command = 'cat notes.md | gh pr create --title "t" --body-file -'
        self.assert_draft_required(command)

    def test_r13_leading_comment_line(self) -> None:
        command = "# prepare" + NL + 'gh pr create --title "t" --body "b"'
        self.assert_draft_required(command)

    def test_r14_draft_state_reset_between_invocations(self) -> None:
        # truthy 状態を invocation 間でリセットしない誤実装は 2 個目を draft 指定
        # ありと誤認して不介入になり、非 draft PR が作られるため fail する。
        command = (
            'gh pr create --draft --title "a" --body "b"; '
            'gh pr create --title "c" --body "d"'
        )
        self.assert_draft_required(command)

    def test_r15_flag_shaped_value_not_treated_as_flag(self) -> None:
        # 値取りオプションの値は flag 判定から除外される。値を flag と誤認する
        # 実装は「draft 指定あり」として不介入になり、非 draft PR が作られる
        # ため fail する。
        command = 'gh pr create --title --draft --body "b"'
        self.assert_draft_required(command)

    def test_r16_falsy_after_truthy_denied(self) -> None:
        # falsy は truthy より優先して deny する (出現順に依らない)。truthy を
        # 見た時点で flag 追跡を打ち切る実装は後着の --draft=false を見逃して
        # 素通しし、実行時に gh が後着 falsy を優先して非 draft PR が作られる
        # ため fail する。
        command = 'gh pr create --draft --draft=false --title "t" --body "b"'
        self.assert_denied(command)

    def test_r17_redirection_target_not_treated_as_draft_flag(self) -> None:
        # redirection target は gh の引数ではない。`--draft` という名前の出力先を
        # draft flag と誤認すると不介入になり、非 draft PR が作られる。
        for redirection in (">--draft", "> --draft", "2>--draft", "2> --draft"):
            with self.subTest(redirection=redirection):
                command = f'gh pr create --title "t" --body "b" {redirection}'
                self.assert_draft_required(command)

    def test_r18_draft_false_after_compound_redirection_denied(self) -> None:
        # `>&` / `&>` を command separator と誤認すると、その後の falsy flag が
        # 別 command 扱いになって引数走査から外れ、非 draft PR の bypass になる。
        for redirection in ("2>&1", "&>/tmp/pr.log", "&>>/tmp/pr.log"):
            with self.subTest(redirection=redirection):
                command = (
                    f'gh pr create --title "t" --body "b" {redirection} '
                    "--draft=false"
                )
                self.assert_denied(command)

    def test_r19_interspersed_redirections_do_not_hide_invocation(self) -> None:
        commands = (
            "gh >pr.log pr create --title t --body b",
            "gh pr >pr.log create --title t --body b",
            "gh 2>pr.log pr create --title t --body b",
            ">pr.log gh pr create --title t --body b",
        )
        for command in commands:
            with self.subTest(command=command):
                self.assert_draft_required(command)

    def test_r20_redirection_not_consumed_as_option_value(self) -> None:
        # shell は redirect と target を argv から除くため、`--draft*` は title の値。
        # draft 指定は無いので、付け直しを案内して deny しなければならない。
        for title_value in ("--draft", "--draft=false"):
            with self.subTest(title_value=title_value):
                command = f"gh pr create --title >pr.log {title_value} --body b"
                self.assert_draft_required(command)

    def test_r21_process_substitution_redirection_keeps_argument_scan(self) -> None:
        command = "gh pr create < <(printf body) --draft=false --title t"
        self.assert_denied(command)

        command = "gh pr create --body-file <(printf body) --title t"
        self.assert_draft_required(command)

    def test_r22_repo_option_value_skips_interspersed_redirection(self) -> None:
        commands = (
            "gh -R >pr.log owner/repo pr create --title t",
            "gh pr -R >pr.log owner/repo create --title t",
        )
        for command in commands:
            with self.subTest(command=command):
                self.assert_draft_required(command)

    # ------------------------------------------------------------------
    # グループ S: command substitution / backtick / subshell の不介入境界
    # ------------------------------------------------------------------

    def test_s01_command_substitution_with_semicolon_is_not_intervened(self) -> None:
        command = 'NOTES=$(echo hi; gh pr create --title t --body b)'
        self.assert_no_intervention(command)

    def test_s02_command_substitution_with_and_chain_is_not_intervened(self) -> None:
        command = (
            'PR_URL=$(cd worktree && gh pr create --title t --body b) '
            '&& printf "%s\\n" "$PR_URL"'
        )
        self.assert_no_intervention(command)

    def test_s03_backtick_with_separator_is_not_intervened(self) -> None:
        command = 'PR_URL=`echo hi; gh pr create --title t --body b`'
        self.assert_no_intervention(command)

    def test_s04_subshell_with_separator_is_not_intervened(self) -> None:
        command = '(echo hi; gh pr create --title t --body b)'
        self.assert_no_intervention(command)

    def test_s05_only_top_level_after_command_substitution_is_rewritten(self) -> None:
        command = (
            'NOTES=$(echo hi; gh pr create --title inner --body b); '
            'gh pr create --title outer --body b'
        )
        self.assert_draft_required(command)

    def test_s06_only_top_level_after_backtick_is_rewritten(self) -> None:
        command = (
            'NOTES=`echo hi; gh pr create --title inner --body b`; '
            'gh pr create --title outer --body b'
        )
        self.assert_draft_required(command)

    def test_s07_only_top_level_after_subshell_is_rewritten(self) -> None:
        command = (
            '(echo hi; gh pr create --title inner --body b); '
            'gh pr create --title outer --body b'
        )
        self.assert_draft_required(command)

    def test_s08_nested_quotes_and_parens_stay_inside_substitution(self) -> None:
        command = (
            'NOTES=$(printf "%s" "$(printf \')\')"; '
            'gh pr create --title inner --body b)'
        )
        self.assert_no_intervention(command)

    def test_s09_substitution_in_env_prefix_keeps_top_level_detection(self) -> None:
        command = (
            'TOKEN=$(printf x; echo y) '
            'gh pr create --title outer --body b'
        )
        self.assert_draft_required(command)

    def test_s10_substitution_in_env_prefix_keeps_top_level_falsy_deny(self) -> None:
        command = (
            'TOKEN=$(printf x; echo y) '
            'gh pr create --draft=false --title outer --body b'
        )
        self.assert_denied(command)

    def test_s11_heredoc_paren_inside_substitution_stays_opaque(self) -> None:
        command = (
            "NOTES=$(cat <<'EOF'"
            + NL
            + ")"
            + NL
            + "EOF"
            + NL
            + "echo hi; gh pr create --title inner --body b); "
            + "gh pr create --title outer --body b"
        )
        self.assert_draft_required(command)

    def test_s12_parameter_expansion_open_paren_does_not_hide_top_level(self) -> None:
        command = (
            'NOTES=$(printf %s ${v:-(}); '
            'gh pr create --title outer --body b'
        )
        self.assert_draft_required(command)

    def test_s13_parameter_expansion_close_paren_does_not_expose_inner(self) -> None:
        command = (
            'NOTES=$(printf %s ${v:-)}; '
            'gh pr create --title inner --body b); '
            'gh pr create --title outer --body b'
        )
        self.assert_draft_required(command)

    def test_s14_arithmetic_shift_inside_env_substitution_keeps_gate(self) -> None:
        command = (
            'TOKEN=$(echo $((1<<2+1))) '
            'gh pr create --title outer --body b'
        )
        self.assert_draft_required(command)

    def test_s15_process_substitution_comment_paren_keeps_top_level(self) -> None:
        command = (
            "cat <(printf x # ( comment"
            + NL
            + "); gh pr create --title outer --body b"
        )
        self.assert_draft_required(command)

    def test_s16_process_substitution_comment_close_paren_stays_opaque(self) -> None:
        command = (
            "cat <(printf x # ) ; gh pr create --title inner --body b"
            + NL
            + "); gh pr create --title outer --body b"
        )
        self.assert_draft_required(command)

    def test_s17_process_substitution_heredoc_paren_keeps_top_level(self) -> None:
        command = (
            "cat <(cat <<EOF"
            + NL
            + "("
            + NL
            + "EOF"
            + NL
            + "); gh pr create --title outer --body b"
        )
        self.assert_draft_required(command)

    def test_s18_quoted_env_substitution_keeps_top_level_gate(self) -> None:
        command = (
            'TOKEN="$(printf "%s" "x y")" '
            'gh pr create --title outer --body b'
        )
        self.assert_draft_required(command)

    def test_s19_quoted_env_substitution_keeps_inner_opaque(self) -> None:
        command = (
            'TOKEN="$(echo x; gh pr create --title inner --body b)" '
            'gh pr create --title outer --body b'
        )
        self.assert_draft_required(command)

    def test_s20_quoted_env_line_continuation_keeps_substitution_scope(self) -> None:
        command = (
            'TOKEN="prefix'
            + BS
            + NL
            + '$(printf "%s" "x y")" '
            + 'gh pr create --title outer --body b'
        )
        self.assert_draft_required(command)

    # ------------------------------------------------------------------
    # グループ H: heredoc 認識・opaque fallback
    # ------------------------------------------------------------------

    def test_h01_heredoc_body_separators_not_intervened(self) -> None:
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        separators = (";", " &&", " ||", " |", " &")
        for separator in separators:
            with self.subTest(separator=separator):
                body_line = (
                    "Run tests first"
                    + separator
                    + " gh pr create --title x --body y is the old way"
                )
                command = (
                    'gh pr create --draft --title "t" --body-file - <<EOF'
                    + NL
                    + body_line
                    + NL
                    + "EOF"
                )
                self.assert_no_intervention(command)

    def test_h01b_heredoc_body_parenthesis_not_intervened(self) -> None:
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<EOF'
            + NL
            + "see (gh pr create --title x --body y) usage"
            + NL
            + "EOF"
        )
        self.assert_no_intervention(command)

    def test_h02_heredoc_body_draft_false_not_denied(self) -> None:
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<EOF'
            + NL
            + "note; gh pr create --draft=false was the old way"
            + NL
            + "EOF"
        )
        self.assert_no_intervention(command)

    def test_h03a_single_quoted_delimiter(self) -> None:
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            "gh pr create --draft --title \"t\" --body-file - <<'EOF'"
            + NL
            + "Run tests first; gh pr create --title x --body y is the old way"
            + NL
            + "EOF"
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_body_and_trailing_line_read_correctly(command)

    def test_h03b_double_quoted_delimiter(self) -> None:
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<"EOF"'
            + NL
            + "Run tests first; gh pr create --title x --body y is the old way"
            + NL
            + "EOF"
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_body_and_trailing_line_read_correctly(command)

    def test_h03c_backslash_escaped_delimiter(self) -> None:
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<\\EOF'
            + NL
            + "Run tests first; gh pr create --title x --body y is the old way"
            + NL
            + "EOF"
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_body_and_trailing_line_read_correctly(command)

    def test_h03d_space_separated_delimiter(self) -> None:
        # `<< EOF` を解析できない実装は opaque fallback で deny し、本文を誤読する実装は
        # 本文の invocation に draft 指定が無いと判定して deny する。実在の invocation は
        # どれも draft 指定済みなので、正しい実装は不介入。
        command = (
            'gh pr create --draft --title "t" --body-file - << EOF'
            + NL
            + "Run tests first; gh pr create --title x --body y is the old way"
            + NL
            + "EOF"
            + NL
            + ':; gh pr create --draft --title "t2" --body "b2"'
        )
        self.assert_no_intervention(command)

    def test_h04_dash_heredoc_strips_leading_tabs(self) -> None:
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<-EOF'
            + NL
            + TAB
            + "body; gh pr create fake"
            + NL
            + TAB
            + "EOF"
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_body_and_trailing_line_read_correctly(command)

    def test_h05_multiple_heredocs_same_line(self) -> None:
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            'cat <<A <<B; gh pr create --draft --title "t" --body "b"'
            + NL
            + "B"
            + NL
            + "bodyA; gh pr create fakeA"
            + NL
            + "A"
            + NL
            + "bodyB; gh pr create fakeB"
            + NL
            + "B"
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_body_and_trailing_line_read_correctly(command)

    def test_h06_fd_numbered_heredoc(self) -> None:
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        command = (
            'exec 3<<EOF; gh pr create --draft --title "t" --body "b"'
            + NL
            + "fd body; gh pr create fake"
            + NL
            + "EOF"
        )
        self.assert_no_intervention(command)

    def test_h07_heredoc_followed_by_pipe_same_line(self) -> None:
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        command = (
            'cat <<EOF | gh pr create --draft --title "t" --body-file -'
            + NL
            + "body text; gh pr create fake"
            + NL
            + "EOF"
        )
        self.assert_no_intervention(command)

    def test_h08_unterminated_heredoc(self) -> None:
        # 未終端の heredoc は入力末尾まで本文として消費する。
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<EOF'
            + NL
            + "unterminated body; gh pr create fake"
        )
        self.assert_no_intervention(command)

    def test_h09_herestring_not_misdetected_as_heredoc(self) -> None:
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            'grep x <<<"data here"; gh pr create --draft --title "t" --body "b"'
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_draft_required(command)

    def test_h10a_opaque_fallback_other_region_denied(self) -> None:
        # opaque fallback は宣言以降全域で解析を停止する。新契約では発動位置
        # (対象 invocation の引数領域内か、別コマンドの領域か) に依らず常に
        # deny する。この invocation は fallback を起こす `cat` と別 command
        # (`;` 区切り) であり、`cat <<E"OF"` より後ろの opaque 領域内にある
        # (= 旧契約なら不介入だった) が、opaque 領域内には検出不能な
        # invocation が隠れうるため fail-closed で deny する。旧契約はここが
        # 不介入となり、bash 実行時には opaque 領域内の後続コマンドがそのまま
        # 実行される bypass の穴だった (H28 参照)。宣言行のみ抑制する誤実装、
        # EOF 後に解析を再開する誤実装、delimiter の prefix 一致 (本文先頭の
        # `E` 単独行) で本文モードを早期に抜ける誤実装は、本文の fake や後続行
        # の invocation に draft 指定が無いことだけを理由に deny するため fail
        # する。
        command = (
            'cat <<E"OF"; gh pr create --title "t" --body "b"'
            + NL
            + "E"
            + NL
            + "body; gh pr create fake"
            + NL
            + "EOF"
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_denied(command)

    def test_h10b_opaque_fallback_confirmed_tokens_judged(self) -> None:
        # opaque fallback は `<<E"OF"` 以降を一切解析しない。この invocation
        # (宣言行の `gh pr create`) 自身の draft 状態は fallback 発動時点で
        # 未確定 (宣言行に `--draft` も `--draft=false` も無い) であり、新契約
        # (未確定 → deny) により deny する。fallback を無視して draft 指定が
        # 無いことだけを理由に deny する実装は、宣言行残余に隠れた
        # `--draft=false` による bypass (H20) を防げず fail する。
        command = (
            'gh pr create --title "t" --body-file - <<E"OF"'
            + NL
            + "body; gh pr create fake"
            + NL
            + "EOF"
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_denied(command)

    def test_h11_near_miss_terminator_lines_do_not_end_heredoc_body(
        self,
    ) -> None:
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        near_miss_lines = ("EOF ", " EOF", "EOFX")
        for near_miss in near_miss_lines:
            with self.subTest(near_miss=near_miss):
                command = (
                    'gh pr create --draft --title "t" --body-file - <<EOF'
                    + NL
                    + near_miss
                    + NL
                    + "note; gh pr create fake"
                    + NL
                    + "EOF"
                )
                self.assert_no_intervention(command)

    def test_h12_dash_heredoc_strips_only_tabs_not_spaces(self) -> None:
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<-EOF'
            + NL
            + " EOF"
            + NL
            + "note; gh pr create fake"
            + NL
            + TAB
            + "EOF"
        )
        self.assert_no_intervention(command)

    def test_h13_heredoc_body_line_starting_with_invocation(self) -> None:
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<EOF'
            + NL
            + "gh pr create --title x --body y"
            + NL
            + "EOF"
        )
        self.assert_no_intervention(command)

    def test_h14_quoted_literal_double_less_not_heredoc(self) -> None:
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        commands = (
            "echo 'a << b'; gh pr create --draft --title \"t\" --body \"b\""
            + NL
            + ':; gh pr create --title "t2" --body "b2"',
            'echo "shift << here"; gh pr create --draft --title "t" --body "b"'
            + NL
            + ':; gh pr create --title "t2" --body "b2"',
        )
        for command in commands:
            with self.subTest(command=command):
                self.assert_draft_required(command)

    def test_h15_opaque_fallback_with_prior_draft_false_denied(self) -> None:
        # opaque fallback でも fallback 前に確定したトークンの falsy 判定は
        # 生きる。fallback 時に確定済みトークンの判定を省く実装は非 draft PR
        # を素通しする (enforce 迂回)。H10b の deny 版 witness。
        command = (
            'gh pr create --draft=false --title "t" --body-file - <<E"OF"'
            + NL
            + "body"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h16_plain_heredoc_tab_indented_terminator_not_end(self) -> None:
        # H12 の対になる negative control。ダッシュ形式 (`<<-`) 専用のタブ除去を全形式に
        # 適用する誤実装は本文の invocation を検出して deny する。
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<EOF'
            + NL
            + TAB
            + "EOF"
            + NL
            + "note; gh pr create fake"
            + NL
            + "EOF"
        )
        self.assert_no_intervention(command)

    def test_h17_mixed_mode_heredocs_per_entry_state(self) -> None:
        # 全 entry に単一 mode を共有する誤実装 (例: 全部 quoted 扱い / 全部タブ除去
        # なし) では B の終端を誤る。quoted delimiter A は行継続を処理しないため
        # `linecont\` の直後の `A` 行は terminator として有効。
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            "cat <<'A' <<-B; gh pr create --draft --title \"t\" --body \"b\""
            + NL
            + "bodyA; gh pr create fakeA"
            + NL
            + "linecont"
            + BS
            + NL
            + "A"
            + NL
            + TAB
            + "bodyB; gh pr create fakeB"
            + NL
            + TAB
            + "B"
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_body_and_trailing_line_read_correctly(command)

    def test_h18_delimiter_with_digit_and_underscore(self) -> None:
        # 契約の文字クラスは [A-Za-z0-9_-]+ で先頭位置の制限は無い。先頭を英字や識別子
        # 開始文字に限定する誤実装は opaque fallback で deny する。
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        delimiters = ("EOF_1", "1EOF", "_EOF")
        for delimiter in delimiters:
            with self.subTest(delimiter=delimiter):
                command = (
                    'gh pr create --draft --title "t" --body-file - <<'
                    + delimiter
                    + NL
                    + "body; gh pr create fake"
                    + NL
                    + delimiter
                )
                self.assert_no_intervention(command)

    def test_h19_opaque_fallback_suppresses_flag_scan(self) -> None:
        # 宣言行残余の `--draft` (truthy) は opaque 領域内で hook から不可視。
        # fallback 後も宣言行のスキャンを継続する誤実装は宣言行上の truthy
        # `--draft` を見て素通しするため fail する (正実装は不可視 → 未確定
        # → deny)。物理行境界を尊重しつつ宣言行だけスキャン継続する誤実装
        # との識別のため、truthy は次行ではなく宣言行上に置く。
        command = (
            'gh pr create --title "t" --body-file - <<E"OF" --draft'
            + NL
            + "body"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h20_declaration_tail_draft_false_after_fallback_denied(
        self,
    ) -> None:
        # bypass 経路の直接 witness: 宣言行残余の `--draft=false` は opaque
        # 領域内で hook から不可視だが gh の実引数としては有効なため、
        # fallback 前のトークンだけを見て `--draft` の付け直しを案内すると、
        # 案内どおりに付けても後着の false が勝ち非 draft PR が作られてしまう。
        # 未確定として deny することでこの bypass を塞ぐ。
        command = (
            'gh pr create --title "t" --body-file - <<E"OF" --draft=false'
            + NL
            + "body"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h21_confirmed_truthy_before_fallback_denied(self) -> None:
        # 第 8 巡での訂正: fallback 前に truthy (--draft) が確定していても、
        # 不可視の宣言行残余 (opaque 領域) に conflicting な後着 --draft=false
        # が隠れうるため、確認済み truthy も信頼できない。fallback が対象
        # invocation の引数領域内で発動した以上、draft 指定の確定状態に関係
        # なく常に deny する。
        command = (
            'gh pr create --draft --title "t" --body-file - <<E"OF"'
            + NL
            + "body"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h23_truthy_then_declaration_tail_falsy_denied(self) -> None:
        # 第 8 巡指摘の迂回経路 (truthy 素通し + 宣言行残余の後着 falsy) の
        # 直接 witness。truthy `--draft` 確認後に opaque 領域へ入り、宣言行
        # 残余に `--draft=false` が隠れている。素通しする実装は gh が後着
        # falsy を優先し非 draft PR を作ってしまう bypass を再現できず fail
        # する。
        command = (
            'gh pr create --draft --title "t" --body-file - <<E"OF" --draft=false'
            + NL
            + "body"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h22_completed_invocation_before_fallback_denied(
        self,
    ) -> None:
        # fallback より前に separator (`;`) で完結した invocation があっても、
        # opaque fallback の deny が全体に優先する。fallback 発動位置に
        # 依らず常に deny する契約 (H10a と対) の直接 witness。
        command = (
            'gh pr create --title "t" --body "b"; cat <<E"OF"'
            + NL
            + "body; gh pr create fake"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h24_supported_heredoc_declaration_tail_falsy_denied(self) -> None:
        # supported delimiter では宣言行の後続 flag はスキャナから可視であり
        # falsy 判定が働く (宣言行スキャンを heredoc 演算子で打ち切る誤実装は
        # falsy を見逃して `--draft` の付け直しを案内し、案内どおりに付けても
        # 実行時に後着 falsy が勝つ bypass になる)。
        command = (
            'gh pr create --title "t" --body-file - <<EOF --draft=false'
            + NL
            + "body"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h25_missing_draft_then_unsafe_fallback_denies_whole_command(
        self,
    ) -> None:
        # 後続 invocation の引数領域内で fallback が起きたら、先行 invocation
        # の draft 指定の有無に依らず opaque fallback の理由で deny する。1 個目
        # の判定だけで返して 2 個目の unsafe を無視する誤実装は fail する (H22
        # と同じく、fallback がどの位置で発動しても deny が全体に優先する契約の
        # 別 witness)。
        command = (
            'gh pr create --title "a" --body "b"; '
            'gh pr create --title "c" --body-file - <<E"OF"'
            + NL
            + "body"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h26_heredoc_marker_in_comment_ignored(self) -> None:
        # コメント内の <<EOF を heredoc 登録する誤実装は 2 行目を本文扱いする。
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body "b" # see <<EOF usage'
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_draft_required(command)

    def test_h27_quoted_newline_after_pending_heredoc_not_body_start(
        self,
    ) -> None:
        # heredoc pending 登録後も、quote 外の生改行までは宣言行の引数走査が
        # 継続する。quote 内改行を本文モード開始と誤認する実装は falsy を
        # 本文扱いして見逃し、draft 指定が無いことだけを理由に deny して fail
        # する (H24 と L10 の合成 witness)。
        command = (
            'gh pr create --body-file - <<EOF --title "multi'
            + NL
            + 'line" --draft=false'
            + NL
            + "body"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h28_falsy_invocation_after_foreign_fallback_denied(self) -> None:
        # security P1 の再現 witness。旧 2 分岐契約 (fallback が別コマンド
        # (`cat`) の領域で発動 → 不介入) では、この invocation は不介入と
        # なる。しかし bash 実行時には `<<E"OF"` は delimiter `EOF` として
        # 解釈され、後続の明示的 falsy invocation (`gh pr create
        # --draft=false ...`) がそのまま実行されてしまう bypass になっていた
        # (旧実装 master では deny)。新契約はこれを opaque fallback 発動時の
        # 常時 deny で塞ぐ。
        command = (
            'cat <<E"OF"; gh pr create --draft=false --title t --body b'
            + NL
            + "body"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h29_keyword_split_in_opaque_region_still_denied(self) -> None:
        # 難読化耐性の witness。opaque 領域の残余文字列への部分文字列判定で
        # deny を決める誤実装は、`cre\` + 改行 + `ate` という bash の行継続
        # による keyword 分断 (bash は行継続を除去して `gh pr create
        # --draft=false` を実行する) を素通しして fail する。粗フィルタは
        # 先頭の `: 'gh pr create'` (quoted literal) で通過するため、この
        # コマンドはそもそもスキャナに到達する。
        command = (
            ": 'gh pr create'; cat <<E\"OF\"; gh pr cre\\"
            + NL
            + "ate --draft=false --title t --body b"
            + NL
            + "EOF"
        )
        self.assert_denied(command)

    def test_h30_hyphenated_literal_delimiter_supported(self) -> None:
        body = "Run gh pr create only as an example"
        command = (
            "gh pr create --body-file - <<'PR-BODY'"
            + NL
            + body
            + NL
            + "PR-BODY"
        )
        self.assert_draft_required(command)

    def test_h31_foreign_hyphenated_heredoc_not_denied(self) -> None:
        # 粗フィルタを通る文字列が本文にあっても、literal delimiter を認識して
        # 本文を不透明化できる非対象コマンドはブロックしない。
        command = (
            "python3 - <<'PY-CODE'"
            + NL
            + "print('gh pr create')"
            + NL
            + "PY-CODE"
        )
        self.assert_no_intervention(command)

    # ------------------------------------------------------------------
    # グループ A: 算術式と heredoc の識別
    # ------------------------------------------------------------------

    def test_a01_dollar_double_paren_arithmetic(self) -> None:
        # 算術式の `<<` を heredoc と誤認すると 2 行目が本文扱いになる。
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            's=$((x << 1)); gh pr create --draft --title "t" --body "b"'
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_draft_required(command)

    def test_a02_command_position_double_paren_arithmetic(self) -> None:
        # `<< 2` を heredoc delimiter `2` として誤登録する実装では 2 行目が本文扱いになる。
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            '(( n << 2 )); gh pr create --draft --title "t" --body "b"'
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_draft_required(command)

    def test_a03_nested_parens_inside_arithmetic(self) -> None:
        # 最初の `))` で算術式を終了する深度非追跡実装では、残る `<< 1 ))` の `<< 1` を
        # heredoc delimiter `1` として誤登録し、2 行目が本文扱いになる。
        # 式は bash 実測で valid ($(( ((a+b)) << 1 )) は a=1, b=2 で 6)。
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            'v=$(( ((a+b)) << 1 )); gh pr create --draft --title "t" --body "b"'
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_draft_required(command)

    def test_a04_arithmetic_heredoc_composite_trailing_invocation(
        self,
    ) -> None:
        # 算術式内の `<< 1` を heredoc delimiter `1` として誤登録する実装では、pending
        # キューが `[1, EOF]` のまま崩れ、実終端 `EOF` 行で本文モードが解除されない。
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            'v=$(( (a+b) << 1 )); gh pr create --draft --title "t" --body-file - <<EOF'
            + NL
            + "body; gh pr create fake"
            + NL
            + "EOF"
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_body_and_trailing_line_read_correctly(command)

    # ------------------------------------------------------------------
    # グループ L: 行継続と論理 token 値
    # ------------------------------------------------------------------

    def test_l01_token_boundary_line_continuation_detected(self) -> None:
        # `pr` の直後に空白を置いた「トークン間」の行継続。bash はこれを
        # `gh pr create` と等価に扱う (空白なしの `pr\<LF>create` は `prcreate`
        # に連結されるため invocation にならず、このテストの対象外)。
        command = "gh pr " + BS + NL + 'create --title "t" --body "b"'
        self.assert_draft_required(command)

    def test_l02_single_quote_backslash_newline_literal_detected(self) -> None:
        command = (
            'gh pr create --title "t" --body \'keep '
            + BS
            + NL
            + " literal'"
        )
        self.assert_draft_required(command)

    def test_l03_double_quote_backslash_newline_detected(self) -> None:
        command = (
            'gh pr create --title "t" --body "wrapped ' + BS + NL + 'line"'
        )
        self.assert_draft_required(command)

    def test_l04_quoted_heredoc_body_backslash_newline_detected(self) -> None:
        command = (
            "gh pr create --title \"t\" --body-file - <<'EOF'"
            + NL
            + "line with "
            + BS
            + NL
            + "continuation"
            + NL
            + "EOF"
        )
        self.assert_draft_required(command)

    def test_l05_unquoted_heredoc_odd_backslash_defers_terminator(
        self,
    ) -> None:
        # 奇数個の行末 backslash の直後行を terminator とする誤実装は本文を誤読する。
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<EOF'
            + NL
            + "line1"
            + BS
            + NL
            + "EOF"
            + NL
            + "still body; gh pr create fake"
            + NL
            + "EOF"
        )
        self.assert_no_intervention(command)

    def test_l06_quoted_heredoc_backslash_line_terminator_still_ends(
        self,
    ) -> None:
        # quoted delimiter は行継続を処理しないため、`line1\` の直後の `EOF` で本文が終わる。
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        declarations = ("<<'EOF'", '<<"EOF"', "<<" + BS + "EOF")
        for declaration in declarations:
            with self.subTest(declaration=declaration):
                command = (
                    'gh pr create --draft --title "t" --body-file - '
                    + declaration
                    + NL
                    + "line1"
                    + BS
                    + NL
                    + "EOF"
                    + NL
                    + ':; gh pr create --title "t2" --body "b2"'
                )
                self.assert_draft_required(command)

    def test_l07_unquoted_heredoc_even_backslash_terminator_ends(
        self,
    ) -> None:
        # 偶数個の行末 backslash の直後行は terminator として有効。
        # 1 つ目の invocation は draft 指定済みで、後続行の invocation だけ draft 指定が
        # 無い。本文や式の終わりを見逃す実装は後続行を見失い不介入になるため、正しい
        # 実装 (deny) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<EOF'
            + NL
            + "line1"
            + BS
            + BS
            + NL
            + "EOF"
            + NL
            + ':; gh pr create --title "t2" --body "b2"'
        )
        self.assert_draft_required(command)

    def test_l08_line_continuation_in_heredoc_declaration(self) -> None:
        # bash 実測 (5.2.21): 行継続で結合された論理行上の `EOF` トークンは terminator
        # ではなくコマンド引数となり、本文は論理行終端 (実改行) から始まる。エスケープ
        # 改行を本文モード開始と誤認する実装は 2 行目 `EOF` を terminator と誤認する。
        # 実在の invocation は draft 指定済み。本文を誤読する実装は本文の invocation に
        # draft 指定が無いと判定して deny するため、正しい実装 (不介入) と区別できる。
        command = (
            'gh pr create --draft --title "t" --body-file - <<EOF '
            + BS
            + NL
            + "EOF"
            + NL
            + "still body; gh pr create fake"
            + NL
            + "EOF"
        )
        self.assert_no_intervention(command)

    def test_l09_double_quoted_continuation_in_draft_value_denied(
        self,
    ) -> None:
        # 修正前実装でも pass していたが、normalize 廃止後の新スキャナが dq 内
        # 行継続をトークン値の解釈で除去し、falsy 判定を維持する退行防止テスト。
        command = (
            'gh pr create --draft="fal' + BS + NL + 'se" --title "t" --body "b"'
        )
        self.assert_denied(command)

    def test_l10_single_quote_newline_then_draft_false_denied(self) -> None:
        # single quote 内の生改行を物理行境界 (TNL) と誤解釈すると引数走査が
        # 停止し、後続の --draft=false を見逃して deny 漏れになる (enforce
        # 迂回)。その経路の固定。
        command = (
            "gh pr create --title \"t\" --body 'multi"
            + NL
            + "line' --draft=false"
        )
        self.assert_denied(command)

    def test_l11_unquoted_continuation_in_draft_value_denied(self) -> None:
        # quote 外の行継続はトークン連結され、falsy 判定は連結後の値
        # (--draft=false) で行う (L09 の quote 外対称ケース)。
        command = (
            "gh pr create --draft=fal" + BS + NL + 'se --title "t" --body "b"'
        )
        self.assert_denied(command)

    def test_l12_double_quote_fast_path_escape_guards(self) -> None:
        # 行継続密集 fast path は、最初の quote が escaped quote の場合と連続
        # backslash を含む場合に通常 scanner へ戻り、quote 境界を誤認しない。
        bodies = (
            "before " + BS + '"quoted' + BS + NL + "gh pr create --draft=false",
            "before " + BS + BS + NL + "gh pr create --draft=false",
        )
        for body in bodies:
            with self.subTest(body=body):
                command = 'gh pr create --body "' + body + '"'
                self.assert_draft_required(command)

    # ------------------------------------------------------------------
    # グループ B: 末尾 LF を含む入力
    # ------------------------------------------------------------------

    def test_b01_trailing_newline_detected(self) -> None:
        # #567 より前は、書き換え後のコマンドが末尾 LF を保つことを確かめていた。
        # 現在は、末尾 LF があっても対象 invocation を検出することを確かめる。
        command = 'gh pr create --title "t" --body "b"' + NL
        self.assert_draft_required(command)

    def test_b02_multiple_trailing_newlines_detected(self) -> None:
        command = 'gh pr create --title "t" --body "b"' + NL + NL
        self.assert_draft_required(command)

    # ------------------------------------------------------------------
    # グループ T: allow を返さない契約 (#567)
    # ------------------------------------------------------------------

    def test_t01_chained_and_substituted_commands_are_denied_not_allowed(self) -> None:
        # 書き換えて allow を返すと、連結した処理やコマンド置換まで許可の確認なしに
        # 実行されうる。draft 指定の無い invocation を含むコマンドは、形に依らず deny する。
        commands = (
            'gh pr create --title "t" --body "b" && echo done',
            'gh pr create --title "t" --body "$(echo x)"',
            "gh pr create --title t --body b <" + BS + NL + "<<'EOF'" + NL + "echo EXTRA" + NL + "EOF",
            "cd repo && gh pr create --title t --body b",
        )
        for command in commands:
            with self.subTest(command=command):
                self.assert_draft_required(command)

    def test_t02_draft_specified_command_is_not_intervened(self) -> None:
        # draft 指定済みのコマンドは、連結形式でも不介入のまま (通常の許可フローに委ねる)。
        commands = (
            'gh pr create --draft --title "t" --body "b" && echo done',
            'gh pr create -d --title "t" --body "$(echo x)"',
        )
        for command in commands:
            with self.subTest(command=command):
                self.assert_no_intervention(command)

    def test_t04_explicit_non_draft_reason_suggests_replacing_with_draft(self) -> None:
        # `--draft=false` を外すよう案内すると、案内どおりに外したコマンドは draft 指定が
        # 無いため再び deny される。`--draft` への置き換えを案内する。
        returncode, stdout = run_hook('gh pr create --draft=false --title "t" --body "b"')
        self.assertEqual(returncode, 0, stdout)
        reason = json.loads(stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn(NON_DRAFT_REPLACE_MARKER, reason)
        self.assert_no_intervention('gh pr create --draft --title "t" --body "b"')

    def test_t03_explicit_non_draft_keeps_its_deny_reason(self) -> None:
        # 明示的な非 draft は、draft 付け直しの案内ではなく従来の理由で deny する。
        commands = (
            'gh pr create --draft=false --title "t" --body "b"',
            'gh pr create --title "t" --body "b"; gh pr create --draft=false --title "t2" --body "b2"',
        )
        for command in commands:
            with self.subTest(command=command):
                self.assert_denied(command)

    # ------------------------------------------------------------------
    # グループ P: 入力パターン別の性能契約
    # ------------------------------------------------------------------

    def test_p01_fifty_kb_quoted_body_performance(self) -> None:
        body = "a" * 50_000
        command = f'gh pr create --title "t" --body "{body}"'
        start = time.monotonic()
        self.assert_draft_required(command)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 5.0)

    def test_p02_backslash_dense_twenty_kb_performance(self) -> None:
        body = (BS + "a") * 10_000
        command = f'gh pr create --title "t" --body "{body}"'
        start = time.monotonic()
        self.assert_draft_required(command)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 5.0)

    def test_p03_line_dense_fifty_kb_heredoc_performance(self) -> None:
        # heredoc 本文を行ごとに処理する際、各行で残り全文を substring 化すると
        # 行数に対して O(n^2) へ劣化する。短い行を多数含む 50KB body で固定する。
        body = ("x" + NL) * 25_000
        command = "gh pr create --body-file - <<EOF" + NL + body + "EOF" + NL
        start = time.monotonic()
        self.assert_draft_required(command)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 5.0)

    def test_p04_continuation_dense_fifty_kb_performance(self) -> None:
        # 1 token 内の各行継続で増加中の文字列へ append すると O(n^2) になる。
        # raw 約 50KB の double-quoted body で区間配列の 1 回連結を固定する。
        body = ("a" + BS + NL) * 16_667
        command = f'gh pr create --title "t" --body "{body}"'
        start = time.monotonic()
        self.assert_draft_required(command)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 5.0)


if __name__ == "__main__":
    unittest.main()
