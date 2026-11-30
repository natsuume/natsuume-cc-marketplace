"""agent-discipline: Bash コマンド分解の規律を配送しない構成と、詰めた節番号の契約テスト。

agent-discipline は Bash コマンド分解の規律 (rule ID ``bash-decompose``) を、常時注入の
always-1.md と subagent 向けの subagent-rules.md から削り、残る節の番号を通しで振り直す。

- ``RemovedRuleNotDeliveredTest``: always-1〜3.md・subagent-rules.md・hooks/hooks.json に、
  rule ID ``bash-decompose`` と見出しの語「Bash コマンド分解」が無い。rule ID の語で照合する
  ため、``<!-- rule:bash-decompose -->`` のマーカーに加えて、ヘッダコメントと hooks.json の
  description の言及も検出する。pre-push-review の README と update-default-branch の skill に
  ``rule:bash-decompose`` が無い。
- ``SectionNumberTest``: always-1〜3.md の ``## `` 見出しの番号は、3 ファイルをこの順に通して
  1〜7 の通し番号である。subagent-rules.md の ``## `` 見出しの番号は 1〜3 の通し番号である。
- ``LintSubagentSubsetTest``: lint-prompt-sync.sh のチェック 5 は、subagent-rules.md に
  ``<!-- rule:<id> -->`` のマーカーが 1 件も無い場合に通り、always-1〜3.md の和集合に無い ID の
  マーカーがある場合は fail してその ID を示す。subagent-rules.md を読めない場合は、マーカー
  0 件として通さず、ERROR で exit 1 になる (権限を外しても読める環境では skip する)。

語の照合は、行の折り返しで分断された出現も拾うため、空白を除去した文字列で行う。見出しの
抽出では fence の内側の ``#`` 始まりの行を見出しとして扱わない。

lint を実行するテストは、lint が読むリポジトリのファイル (always-1〜3.md と hooks.json) を
一時ディレクトリへ同じ相対パスで複製し、subagent-rules.md だけを差し替えて、そこを cwd として
実行する。``TMPDIR`` / ``HOME`` には一時ディレクトリを渡し、親プロセスの env を継承しない。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGINS = ROOT / "plugins"

# agent-discipline
AGENT_DISCIPLINE = PLUGINS / "agent-discipline"
PROMPTS_DIR = AGENT_DISCIPLINE / "hooks" / "prompts"
ALWAYS_1 = PROMPTS_DIR / "always-1.md"
ALWAYS_2 = PROMPTS_DIR / "always-2.md"
ALWAYS_3 = PROMPTS_DIR / "always-3.md"
ALWAYS_PARTS = (ALWAYS_1, ALWAYS_2, ALWAYS_3)
SUBAGENT_RULES = PROMPTS_DIR / "subagent-rules.md"
HOOKS_JSON = AGENT_DISCIPLINE / "hooks" / "hooks.json"
LINT_PROMPT_SYNC_SH = AGENT_DISCIPLINE / "scripts" / "lint-prompt-sync.sh"

# 他の plugin で rule:bash-decompose を参照していた文書。
PRE_PUSH_REVIEW_README = PLUGINS / "pre-push-review" / "README.md"
UPDATE_DEFAULT_BRANCH_SKILL = (
    PLUGINS / "update-default-branch" / "skills" / "update-default-branch" / "SKILL.md"
)

# 削った規律の rule ID と見出しの語。
REMOVED_RULE_ID = "bash-decompose"
REMOVED_RULE_HEADING = "Bash コマンド分解"
REMOVED_RULE_REFERENCE = f"rule:{REMOVED_RULE_ID}"

# 削った規律を配送していた agent-discipline のファイル。
AGENT_DISCIPLINE_FILES = (*ALWAYS_PARTS, SUBAGENT_RULES, HOOKS_JSON)
OTHER_PLUGIN_DOCUMENTS = (PRE_PUSH_REVIEW_README, UPDATE_DEFAULT_BRANCH_SKILL)

# 節番号の期待値。always は 3 ファイルを通した番号、subagent-rules は単体の番号。
EXPECTED_ALWAYS_SECTION_NUMBERS = list(range(1, 8))
EXPECTED_SUBAGENT_SECTION_NUMBERS = list(range(1, 4))

FENCE_PATTERN = re.compile(r"^\s*(?:```|~~~)")
HEADING_PATTERN = re.compile(r"^#{1,6} ")
SECTION_HEADING_PREFIX = "## "
SECTION_NUMBER_PATTERN = re.compile(r"^## (\d+)\. ")

# lint-prompt-sync.sh の extract_rule_ids が抽出するマーカー (subagent-rule: は対象外)。
LINT_RULE_MARKER_PATTERN = re.compile(r"<!-- rule:([a-zA-Z0-9_-]+) -->")
# 差し替え用の subagent-rules.md から取り除くマーカー (空白の入れ方に依らず取り除く)。
RULE_MARKER_PATTERN = re.compile(r"<!--\s*rule:[a-zA-Z0-9_-]+\s*-->\n?")
# always-1〜3.md のどれにも無い rule ID。
ORPHAN_RULE_ID = "not-an-always-rule"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def strip_whitespace(text: str) -> str:
    """空白文字をすべて除去する (行の折り返しで分断された出現も照合するため)。"""
    return "".join(text.split())


def headings(text: str) -> list[str]:
    """fence の外にある見出し行を、出現順に返す。"""
    found: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if FENCE_PATTERN.match(line):
            in_fence = not in_fence
            continue
        if not in_fence and HEADING_PATTERN.match(line):
            found.append(line)
    return found


def section_headings(text: str) -> list[str]:
    """``## `` 見出し (レベル 2) の行を、出現順に返す。"""
    return [line for line in headings(text) if line.startswith(SECTION_HEADING_PREFIX)]


