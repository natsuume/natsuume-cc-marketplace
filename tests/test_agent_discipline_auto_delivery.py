"""inject-auto.sh の配送頻度の契約テスト。

- permission_mode が auto のプロンプトでは session ごとに 1 回だけ auto-mode.md を配送し、
  配送済みマーカー ``$XDG_STATE_HOME/agent-discipline/state/delivered-auto-<session_id>`` を書く
- マーカーがある間は何も出力しない
- auto 以外のプロンプトでマーカーを消し、次の auto のプロンプトで再配送する
- inject-always.sh が SessionStart でマーカーを消し、次の auto のプロンプトで再配送する
- session_id が無い入力ではマーカーを使わず毎回配送する
- agent_id 付きの入力 (subagent 経路) はマーカーを読み書き・削除せず、毎回配送する
- hook_event_name が無い入力は何も出力せず、permission_mode に依らずマーカーも変えない
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins" / "agent-discipline" / "hooks" / "scripts"
INJECT_AUTO = SCRIPTS / "inject-auto.sh"
INJECT_ALWAYS = SCRIPTS / "inject-always.sh"
SESSION_ID = "auto-delivery-session"


class InjectAutoDeliveryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self._tempdir.name)
        self.state_home = self.tmpdir / "state-home"
        self.marker = (
            self.state_home / "agent-discipline" / "state" / f"delivered-auto-{SESSION_ID}"
        )

    def tearDown(self) -> None:
        self._tempdir.cleanup()

    def run_script(self, script: Path, payload: dict[str, str]) -> str:
        result = subprocess.run(
            ["/bin/bash", str(script)],
            cwd=ROOT,
            env={
                **os.environ,
                "TMPDIR": str(self.tmpdir),
                "XDG_STATE_HOME": str(self.state_home),
            },
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        return result.stdout

    def prompt(self, mode: str, session_id: str = SESSION_ID, agent_id: str = "") -> str:
        payload = {"hook_event_name": "UserPromptSubmit", "permission_mode": mode}
        if session_id:
            payload["session_id"] = session_id
        if agent_id:
            payload["agent_id"] = agent_id
        return self.run_script(INJECT_AUTO, payload)

    def test_first_auto_prompt_delivers_and_writes_the_marker(self) -> None:
        output = self.prompt("auto")
        self.assertIn("additionalContext", output)
        self.assertTrue(self.marker.is_file())

    def test_later_auto_prompts_in_the_same_session_are_silent(self) -> None:
        self.prompt("auto")
        self.assertEqual("", self.prompt("auto"))

    def test_leaving_auto_mode_removes_the_marker(self) -> None:
        self.prompt("auto")
        self.assertEqual("", self.prompt("default"))
        self.assertFalse(self.marker.exists())
        self.assertIn("additionalContext", self.prompt("auto"))

    def test_session_start_removes_the_marker(self) -> None:
        self.prompt("auto")
        self.run_script(
            INJECT_ALWAYS, {"hook_event_name": "SessionStart", "session_id": SESSION_ID}
        )
        self.assertFalse(self.marker.exists())
        self.assertIn("additionalContext", self.prompt("auto"))

    def test_subagent_prompts_neither_use_nor_touch_the_marker(self) -> None:
        self.prompt("auto")
        self.assertIn("additionalContext", self.prompt("auto", agent_id="sub-1"))
        self.assertEqual("", self.prompt("default", agent_id="sub-1"))
        self.assertTrue(self.marker.is_file())
        self.assertEqual("", self.prompt("auto"))

    def test_subagent_prompt_does_not_consume_a_fresh_delivery(self) -> None:
        self.assertIn("additionalContext", self.prompt("auto", agent_id="sub-1"))
        self.assertFalse(self.marker.exists())
        self.assertIn("additionalContext", self.prompt("auto"))

    def test_input_without_hook_event_name_keeps_the_marker(self) -> None:
        self.prompt("auto")
        payload = {"permission_mode": "default", "session_id": SESSION_ID}
        self.assertEqual("", self.run_script(INJECT_AUTO, payload))
        self.assertTrue(self.marker.is_file())
        self.assertEqual("", self.prompt("auto"))

    def test_input_without_session_id_is_delivered_every_time(self) -> None:
        self.assertIn("additionalContext", self.prompt("auto", session_id=""))
        self.assertIn("additionalContext", self.prompt("auto", session_id=""))


if __name__ == "__main__":
    unittest.main()
