"""agent-discipline: auto mode の自走方針の契約テスト。

- auto-mode.md (全モデル共通で配送) は、作業が残っている間の 4 種類の止まり方の禁止、
  止まってよい場合、既存の禁止 / 要確認事項を不要にしない旨を記述する。

subTest は使わない: pytest (subtest 対応版) では個々の subTest 失敗が SUBFAILED として
分離報告される一方、親テストノード自体は PASSED と表示され判定が曖昧になるため、
リスト集約 + 1 テスト = 1 判定に保つ。
"""

from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PROMPTS = REPO_ROOT / "plugins" / "agent-discipline" / "hooks" / "prompts"

AUTO_MODE_FILES = {
    "agent-discipline/auto-mode.md": PROMPTS / "auto-mode.md",
}

# auto-mode.md の追加記述 (4 種類の止まり方・止まってよい場合・継続方法・既存確認との関係)。
AUTO_MODE_PHRASES = (
    "実施内容の要約の末尾で次の手順を宣言し、ツール呼び出しをせずに turn を終える",
    "続行の可否を尋ねて止まる",
    "残作業を妨げない判断事項を列挙して止まる",
    "区切りがよい・turn が長くなったという理由で報告のために止まる",
    "ユーザの入力なしに進められる作業が無い場合",
    "進行を妨げているものが意図的に保護されたものである場合",
    "次のツール呼び出しと同じメッセージに含めて作業を続ける",
    "禁止 / 要確認事項やマージ前提条件の確認を不要にするものではない",
)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class AutoModeStopPatternTests(unittest.TestCase):
    """auto-mode.md が止まり方の禁止と止まってよい場合を明記すること。"""

    def test_auto_mode_contains_stop_pattern_phrases(self) -> None:
        missing = [
            f"{name}: {phrase!r}"
            for name, path in AUTO_MODE_FILES.items()
            for phrase in AUTO_MODE_PHRASES
            if phrase not in read(path)
        ]
        self.assertEqual([], missing, f"auto-mode.md に無い記述: {missing}")

    def test_stop_pattern_block_precedes_existing_prohibitions(self) -> None:
        """追加記述は既存の禁止 / 要確認事項より前に置く (「下記の」で参照するため)。"""
        violations = []
        for name, path in AUTO_MODE_FILES.items():
            text = read(path)
            stop_index = text.find(AUTO_MODE_PHRASES[0])
            prohibition_index = text.find("ただし以下は引き続き禁止 / 要確認")
            if stop_index < 0 or prohibition_index < 0 or stop_index > prohibition_index:
                violations.append(name)
        self.assertEqual([], violations, f"配置順が不成立: {violations}")


if __name__ == "__main__":
    unittest.main()