def section_number(heading: str) -> int | None:
    """``## <番号>. `` の番号を返す (番号の無い見出しは None)。"""
    match = SECTION_NUMBER_PATTERN.match(heading)
    return int(match.group(1)) if match else None


def lint_rule_ids(text: str) -> set[str]:
    return set(LINT_RULE_MARKER_PATTERN.findall(text))


def subagent_rules_without_rule_markers() -> str:
    """subagent-rules.md から ``<!-- rule:<id> -->`` のマーカーを取り除いた文字列。"""
    return RULE_MARKER_PATTERN.sub("", read(SUBAGENT_RULES))


def isolated_env(temp: Path) -> dict[str, str]:
    """親プロセスの env を継承せず、PATH と隔離ディレクトリだけを渡す env を作る。"""
    home = temp / "home"
    tmpdir = temp / "tmp"
    for directory in (home, tmpdir):
        directory.mkdir(exist_ok=True)
    return {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(tmpdir)}


def run_lint_with_subagent_rules(
    subagent_rules: str, *, readable: bool = True
) -> subprocess.CompletedProcess[str]:
    """subagent-rules.md だけを ``subagent_rules`` に差し替えた複製の上で lint を実行する。

    ``readable`` が False なら、複製した subagent-rules.md の権限を 000 にしてから実行する。
    権限を外しても読める環境 (root で実行している場合など) では、理由付きで skip する。
    """
    with tempfile.TemporaryDirectory() as temp_name:
        temp = Path(temp_name)
        tree = temp / "repo"
        for source in (*ALWAYS_PARTS, HOOKS_JSON):
            target = tree / source.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        subagent_target = tree / SUBAGENT_RULES.relative_to(ROOT)
        subagent_target.parent.mkdir(parents=True, exist_ok=True)
        subagent_target.write_text(subagent_rules, encoding="utf-8")
        original_mode = subagent_target.stat().st_mode
        try:
            if not readable:
                subagent_target.chmod(0o000)
                if os.access(subagent_target, os.R_OK):
                    raise unittest.SkipTest(
                        "権限を 000 にしてもファイルを読める環境 (root で実行している"
                        "場合など) のため、読み取りエラーを再現できない"
                    )
            return subprocess.run(
                ["/bin/sh", str(LINT_PROMPT_SYNC_SH)],
                cwd=tree,
                env=isolated_env(temp),
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=60,
                check=False,
            )
        finally:
            subagent_target.chmod(original_mode)


def lint_output(result: subprocess.CompletedProcess[str]) -> str:
    return f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"


