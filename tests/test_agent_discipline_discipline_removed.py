"""agent-discipline: 分業規律を配送しない構成の契約テスト。

agent-discipline は分業規律の prompt ファイルと、それを注入するスクリプトを持たない。
これを plugin 配下のファイルの有無と内容で観測して固定する。

- ``FilesAbsentTest``: ``hooks/prompts/discipline.md`` と
  ``hooks/scripts/inject-discipline.sh`` が存在しない。
- ``HooksJsonTest``: ``hooks/hooks.json`` のどの hook の ``command`` にも
  ``inject-discipline.sh`` が含まれず、ファイル全体に ``分業規律`` と ``discipline.md`` が
  含まれない。
- ``PromptsTest``: ``hooks/prompts/`` 配下のすべての ``.md`` (``temporary/`` 配下を含む) に
  ``分業規律`` が含まれない。
- ``HookScriptsTest``: ``hooks/scripts/`` 配下のすべての ``.sh`` (``lib/`` 配下を含む) に
  ``inject-discipline`` と ``分業規律`` が含まれない。

走査するテストは、走査対象のファイルが 1 件以上あることも検査する (対象が空のまま
pass しないため)。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "plugins" / "agent-discipline"
HOOKS_DIR = PLUGIN_DIR / "hooks"
PROMPTS_DIR = HOOKS_DIR / "prompts"
SCRIPTS_DIR = HOOKS_DIR / "scripts"
HOOKS_JSON = HOOKS_DIR / "hooks.json"

DISCIPLINE_PROMPT = PROMPTS_DIR / "discipline.md"
DISCIPLINE_INJECTOR = SCRIPTS_DIR / "inject-discipline.sh"

DISCIPLINE_WORD = "分業規律"
DISCIPLINE_PROMPT_NAME = "discipline.md"
DISCIPLINE_INJECTOR_NAME = "inject-discipline.sh"
DISCIPLINE_INJECTOR_STEM = "inject-discipline"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def iter_hooks(manifest: dict) -> list[dict]:
    """hooks.json の全 event・全 group の hook entry を列挙する。"""
    return [
        hook
        for groups in manifest["hooks"].values()
        for group in groups
        for hook in group["hooks"]
    ]


class FilesAbsentTest(unittest.TestCase):
    """分業規律の prompt ファイルと注入スクリプトが存在しない。"""

    def test_discipline_prompt_does_not_exist(self) -> None:
        self.assertFalse(DISCIPLINE_PROMPT.exists(), f"{relative(DISCIPLINE_PROMPT)} が存在する")

    def test_discipline_injector_does_not_exist(self) -> None:
        self.assertFalse(
            DISCIPLINE_INJECTOR.exists(), f"{relative(DISCIPLINE_INJECTOR)} が存在する"
        )


class HooksJsonTest(unittest.TestCase):
    """hooks.json が分業規律の注入スクリプトを登録せず、分業規律に言及しない。"""

    def test_no_hook_command_runs_the_discipline_injector(self) -> None:
        commands = [hook.get("command", "") for hook in iter_hooks(json.loads(read(HOOKS_JSON)))]
        offenders = [command for command in commands if DISCIPLINE_INJECTOR_NAME in command]
        self.assertEqual([], offenders, f"{DISCIPLINE_INJECTOR_NAME} を実行する hook: {offenders}")

    def test_hooks_json_does_not_mention_the_discipline(self) -> None:
        text = read(HOOKS_JSON)
        present = [
            phrase for phrase in (DISCIPLINE_WORD, DISCIPLINE_PROMPT_NAME) if phrase in text
        ]
        self.assertEqual([], present, f"{relative(HOOKS_JSON)} に含まれる語: {present}")


class PromptsTest(unittest.TestCase):
    """hooks/prompts/ 配下の md が分業規律に言及しない。"""

    def test_prompts_do_not_mention_the_discipline(self) -> None:
        prompts = sorted(PROMPTS_DIR.rglob("*.md"))
        self.assertTrue(prompts, f"{relative(PROMPTS_DIR)} 配下に .md が無い")
        offenders = [relative(path) for path in prompts if DISCIPLINE_WORD in read(path)]
        self.assertEqual([], offenders, f"{DISCIPLINE_WORD} を含む prompt: {offenders}")


class HookScriptsTest(unittest.TestCase):
    """hooks/scripts/ 配下の sh が分業規律の注入スクリプトと分業規律に言及しない。"""

    def test_hook_scripts_do_not_mention_the_discipline(self) -> None:
        scripts = sorted(SCRIPTS_DIR.rglob("*.sh"))
        self.assertTrue(scripts, f"{relative(SCRIPTS_DIR)} 配下に .sh が無い")
        offenders = [
            f"{relative(path)}: {phrase}"
            for path in scripts
            for phrase in (DISCIPLINE_INJECTOR_STEM, DISCIPLINE_WORD)
            if phrase in read(path)
        ]
        self.assertEqual([], offenders, f"分業規律に言及する hook スクリプト: {offenders}")


if __name__ == "__main__":
    unittest.main()
