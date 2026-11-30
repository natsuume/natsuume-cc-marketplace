"""サブエージェントのモデル解決順序に関する agent-discipline の契約を固定する。

Claude Code はサブエージェントのモデルを
`明示 model > agent 定義の frontmatter > CLAUDE_CODE_SUBAGENT_MODEL > メインセッション継承`
の順に解決し、`CLAUDE_CODE_SUBAGENT_MODEL_FORCE` が設定されているときだけ env
(未設定なら main model) が全てを上書きする。本ファイルは、この前提に立つ文書の契約を固定する。

- ``AgentDisciplineReadmeResolutionOrderTest``: agent-discipline README に誤った解決順序の
  説明が無いこと。
- ``HookCommentCurrencyTest``: `inject-subagent-rules.sh` に経緯記述が無いこと。

観測点はリポジトリ内のファイル内容に限る。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BASE_PLUGIN = ROOT / "plugins" / "agent-discipline"

BASE_README = BASE_PLUGIN / "README.md"

# plugin ごとの対応ファイル。
INJECT_SUBAGENT_RULES_SCRIPTS = {
    "agent-discipline": BASE_PLUGIN / "hooks" / "scripts" / "inject-subagent-rules.sh",
}

# agent-discipline README 全文から消えていること (空白を無視して照合)。
FORBIDDEN_README_PHRASES = (
    "主防御はあくまで `CLAUDE_CODE_SUBAGENT_MODEL` env 設定",
    "env 側でカバー",
    "`CLAUDE_CODE_SUBAGENT_MODEL` env > `tool_input.model` 明示指定",
)

# 説明文書に書かない経緯記述 (契約対象ファイル全体を対象に、空白を無視して照合)。
FORBIDDEN_HISTORY_PHRASES = ("以前は", "かつては", "旧順序", "2.1.251 で反転")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def squeeze(text: str) -> str:
    """行頭の comment 記号 (`#` の並び) と空白をすべて除去した文字列を返す。

    soft line-wrap や行頭の comment インデントで文が分断されていても、同じ文言なら
    一致すると判定するための正規化。shell comment の途中で折り返された文言は各行の
    `#` を挟んで連結されるため、行頭の `#` も除いてから空白を落とす。照合する両辺に
    同じ正規化を掛けて使う。
    """
    without_comment_markers = re.sub(r"(?m)^[ \t]*#+", "", text)
    return re.sub(r"\s+", "", without_comment_markers)


class AgentDisciplineReadmeResolutionOrderTest(unittest.TestCase):
    """agent-discipline README が誤った解決順序の説明を持たない。"""

    def test_superseded_claims_are_absent(self) -> None:
        """誤った解決順序・「主防御は env」・「env 側でカバー」の記述が無い。"""
        body = squeeze(read(BASE_README))
        for phrase in FORBIDDEN_README_PHRASES:
            with self.subTest(phrase=phrase):
                self.assertNotIn(squeeze(phrase), body)


class HookCommentCurrencyTest(unittest.TestCase):
    """契約対象ファイルの説明文が現在の解決順序だけを書いている。"""

    def test_contract_files_have_no_history_notes(self) -> None:
        """契約対象ファイルに経緯記述が書かれていない。"""
        targets: dict[str, Path] = {
            f"inject-subagent/{k}": v for k, v in INJECT_SUBAGENT_RULES_SCRIPTS.items()
        }
        for label, path in targets.items():
            if not path.is_file():
                continue
            body = squeeze(read(path))
            for phrase in FORBIDDEN_HISTORY_PHRASES:
                with self.subTest(target=label, phrase=phrase):
                    self.assertNotIn(squeeze(phrase), body, label)


if __name__ == "__main__":
    unittest.main()