class RemovedRuleNotDeliveredTest(unittest.TestCase):
    """削った規律が、注入文・hook 設定と他の plugin の文書に残らない。"""

    def assert_phrase_absent(self, path: Path, phrase: str) -> None:
        """空白を除去した全文で ``phrase`` の不在を確認し、残っていれば該当行を示す。"""
        text = read(path)
        if strip_whitespace(phrase) not in strip_whitespace(text):
            return
        hits = [
            f"L{number}: {line.strip()[:120]}"
            for number, line in enumerate(text.splitlines(), start=1)
            if phrase in line
        ]
        joined = " / ".join(hits) if hits else "改行をまたいで出現"
        self.fail(f"{relative(path)}: 「{phrase}」が残っている: {joined}")

    def test_agent_discipline_files_do_not_carry_the_rule(self) -> None:
        for path in AGENT_DISCIPLINE_FILES:
            for phrase in (REMOVED_RULE_ID, REMOVED_RULE_HEADING):
                with self.subTest(path=relative(path), phrase=phrase):
                    self.assert_phrase_absent(path, phrase)

    def test_other_plugin_documents_do_not_refer_to_the_rule(self) -> None:
        for path in OTHER_PLUGIN_DOCUMENTS:
            with self.subTest(path=relative(path)):
                self.assert_phrase_absent(path, REMOVED_RULE_REFERENCE)


class SectionNumberTest(unittest.TestCase):
    """always-1〜3.md と subagent-rules.md の節番号が通し番号である。"""

    def test_always_sections_are_numbered_1_to_7_across_the_parts(self) -> None:
        found = [line for path in ALWAYS_PARTS for line in section_headings(read(path))]
        self.assertEqual(
            EXPECTED_ALWAYS_SECTION_NUMBERS,
            [section_number(line) for line in found],
            f"always-1〜3.md の `## ` 見出し: {found}",
        )

    def test_subagent_rule_sections_are_numbered_1_to_3(self) -> None:
        found = section_headings(read(SUBAGENT_RULES))
        self.assertEqual(
            EXPECTED_SUBAGENT_SECTION_NUMBERS,
            [section_number(line) for line in found],
            f"{relative(SUBAGENT_RULES)} の `## ` 見出し: {found}",
        )


class LintSubagentSubsetTest(unittest.TestCase):
    """lint-prompt-sync.sh のチェック 5 (subagent-rules.md の rule ID の包含検査)。"""

    def always_rule_ids(self) -> set[str]:
        ids = set().union(*(lint_rule_ids(read(path)) for path in ALWAYS_PARTS))
        self.assertTrue(ids, "always-1〜3.md から rule ID を抽出できない")
        return ids

    def base_subagent_rules(self) -> str:
        """rule: のマーカーを取り除いた subagent-rules.md (前提として取り除けたことを確かめる)。"""
        text = subagent_rules_without_rule_markers()
        self.assertEqual(
            set(), lint_rule_ids(text), "rule: のマーカーを取り除けていない"
        )
        return text

    def test_passes_when_subagent_rules_have_no_rule_markers(self) -> None:
        result = run_lint_with_subagent_rules(self.base_subagent_rules())
        self.assertEqual(
            0,
            result.returncode,
            f"rule: のマーカーが 0 件の subagent-rules.md で lint が通らない\n{lint_output(result)}",
        )

    def test_fails_when_a_marker_is_not_in_the_always_union(self) -> None:
        self.assertNotIn(ORPHAN_RULE_ID, self.always_rule_ids())
        text = f"{self.base_subagent_rules()}\n<!-- rule:{ORPHAN_RULE_ID} -->\n"
        result = run_lint_with_subagent_rules(text)
        self.assertEqual(1, result.returncode, lint_output(result))
        self.assertIn(
            f"- {ORPHAN_RULE_ID}",
            result.stderr,
            f"和集合に無い ID が fail の理由として示されていない\n{lint_output(result)}",
        )

    def test_fails_when_subagent_rules_cannot_be_read(self) -> None:
        """読めない subagent-rules.md を、マーカー 0 件として通さない。

        抽出の grep は読み取りエラーで終了コード 2 になり、チェック 5 はそれを一致なし
        (終了コード 1) と区別して止める。
        """
        result = run_lint_with_subagent_rules(
            self.base_subagent_rules(), readable=False
        )
        self.assertEqual(
            1,
            result.returncode,
            f"読めない subagent-rules.md で lint が exit 1 にならない\n{lint_output(result)}",
        )
        self.assertIn("ERROR:", result.stderr, lint_output(result))
        self.assertIn(relative(SUBAGENT_RULES), result.stderr, lint_output(result))


if __name__ == "__main__":
    unittest.main()
