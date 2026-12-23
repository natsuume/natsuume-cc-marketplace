"""session-handoff の pre-compact 方式 (`handoff_timing` = `pre-compact`) の契約。

自動圧縮の直前に、作業中の Claude 自身に handoff を書かせる。3 つの hook が session ごとの
状態を共有して分担する。

- gate-precompact-handoff.sh (PreCompact `auto`): handoff が未作成なら圧縮を止める。1 周期に
  止めるのは最大 3 回で、止めると危険または無意味な条件では止めない
- request-precompact-handoff.sh (PostToolUse / PostToolUseFailure): window の大きさを記録し、
  圧縮が止められた後に 1 周期 1 回だけ handoff の作成を指示する
- inject-compact-handoff.sh (SessionStart `compact`): 同じ session の handoff を注入して
  consumed にし、周期を終える

PreCompact hook の stdout は (止めない場合に) 要約への指示として扱われるため、止めないときは
何も出力しない。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "session-handoff"
SCRIPTS = PLUGIN / "hooks" / "scripts"
GATE = SCRIPTS / "gate-precompact-handoff.sh"
REQUEST = SCRIPTS / "request-precompact-handoff.sh"
INJECT = SCRIPTS / "inject-compact-handoff.sh"
FORGET_WINDOW = SCRIPTS / "forget-window-size.sh"
INJECT_PENDING = SCRIPTS / "inject-pending-handoff.sh"
DETECT = SCRIPTS / "detect-context-threshold.sh"
PLUGIN_MANIFEST = PLUGIN / ".claude-plugin" / "plugin.json"
HOOKS = PLUGIN / "hooks" / "hooks.json"
PREAMBLE = PLUGIN / "hooks" / "prompts" / "inject-compact-preamble.md"

TIMING_ENV = "CLAUDE_PLUGIN_OPTION_HANDOFF_TIMING"
SESSION_ID = "session-handoff-precompact"
WINDOW = 1_000_000
MAX_BLOCKS = 3
# これより残量が少ないと圧縮を止めない (トークン)。
MIN_REMAINING_TOKENS = 25_000
# transcript がこの秒数より長く更新されていなければ放置中とみなす。
IDLE_SECONDS = 300
# 周期の有効期間 (秒)。過ぎたら handoff を書き直させる。
CYCLE_SECONDS = 1800
CONTEXT_LIMIT = 8000
# 書かれた handoff を、圧縮を待つ session のために確保しておく秒数。
RESERVATION_SECONDS = 300


@unittest.skipUnless(shutil.which("jq"), "hook の実行には jq が要る")
@unittest.skipUnless(shutil.which("git"), "hook の実行には git が要る")
class PrecompactHandoffTestCase(unittest.TestCase):
    """一時リポジトリと一時 TMPDIR の上で hook を実行する fixture。"""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # macOS の /var → /private/var のような symlink を解決し、git が返すパスと揃える。
        base = Path(temporary.name).resolve()
        self.repo = base / "repo"
        self.repo.mkdir()
        self.plain_directory = base / "plain"
        self.plain_directory.mkdir()
        self.tmpdir = base / "tmp"
        self.tmpdir.mkdir()
        self.transcript = base / "transcript.jsonl"

        empty_git_config = base / "gitconfig"
        empty_git_config.write_text("", encoding="utf-8")
        self.env = os.environ.copy()
        self.env.update(
            TMPDIR=str(self.tmpdir),
            GIT_CONFIG_GLOBAL=str(empty_git_config),
            GIT_CONFIG_SYSTEM=str(empty_git_config),
        )
        self.env.pop(TIMING_ENV, None)
        subprocess.run(
            ["git", "-C", str(self.repo), "init", "-b", "main"],
            check=True,
            capture_output=True,
            env=self.env,
        )
        self.handoff_dir = self.repo / ".git" / "session-handoff"
        self.write_transcript(used_tokens=700_000)

    # -- fixture ------------------------------------------------------------

    @staticmethod
    def assistant_entry(
        used_tokens: int, *, sidechain: bool = False, response_id: str = "msg_1"
    ) -> dict:
        return {
            "type": "assistant",
            "isSidechain": sidechain,
            "message": {
                "id": response_id,
                "content": [{"type": "text", "text": "ok"}],
                "usage": {
                    "input_tokens": 2,
                    "cache_read_input_tokens": used_tokens - 102,
                    "cache_creation_input_tokens": 0,
                    "output_tokens": 100,
                },
            },
        }

    @staticmethod
    def tool_result_entry(text: str) -> dict:
        return {
            "type": "user",
            "isSidechain": False,
            "message": {"content": [{"type": "tool_result", "content": text}]},
        }

    def write_transcript(self, used_tokens: int, *following: dict) -> None:
        entries = [self.assistant_entry(used_tokens), *following]
        self.transcript.write_text(
            "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries),
            encoding="utf-8",
        )

    # -- hook 実行 ----------------------------------------------------------

    def run_hook(self, script: Path, payload: dict[str, object]) -> str:
        result = subprocess.run(
            ["bash", str(script)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            cwd=str(self.tmpdir),
            env=self.env,
            timeout=60,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)
        return result.stdout

    def base_payload(self, event: str, **overrides: object) -> dict[str, object]:
        payload: dict[str, object] = {
            "hook_event_name": event,
            "session_id": SESSION_ID,
            "transcript_path": str(self.transcript),
            "cwd": str(self.repo),
        }
        payload.update(overrides)
        return payload

    def run_gate(self, **overrides: object) -> str:
        payload = self.base_payload(
            "PreCompact", trigger="auto", custom_instructions=None
        )
        payload.update(overrides)
        return self.run_hook(GATE, payload)

    def run_tool_hook(self, event: str = "PostToolUse", **overrides: object) -> str:
        payload = self.base_payload(
            event, tool_name="Bash", context_window={"context_window_size": WINDOW}
        )
        payload.update(overrides)
        return self.run_hook(REQUEST, payload)

    def run_inject(self, **overrides: object) -> str:
        payload = self.base_payload("SessionStart", source="compact")
        payload.update(overrides)
        return self.run_hook(INJECT, payload)

    # -- assertions / 手順の部品 --------------------------------------------

    def assert_blocks(self, **overrides: object) -> None:
        response = json.loads(self.run_gate(**overrides))
        self.assertEqual("block", response["decision"])
        self.assertTrue(response["reason"].strip())

    def assert_passes(self, **overrides: object) -> None:
        self.assertEqual("", self.run_gate(**overrides))

    def additional_context(self, stdout: str, event: str) -> str:
        output = json.loads(stdout)["hookSpecificOutput"]
        self.assertEqual(event, output["hookEventName"])
        return output["additionalContext"]

    def request_handoff(self) -> Path:
        """圧縮を 1 回止め、指示に書かれた handoff の保存先を返す。"""
        self.run_tool_hook()
        self.assert_blocks()
        context = self.additional_context(self.run_tool_hook(), "PostToolUse")
        prefix = f"{self.handoff_dir}/pending-{SESSION_ID}-"
        self.assertEqual(1, context.count(prefix), context)
        tail = context.split(prefix, 1)[1]
        return Path(prefix + tail.split(".md", 1)[0] + ".md")

    def age_cycle(self, seconds: int) -> None:
        """周期の開始時刻を過去へずらす。"""
        (cycle,) = self.tmpdir.glob(f"session-handoff-*/precompact/{SESSION_ID}/cycle")
        started_at, *rest = cycle.read_text(encoding="utf-8").splitlines()
        cycle.write_text(
            "\n".join([str(int(started_at) - seconds), *rest]) + "\n", encoding="utf-8"
        )


class PrecompactGateTest(PrecompactHandoffTestCase):
    """gate-precompact-handoff.sh が圧縮を止める条件と止めない条件。"""

    def setUp(self) -> None:
        super().setUp()
        self.run_tool_hook()

    def test_blocks_automatic_compaction_without_a_handoff(self) -> None:
        self.assert_blocks()

    def test_blocks_at_most_three_times(self) -> None:
        for _ in range(MAX_BLOCKS):
            self.assert_blocks()
        self.assert_passes()
        self.assert_passes()

    def test_explicit_and_invalid_timing_use_precompact(self) -> None:
        for value in ("pre-compact", "", "unknown"):
            with self.subTest(value=value):
                self.env[TIMING_ENV] = value
                self.assert_blocks()

    def test_threshold_timing_never_blocks(self) -> None:
        self.env[TIMING_ENV] = "threshold"
        self.assert_passes()

    def test_manual_compaction_passes(self) -> None:
        self.assert_passes(trigger="manual")

    def test_subagent_compaction_passes(self) -> None:
        self.assert_passes(agent_id="agent-a")

    def test_other_event_passes(self) -> None:
        self.assert_passes(hook_event_name="PostCompact")

    def test_non_git_directory_passes(self) -> None:
        self.assert_passes(cwd=str(self.plain_directory))

    def test_unknown_window_size_passes(self) -> None:
        self.assert_passes(session_id="session-without-a-recorded-window")

    def test_unreadable_transcript_passes(self) -> None:
        self.transcript.unlink()
        self.assert_passes()

    def test_transcript_without_usage_passes(self) -> None:
        self.transcript.write_text("not json\n{}\n[]\n", encoding="utf-8")
        self.assert_passes()

    def test_idle_session_passes(self) -> None:
        idle_since = time.time() - IDLE_SECONDS - 60
        os.utime(self.transcript, (idle_since, idle_since))
        self.assert_passes()

    def test_remaining_tokens_boundary(self) -> None:
        self.write_transcript(WINDOW - MIN_REMAINING_TOKENS + 1)
        self.assert_passes()
        self.write_transcript(WINDOW - MIN_REMAINING_TOKENS)
        self.assert_blocks()

    def test_tool_result_after_the_last_response_counts_as_used(self) -> None:
        """直近の応答の usage に含まれない、後続のツール結果も使用量に数える。"""
        used = WINDOW - MIN_REMAINING_TOKENS - 1_000
        self.write_transcript(used, self.tool_result_entry("短い結果"))
        self.assert_blocks()
        self.write_transcript(used, self.tool_result_entry("x" * 30_000))
        self.assert_passes()

    def test_tool_results_between_entries_of_one_response_are_counted(self) -> None:
        """並列なツール実行では、1 つの応答のエントリの間にツール結果が記録される。"""
        used = WINDOW - MIN_REMAINING_TOKENS - 1_000
        large_result = self.tool_result_entry("x" * 30_000)
        self.write_transcript(used, large_result, self.assistant_entry(used))
        self.assert_passes()
        self.write_transcript(
            used, large_result, self.assistant_entry(used, response_id="msg_2")
        )
        self.assert_blocks()

    def test_attachments_visible_to_the_model_are_counted(self) -> None:
        used = WINDOW - MIN_REMAINING_TOKENS - 1_000
        large = "x" * 30_000
        for attachment, counted in (
            ({"type": "hook_additional_context", "content": [large]}, True),
            ({"type": "unknown_future_type", "text": large}, True),
            ({"type": "hook_success", "content": "", "stdout": large}, False),
            ({"type": "prompt_snapshot", "systemPrompt": large}, False),
        ):
            with self.subTest(type=attachment["type"]):
                self.write_transcript(
                    used, {"type": "attachment", "attachment": attachment}
                )
                if counted:
                    self.assert_passes()
                else:
                    self.assert_blocks()

    def test_response_without_usage_is_counted_by_its_content(self) -> None:
        used = WINDOW - MIN_REMAINING_TOKENS - 1_000
        entry = self.assistant_entry(used, response_id="msg_2")
        entry["message"]["usage"] = {"input_tokens": 0, "output_tokens": 50}
        self.write_transcript(used, entry)
        self.assert_blocks()
        entry["message"]["content"][0]["text"] = "x" * 30_000
        self.write_transcript(used, entry)
        self.assert_passes()

    def test_image_is_not_counted_by_its_encoded_length(self) -> None:
        image = {
            "type": "image",
            "source": {"type": "base64", "data": "A" * 1_500_000},
        }
        entry = self.tool_result_entry("")
        entry["message"]["content"][0]["content"] = [image]
        self.write_transcript(700_000, entry)
        self.assert_blocks()

    def test_repository_path_with_a_newline_keeps_the_block_limit(self) -> None:
        repo = self.repo.with_name("repo\nwith-newline")
        self.repo.rename(repo)
        for _ in range(MAX_BLOCKS):
            self.assert_blocks(cwd=str(repo))
        self.assert_passes(cwd=str(repo))

    def test_response_with_several_model_calls_uses_the_last_call(self) -> None:
        """advisor を使った応答では、usage の最上位が全呼び出しの合計になる。"""

        def call(kind: str, tokens: int) -> dict[str, object]:
            return {"type": kind, "input_tokens": 2, "cache_read_input_tokens": tokens}

        for last_call_tokens, blocks in ((600_000, True), (WINDOW - 10_000, False)):
            with self.subTest(last_call_tokens=last_call_tokens):
                entry = self.assistant_entry(1_200_000)
                entry["message"]["usage"]["iterations"] = [
                    call("message", 590_000),
                    call("advisor_message", 500_000),
                    call("message", last_call_tokens),
                ]
                self.transcript.write_text(json.dumps(entry) + "\n", encoding="utf-8")
                if blocks:
                    self.assert_blocks()
                else:
                    self.assert_passes()

    def test_sidechain_usage_is_ignored(self) -> None:
        self.write_transcript(700_000, self.assistant_entry(WINDOW, sidechain=True))
        self.assert_blocks()

    def test_recorded_window_follows_the_latest_tool_event(self) -> None:
        self.run_tool_hook(context_window={"context_window_size": 200_000})
        self.assert_passes()

    def test_model_switch_and_resume_discard_the_recorded_window(self) -> None:
        """現在の model の window が分かるまでは延期しない。"""
        for payload in (
            self.base_payload("PostModelSwitch", to_model="claude-haiku-4-5"),
            self.base_payload("SessionStart", source="resume"),
        ):
            with self.subTest(event=payload["hook_event_name"]):
                self.run_tool_hook()
                self.assertEqual("", self.run_hook(FORGET_WINDOW, payload))
                self.assert_passes()
        self.run_tool_hook()
        self.assert_blocks()

    def test_symlinked_handoff_directory_passes(self) -> None:
        self.handoff_dir.symlink_to(self.plain_directory)
        self.assert_passes()


class PrecompactRequestTest(PrecompactHandoffTestCase):
    """request-precompact-handoff.sh が作成を指示する条件。"""

    def test_silent_until_a_compaction_is_blocked(self) -> None:
        self.assertEqual("", self.run_tool_hook())

    def test_requests_the_handoff_once_per_cycle(self) -> None:
        self.request_handoff()
        self.assertEqual("", self.run_tool_hook())
        self.assert_blocks()
        self.assertEqual("", self.run_tool_hook())

    def test_failure_event_is_echoed(self) -> None:
        self.run_tool_hook()
        self.assert_blocks()
        stdout = self.run_tool_hook("PostToolUseFailure", is_interrupt=False)
        self.additional_context(stdout, "PostToolUseFailure")

    def test_expired_request_is_not_delivered(self) -> None:
        """中断後に再開した session で、期限切れの周期の指示を出さない。"""
        self.run_tool_hook()
        self.assert_blocks()
        self.age_cycle(CYCLE_SECONDS + 60)
        self.assertEqual("", self.run_tool_hook())
        self.assert_blocks()
        self.assertNotEqual("", self.run_tool_hook())

    def test_interrupt_and_subagent_keep_the_request(self) -> None:
        self.run_tool_hook()
        self.assert_blocks()
        self.assertEqual(
            "", self.run_tool_hook("PostToolUseFailure", is_interrupt=True)
        )
        self.assertEqual("", self.run_tool_hook(agent_id="agent-a"))
        self.assertNotEqual("", self.run_tool_hook())

    def test_subagent_window_is_not_recorded(self) -> None:
        self.run_tool_hook()
        self.run_tool_hook(
            agent_id="agent-a", context_window={"context_window_size": 200_000}
        )
        self.assert_blocks()

    def test_missing_window_keeps_the_recorded_value(self) -> None:
        self.run_tool_hook()
        self.run_tool_hook(context_window=None)
        self.assert_blocks()

    def test_threshold_timing_is_silent(self) -> None:
        self.run_tool_hook()
        self.assert_blocks()
        self.env[TIMING_ENV] = "threshold"
        self.assertEqual("", self.run_tool_hook())


class PrecompactCycleTest(PrecompactHandoffTestCase):
    """handoff が書かれてから圧縮後に注入されるまでの 1 周期。"""

    def write_handoff(self, body: str = "# 決定事項\nJSON を使う\n") -> Path:
        pending = self.request_handoff()
        pending.write_text(body, encoding="utf-8")
        return pending

    @staticmethod
    def consumed(pending: Path) -> Path:
        return pending.with_name(pending.name.replace("pending-", "consumed-", 1))

    def test_written_handoff_lets_the_compaction_through(self) -> None:
        self.write_handoff()
        self.assert_passes()

    def test_empty_handoff_does_not_count_as_written(self) -> None:
        self.write_handoff("")
        self.assert_blocks()

    def test_compaction_injects_and_consumes_the_handoff(self) -> None:
        pending = self.write_handoff()
        updated_at = time.strftime(
            "%Y-%m-%d %H:%M", time.localtime(pending.stat().st_mtime)
        )
        self.assert_passes()
        context = self.additional_context(self.run_inject(), "SessionStart")
        self.assertEqual(
            PREAMBLE.read_text(encoding="utf-8")
            .rstrip("\n")
            .replace("__UPDATED_AT__", updated_at)
            + "\n\n# 決定事項\nJSON を使う",
            context,
        )
        self.assertFalse(pending.exists())
        self.assertTrue(self.consumed(pending).exists())
        self.assertEqual("", self.run_inject())

    def test_next_compaction_requests_a_new_handoff(self) -> None:
        self.write_handoff()
        self.run_inject()
        self.write_handoff("# 2 回目\n")
        self.assertIn("# 2 回目", self.run_inject())

    def test_compaction_without_a_handoff_resets_the_block_count(self) -> None:
        self.request_handoff()
        for _ in range(MAX_BLOCKS - 1):
            self.assert_blocks()
        self.assert_passes()
        self.assertEqual("", self.run_inject())
        self.assert_blocks()

    def test_handoff_of_another_session_is_untouched(self) -> None:
        self.request_handoff()
        other = self.handoff_dir / "pending-other-session-1.md"
        other.write_text("# other\n", encoding="utf-8")
        self.assertEqual("", self.run_inject())
        self.assertTrue(other.exists())

    def test_subagent_compaction_does_not_consume_the_handoff(self) -> None:
        pending = self.write_handoff()
        self.assertEqual("", self.run_inject(agent_id="agent-a"))
        self.assertTrue(pending.exists())
        self.assertNotEqual("", self.run_inject())

    def test_other_sources_and_threshold_timing_do_not_consume(self) -> None:
        pending = self.write_handoff()
        for source in ("clear", "startup", "resume", "fork"):
            with self.subTest(source=source):
                self.assertEqual("", self.run_inject(source=source))
        self.env[TIMING_ENV] = "threshold"
        self.assertEqual("", self.run_inject())
        self.assertTrue(pending.exists())

    def test_long_handoff_degrades_to_a_read_instruction(self) -> None:
        pending = self.write_handoff("字" * (CONTEXT_LIMIT + 1))
        context = self.additional_context(self.run_inject(), "SessionStart")
        self.assertNotIn("字字字", context)
        self.assertIn(str(self.consumed(pending)), context)
        self.assertIn("Read", context)

    def test_cycle_keeps_its_handoff_when_the_cwd_moves(self) -> None:
        """handoff を書いた後に cwd が別の場所へ移っても、同じ handoff を参照する。"""
        other_repo = self.repo.with_name("other-repo")
        subprocess.run(
            ["git", "init", "-q", str(other_repo)], check=True, env=self.env
        )
        self.write_handoff()
        self.assert_passes(cwd=str(other_repo))
        self.assertIn("JSON を使う", self.run_inject(cwd=str(other_repo)))

    def test_expired_cycle_requests_a_fresh_handoff(self) -> None:
        """handoff を書いた後に圧縮されないまま時間が経ったら、書き直させる。"""
        pending = self.write_handoff()
        self.age_cycle(CYCLE_SECONDS + 60)
        written_at = time.time() - CYCLE_SECONDS - 30
        os.utime(pending, (written_at, written_at))
        self.assert_blocks()
        self.assertNotEqual("", self.run_tool_hook())

    def test_other_session_does_not_take_a_handoff_waiting_for_compaction(self) -> None:
        pending = self.write_handoff()
        for source in ("startup", "clear"):
            with self.subTest(source=source):
                payload = self.base_payload(
                    "SessionStart", source=source, session_id="another-session"
                )
                self.assertEqual("", self.run_hook(INJECT_PENDING, payload))
                self.assertTrue(pending.exists())
        self.assertIn("JSON を使う", self.run_inject())

    def test_abandoned_handoff_is_available_to_the_next_session(self) -> None:
        """圧縮されないまま session が終わった handoff は、次の session に引き継ぐ。"""
        pending = self.write_handoff()
        self.age_cycle(RESERVATION_SECONDS + 120)
        written_at = time.time() - RESERVATION_SECONDS - 60
        os.utime(pending, (written_at, written_at))
        payload = self.base_payload(
            "SessionStart", source="startup", session_id="another-session"
        )
        self.assertIn("JSON を使う", self.run_hook(INJECT_PENDING, payload))
        self.assertFalse(pending.exists())

    def test_handoff_taken_by_another_session_is_requested_again(self) -> None:
        pending = self.write_handoff()
        pending.rename(self.consumed(pending))
        # 新しい周期の保存先 (秒単位の時刻を含む) が、消費済みのファイルと重ならないようにする。
        time.sleep(1.1)
        self.assert_blocks()
        self.assertNotEqual("", self.run_tool_hook())

    def test_handoff_older_than_a_day_is_not_injected(self) -> None:
        pending = self.write_handoff()
        two_days = 2 * 24 * 3600
        self.age_cycle(two_days)
        written_at = time.time() - two_days + 60
        os.utime(pending, (written_at, written_at))
        self.assertEqual("", self.run_inject())

    def test_older_handoff_of_the_session_is_retired_after_injection(self) -> None:
        pending = self.write_handoff()
        older = self.handoff_dir / f"pending-{SESSION_ID}-1000000000.md"
        older.write_text("# older\n", encoding="utf-8")
        other = self.handoff_dir / f"pending-{SESSION_ID}-other-1000000000.md"
        other.write_text("# other session\n", encoding="utf-8")
        self.assertNotIn("# older", self.run_inject())
        self.assertFalse(pending.exists())
        self.assertFalse(older.exists())
        self.assertTrue(self.consumed(older).exists())
        self.assertTrue(other.exists())

    def test_symlinked_handoff_is_not_injected(self) -> None:
        pending = self.request_handoff()
        secret = self.plain_directory / "secret.md"
        secret.write_text("secret\n", encoding="utf-8")
        pending.symlink_to(secret)
        self.assertEqual("", self.run_inject())


class HandoffTimingConfigurationTest(PrecompactHandoffTestCase):
    """`handoff_timing` の宣言と、旧方式の検知 hook との排他。"""

    def test_manifest_declares_the_timing_option(self) -> None:
        manifest = json.loads(PLUGIN_MANIFEST.read_text(encoding="utf-8"))
        option = manifest["userConfig"]["handoff_timing"]
        self.assertEqual("string", option["type"])
        self.assertEqual(["pre-compact", "threshold"], option["options"])
        self.assertEqual("pre-compact", option["default"])

    def test_threshold_detection_runs_only_in_threshold_timing(self) -> None:
        cache_dir = self.tmpdir / f"natsuume-context-cache-{os.getuid()}"
        cache_dir.mkdir()
        (cache_dir / f"{SESSION_ID}.json").write_text(
            json.dumps({"used_percentage": 80, "updated_at": int(time.time())}),
            encoding="utf-8",
        )
        payload = self.base_payload("PostToolUse", tool_name="Bash")
        self.assertEqual("", self.run_hook(DETECT, payload))
        self.env[TIMING_ENV] = "threshold"
        self.assertNotEqual("", self.run_hook(DETECT, payload))

    def test_hooks_are_registered_with_their_matchers(self) -> None:
        hooks = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]
        expected = {
            ("PreCompact", "auto", GATE.name),
            ("PostToolUse", "*", REQUEST.name),
            ("PostToolUseFailure", "*", REQUEST.name),
            ("PostModelSwitch", "*", FORGET_WINDOW.name),
            ("SessionStart", "resume", FORGET_WINDOW.name),
            ("SessionStart", "compact", INJECT.name),
        }
        registered = {
            (event, group.get("matcher"), handler["command"].rsplit("/", 1)[-1])
            for event, groups in hooks.items()
            for group in groups
            for handler in group["hooks"]
        }
        self.assertLessEqual(expected, registered)


if __name__ == "__main__":
    unittest.main()
