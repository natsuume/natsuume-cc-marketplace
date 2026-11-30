"""effort を継承する reviewer の契約テスト。

- pre-push-review の code-reviewer / security-reviewer は effort を指定せずセッション既定を
  継承する。確認済みの候補を再検証しないよう抑止する文
  (``REVIEWER_REVERIFICATION_SUPPRESSION_PHRASES``) を持たない。README はその構成を書く
  (frontmatter の契約は tests/test_subagent_model_pins.py が検査する)。
"""

from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PRE_PUSH_AGENTS = REPO_ROOT / "plugins" / "pre-push-review" / "agents"

REVIEWERS = {
    "code-reviewer.md": PRE_PUSH_AGENTS / "code-reviewer.md",
    "security-reviewer.md": PRE_PUSH_AGENTS / "security-reviewer.md",
}

PRE_PUSH_README = REPO_ROOT / "plugins" / "pre-push-review" / "README.md"

# reviewer が持たない、確認済みの候補の再検証を抑止する文の断片 (冒頭段落の 2 文)。
REVIEWER_REVERIFICATION_SUPPRESSION_PHRASES = (
    "Verify each candidate once against the actual code",
    "do not loop back to re-verify findings you have already confirmed",
    "self-initiated re-checking",
)



def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class ReviewerReverificationSuppressionTests(unittest.TestCase):
    """effort を継承する reviewer が、再検証を抑止する文を持たないこと。"""

    def test_reviewers_do_not_suppress_reverification(self) -> None:
        """両 reviewer のファイルのどこにも、再検証を抑止する文の断片が無い。

        行の折り返しで分断された出現も検出するため、空白を除去して照合する。
        """
        present = [
            f"{name}: {phrase!r}"
            for name, path in REVIEWERS.items()
            for phrase in REVIEWER_REVERIFICATION_SUPPRESSION_PHRASES
            if "".join(phrase.split()) in "".join(read(path).split())
        ]
        self.assertEqual([], present, f"再検証を抑止する文が残る reviewer: {present}")


class ReviewerDocConsistencyTests(unittest.TestCase):
    """pre-push-review README の現状参照節が effort 継承の構成と整合すること。

    検査文字列は現状参照節 (Agents 節の動作 bullet) に現れる書式を選んでいる。
    """

    def test_reference_prose_does_not_assert_retired_effort_pin(self) -> None:
        text = read(PRE_PUSH_README)
        self.assertNotIn("model は `opus` + `effort: medium` に固定", text)

    def test_reference_prose_describes_session_default_inheritance(self) -> None:
        text = read(PRE_PUSH_README)
        self.assertIn("effort は指定せずセッション既定を継承", text)


if __name__ == "__main__":
    unittest.main()
