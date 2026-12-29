"""pre-merge-antigravity-review の merge gate と、それを支える hook の契約を検査する。

対象は `plugins/pre-merge-antigravity-review/hooks/` の 4 つの script と注入文である。

- `block-pre-merge.sh`: PR 番号と現在の head SHA に一致するローカル記録 (final) が無い
  `gh pr merge` を deny する。文書だけの PR は記録を求めない。判定できない状況は deny にする
- `block-bg-antigravity-wrapper.sh`: review wrapper を、antigravity-reviewer subagent の
  foreground の起動に限る
- `auto-mark.sh`: subagent の lifecycle を追い、wrapper が書いた仮の記録 (pending) を、report と
  HEAD を検証してから final に昇格する
- `inject-merge-order-rules.sh`: merge の前に reviewer を起動する規律を注入する

fake の `gh` を PATH の先頭に置き、実物の gh は起動しない。review の対象の repo は一時
ディレクトリに作る。agy は起動しない (wrapper の検査は test_pre_merge_antigravity_review.py)。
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
PLUGIN_DIR = ROOT / "plugins" / "pre-merge-antigravity-review"
HOOKS_DIR = PLUGIN_DIR / "hooks"
HOOKS_JSON = HOOKS_DIR / "hooks.json"
SCRIPTS_DIR = HOOKS_DIR / "scripts"
GATE = SCRIPTS_DIR / "block-pre-merge.sh"
WRAPPER_GUARD = SCRIPTS_DIR / "block-bg-antigravity-wrapper.sh"
AUTO_MARK = SCRIPTS_DIR / "auto-mark.sh"
INJECT = SCRIPTS_DIR / "inject-merge-order-rules.sh"
PROMPT = HOOKS_DIR / "prompts" / "merge-order-rules.md"
REVIEWER_AGENT = PLUGIN_DIR / "agents" / "antigravity-reviewer.md"

REVIEWER = "pre-merge-antigravity-review:antigravity-reviewer"
CODEX_REVIEWER = "pre-merge-cross-review:codex-reviewer"
LIFECYCLE_MATCHER = f"^{REVIEWER}$"
LAUNCH_PROMPT = (
    "current branch の PR の merge-base..head 差分に対して、agent body の契約に従い "
    "agy による review を 1 回実行し、parent-safe な markdown report を返してください。"
)

RECORD_PREFIX = ".claude-pre-merge-antigravity-"
FINAL_RECORD = f"{RECORD_PREFIX}reviewed"
PENDING_RECORD = f"{RECORD_PREFIX}reviewed.pending"
RESULT_FILE = f"{RECORD_PREFIX}result"
LAUNCH_PREFIX = f"{RECORD_PREFIX}launch-"
DONE_PREFIX = f"{RECORD_PREFIX}done-"
HANDBACK_PREFIX = f"{RECORD_PREFIX}handback-"
# pre-merge-cross-review の final。この gate は判断材料にしない。
CODEX_FINAL_RECORD = ".claude-pre-merge-codex-reviewed"

PR_NUMBER = 4817
OTHER_SHA = "fedcba0987654321fedcba0987654321fedcba09"
MERGE_COMMAND = f"gh pr merge {PR_NUMBER} --squash"
WRAPPER_NAME = "run-pre-merge-antigravity-review.sh"
WRAPPER_COMMAND = f'bash "${{CLAUDE_PLUGIN_ROOT}}/scripts/{WRAPPER_NAME}"'

PASS_REPORT = "# Antigravity Review\n\nStatus: pass\nFindings: 0"
FINDINGS_REPORT = "# Antigravity Review\n\nStatus: findings\n\n## Finding AGY-example"
FAILED_REPORT = "# Antigravity Review\n\nStatus: execution-failed\nExit status: 4"
SKIPPED_REPORT = "# Antigravity Review\n\nStatus: skipped\nReason: text-only changes"
CLOSING_MESSAGE = "report を親へ渡しました。"

PROMPT_SIZE_LIMIT = 6000

BASH = "/bin/bash" if Path("/bin/bash").exists() else shutil.which("bash")
SH = shutil.which("sh")
HAS_TOOLS = all(shutil.which(name) for name in ("bash", "git", "jq"))
# hook が使うコマンド。特定のコマンドだけが見つからない PATH を作るときに並べる。
HOOK_COMMANDS = (
    "bash",
    "cat",
    "dirname",
    "find",
    "gh",
    "git",
    "grep",
    "jq",
    "ln",
    "mktemp",
    "mv",
    "rm",
    "sed",
    "tr",
)

# 引数を記録し、`pr view` に設定された JSON を返す fake gh。
FAKE_GH_SCRIPT = r"""#!/bin/bash
here=$(cd "$(dirname "$0")" && pwd)
printf '%s\n' "$*" >> "$here/calls"
[ -f "$here/fail" ] && exit 1
cat "$here/payload.json"
"""


def git(cwd: Path, *args: str) -> str:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    environment.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=environment,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
    ).stdout.strip()


def commit_file(repo: Path, name: str, content: str) -> str:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    git(repo, "add", name)
    git(repo, "commit", "--quiet", "-m", f"change {name}")
    return git(repo, "rev-parse", "HEAD")


def init_repository(repo: Path) -> None:
    """master と refs/remotes/origin/master を作り、feature branch でコードを変える。"""
    repo.mkdir(parents=True)
    git(repo, "init", "--quiet", "--initial-branch=master")
    git(repo, "config", "user.name", "gate test")
    git(repo, "config", "user.email", "gate-test@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")
    commit_file(repo, "code.txt", "base\n")
    git(repo, "update-ref", "refs/remotes/origin/master", "HEAD")
    git(repo, "switch", "--quiet", "-c", "feature")
    commit_file(repo, "code.txt", "changed\n")


def record_content(head: str, pr: int = PR_NUMBER) -> str:
    return f"pr={pr}\nhead={head}\n"


def fenced_blocks(text: str) -> list[str]:
    """Markdown のコードブロックの中身を、行頭の字下げを除いて順に返す。"""
    blocks: list[str] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if line.strip().startswith("```"):
            if current is None:
                current = []
            else:
                blocks.append("\n".join(current))
                current = None
        elif current is not None:
            current.append(line.strip())
    return blocks


class HookHarness(unittest.TestCase):
    """一時 repo と fake gh を用意し、hook を payload 付きで実行する。"""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(os.path.realpath(temporary.name))
        self.repo = self.base / "repo"
        init_repository(self.repo)
        self.git_dir = self.repo / ".git"
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.bin = self.base / "bin"
        self.bin.mkdir()
        fake_gh = self.bin / "gh"
        fake_gh.write_text(FAKE_GH_SCRIPT, encoding="utf-8")
        fake_gh.chmod(0o755)
        self.set_pull_request()
        hook_tmpdir = self.base / "tmp"
        hook_tmpdir.mkdir()
        self.environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("GIT_")
        }
        self.environment.update(
            {
                "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
                "TMPDIR": str(hook_tmpdir),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
            }
        )

    def set_pull_request(self, **overrides: object) -> None:
        payload: dict[str, object] = {
            "number": PR_NUMBER,
            "headRefOid": self.head,
            "baseRefOid": git(self.repo, "rev-parse", "master"),
        }
        payload.update(overrides)
        (self.bin / "payload.json").write_text(
            json.dumps({k: v for k, v in payload.items() if v is not None}),
            encoding="utf-8",
        )

    def run_hook(
        self,
        script: Path,
        payload: dict | str,
        *,
        cwd: Path | None = None,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [str(BASH), str(script)],
            input=payload if isinstance(payload, str) else json.dumps(payload),
            cwd=str(cwd or self.repo),
            env=environment or self.environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            check=False,
            timeout=60,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        return result

    def assert_allowed(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual("", result.stdout, "通すときは何も出さない")

    def assert_denied(self, result: subprocess.CompletedProcess[str]) -> str:
        self.assertNotEqual("", result.stdout, "deny の出力が無い")
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual("PreToolUse", output["hookEventName"])
        self.assertEqual("deny", output["permissionDecision"])
        return output["permissionDecisionReason"]

    def environment_without(self, excluded: str) -> dict[str, str]:
        """excluded だけが見つからない PATH の環境。"""
        directory = self.base / f"without-{excluded}"
        if not directory.exists():
            directory.mkdir()
            for name in HOOK_COMMANDS:
                found = str(self.bin / "gh") if name == "gh" else shutil.which(name)
                if name != excluded and found:
                    (directory / name).symlink_to(found)
        return {**self.environment, "PATH": str(directory)}


@unittest.skipUnless(HAS_TOOLS, "bash・git・jq が必要")
class MergeGateTest(HookHarness):
    """block-pre-merge.sh の判定。"""

    def payload(self, command: str = MERGE_COMMAND, **overrides: object) -> dict:
        payload: dict = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "cwd": str(self.repo),
        }
        payload.update(overrides)
        return payload

    def gate(self, command: str = MERGE_COMMAND) -> subprocess.CompletedProcess[str]:
        return self.run_hook(GATE, self.payload(command))

    def write_final(self, content: str | None = None) -> Path:
        path = self.git_dir / FINAL_RECORD
        path.write_text(content or record_content(self.head), encoding="utf-8")
        return path

    def test_unrelated_commands_are_ignored(self) -> None:
        for command in (
            "git status",
            "gh pr view 123 --json state",
            "gh pr list --json mergeable",
        ):
            with self.subTest(command=command):
                self.assert_allowed(self.gate(command))

    def test_merge_without_a_record_is_denied_with_guidance(self) -> None:
        reason = self.assert_denied(self.gate())
        for literal in (REVIEWER, 'model="sonnet"', LAUNCH_PROMPT, self.head):
            with self.subTest(literal=literal):
                self.assertIn(literal, reason)
        self.assertNotIn(CODEX_REVIEWER, reason)

    def test_matching_record_passes_and_is_kept(self) -> None:
        final = self.write_final()
        for command in (MERGE_COMMAND, "gh pr merge --squash", "gh pr merge"):
            with self.subTest(command=command):
                self.assert_allowed(self.gate(command))
        self.assertEqual(record_content(self.head), final.read_text(encoding="utf-8"))

    def test_codex_record_does_not_satisfy_this_gate(self) -> None:
        (self.git_dir / CODEX_FINAL_RECORD).write_text(
            record_content(self.head), encoding="utf-8"
        )
        self.assert_denied(self.gate())

    def test_pending_record_alone_is_denied(self) -> None:
        (self.git_dir / PENDING_RECORD).write_text(
            record_content(self.head), encoding="utf-8"
        )
        self.assert_denied(self.gate())

    def test_record_for_another_pr_or_head_is_denied(self) -> None:
        self.write_final(record_content(self.head, pr=456))
        self.assertIn("456", self.assert_denied(self.gate()))
        self.write_final(record_content(OTHER_SHA))
        reason = self.assert_denied(self.gate())
        self.assertIn(OTHER_SHA, reason)
        self.assertIn(self.head, reason)

    def test_malformed_records_are_denied(self) -> None:
        for content in (
            f"head={self.head}\n",
            f"pr={PR_NUMBER}\nhead=deadbeef\n",
            f"pr={PR_NUMBER}\nhead={self.head}0\n",
            f"{record_content(self.head)}extra\n",
            "\n",
        ):
            with self.subTest(content=content):
                self.write_final(content)
                self.assert_denied(self.gate())

    def test_record_that_is_not_a_regular_file_is_denied(self) -> None:
        target = self.base / "record"
        target.write_text(record_content(self.head), encoding="utf-8")
        final = self.git_dir / FINAL_RECORD
        final.symlink_to(target)
        self.assert_denied(self.gate())
        final.unlink()
        final.mkdir()
        self.assert_denied(self.gate())

    def test_unsupported_flags_are_denied_even_with_a_record(self) -> None:
        self.write_final()
        for flags in (
            "--auto --squash",
            "--squash --admin",
            "--repo owner/other",
            "-R owner/other",
            "-dR owner/other",
            "-sd",
        ):
            with self.subTest(flags=flags):
                self.assert_denied(self.gate(f"gh pr merge {PR_NUMBER} {flags}"))

    def test_non_canonical_forms_are_denied_even_with_a_record(self) -> None:
        self.write_final()
        for command in (
            f"gh pr merge --squash {PR_NUMBER}",
            "gh pr merge my-branch --squash",
            f"{MERGE_COMMAND} && echo merged",
            f"cd other && {MERGE_COMMAND}",
            f"{MERGE_COMMAND} > /tmp/log",
            f"{MERGE_COMMAND} | tee /tmp/log",
            'gh pr merge --subject "merge it"',
            "gh pr merge $NUMBER",
            f"{MERGE_COMMAND}\n{MERGE_COMMAND}",
        ):
            with self.subTest(command=command):
                self.assert_denied(self.gate(command))

    def test_surrounding_separators_are_trimmed(self) -> None:
        self.write_final()
        for command in (f"\n{MERGE_COMMAND}\n", f"  {MERGE_COMMAND}; "):
            with self.subTest(command=command):
                self.assert_allowed(self.gate(command))

    def test_line_continuation_does_not_hide_the_merge(self) -> None:
        command = f"gh pr me\\\nrge {PR_NUMBER} --squash"
        self.assert_denied(self.gate(command))
        self.write_final()
        self.assert_allowed(self.gate(command))

    def test_text_only_pull_request_passes_without_a_record(self) -> None:
        git(self.repo, "switch", "--quiet", "-c", "docs", "master")
        self.head = commit_file(self.repo, "docs/guide.md", "guide\n")
        self.set_pull_request()
        self.assert_allowed(self.gate())
        self.head = commit_file(self.repo, "code.txt", "changed with the docs\n")
        self.set_pull_request()
        self.assert_denied(self.gate())

    def test_unusable_base_commit_falls_back_to_the_record(self) -> None:
        git(self.repo, "switch", "--quiet", "-c", "docs", "master")
        self.head = commit_file(self.repo, "docs/guide.md", "guide\n")
        for base_commit in (None, "-master", "refs/remotes/origin/master", OTHER_SHA):
            with self.subTest(base_commit=base_commit):
                self.set_pull_request(baseRefOid=base_commit)
                self.assert_denied(self.gate())

    def test_text_only_check_ignores_a_diverged_remote_tracking_ref(self) -> None:
        """base branch の force-push の後に fetch していない ref が PR のコードの commit を
        含んでいても、PR の base commit からの変更にコードがあれば記録を求める。"""
        git(self.repo, "update-ref", "refs/remotes/origin/master", "HEAD")
        self.head = commit_file(self.repo, "docs/guide.md", "guide\n")
        self.set_pull_request()
        self.assert_denied(self.gate())

    def test_pull_request_that_cannot_be_resolved_is_denied(self) -> None:
        self.write_final()
        for overrides in ({"number": None}, {"headRefOid": None}, {"headRefOid": "x"}):
            with self.subTest(overrides=overrides):
                self.set_pull_request(**overrides)
                self.assert_denied(self.gate())
        self.set_pull_request()
        (self.bin / "fail").touch()
        self.assert_denied(self.gate())

    def test_gh_is_used_only_to_read_the_pull_request(self) -> None:
        self.write_final()
        self.gate()
        self.gate("gh pr merge --squash")
        calls = self.bin / "calls"
        self.assertTrue(calls.is_file(), "gh を呼んでいない")
        self.assertEqual(
            [
                f"pr view {PR_NUMBER} --json number,headRefOid,baseRefOid",
                "pr view --json number,headRefOid,baseRefOid",
            ],
            calls.read_text(encoding="utf-8").splitlines(),
        )

    def test_payload_cwd_decides_the_repository(self) -> None:
        other = self.base / "other"
        init_repository(other)
        self.write_final()
        # hook プロセスの cwd に記録があっても、payload の cwd の repo に無ければ deny する。
        self.assert_denied(self.run_hook(GATE, self.payload(cwd=str(other))))
        self.assert_allowed(self.run_hook(GATE, self.payload(), cwd=other))

    def test_unusable_payload_cwd_is_denied(self) -> None:
        self.write_final()
        plain = self.base / "plain"
        plain.mkdir()
        for cwd in (None, "", "repo", str(self.base / "missing"), str(plain)):
            with self.subTest(cwd=cwd):
                self.assert_denied(self.run_hook(GATE, self.payload(cwd=cwd)))

    def test_linked_worktree_uses_its_own_record(self) -> None:
        worktree = self.base / "worktree"
        git(self.repo, "worktree", "add", "--quiet", "--detach", str(worktree))
        self.write_final()
        self.assert_denied(self.run_hook(GATE, self.payload(cwd=str(worktree))))
        own = Path(git(worktree, "rev-parse", "--absolute-git-dir")) / FINAL_RECORD
        own.write_text(record_content(self.head), encoding="utf-8")
        self.assert_allowed(self.run_hook(GATE, self.payload(cwd=str(worktree))))

    def test_missing_commands_are_denied(self) -> None:
        self.write_final()
        for name in ("jq", "gh"):
            with self.subTest(name=name):
                environment = self.environment_without(name)
                result = self.run_hook(GATE, self.payload(), environment=environment)
                self.assertIn(name, self.assert_denied(result))
                unrelated = self.payload("printf hello")
                self.assert_allowed(
                    self.run_hook(GATE, unrelated, environment=environment)
                )

    def test_malformed_payload_is_denied_only_with_a_merge_shape(self) -> None:
        self.assert_denied(
            self.run_hook(GATE, '{"tool_input": {"command": "gh pr merge 1"')
        )
        self.assert_allowed(
            self.run_hook(GATE, '{"tool_input": {"command": "printf hello"')
        )


@unittest.skipUnless(HAS_TOOLS, "bash・git・jq が必要")
class WrapperGuardTest(HookHarness):
    """block-bg-antigravity-wrapper.sh の判定。"""

    def guard(
        self,
        command: str = WRAPPER_COMMAND,
        *,
        agent_type: str | None = REVIEWER,
        background: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        payload: dict = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": command, "run_in_background": background},
        }
        if agent_type is not None:
            payload["agent_type"] = agent_type
        return self.run_hook(WRAPPER_GUARD, payload)

    def test_reviewer_may_run_the_wrapper_in_the_foreground(self) -> None:
        for command in (
            WRAPPER_COMMAND,
            f"{WRAPPER_COMMAND} 2>&1",
            f"cd /repo && {WRAPPER_COMMAND}",
        ):
            with self.subTest(command=command):
                self.assert_allowed(self.guard(command))

    def test_other_callers_are_denied(self) -> None:
        for agent_type in (None, "general-purpose", CODEX_REVIEWER, f"{REVIEWER}x"):
            with self.subTest(agent_type=agent_type):
                reason = self.assert_denied(self.guard(agent_type=agent_type))
                self.assertIn(REVIEWER, reason)

    def test_background_and_pipeline_are_denied_for_the_reviewer(self) -> None:
        self.assert_denied(self.guard(background=True))
        for command in (f"{WRAPPER_COMMAND} &", f"{WRAPPER_COMMAND} | tee log"):
            with self.subTest(command=command):
                self.assert_denied(self.guard(command))

    def test_line_continuation_does_not_hide_the_wrapper(self) -> None:
        command = "bash /p/scripts/run-pre-merge-antigravity-\\\nreview.sh"
        self.assert_denied(self.guard(command, agent_type=None))

    def test_unrelated_commands_are_ignored(self) -> None:
        for command in (
            "echo hello",
            "bash /p/hooks/scripts/run-pre-merge-codex-review.sh",
            "bash /p/scripts/run-antigravity-advisor.sh request.md",
        ):
            with self.subTest(command=command):
                self.assert_allowed(self.guard(command, agent_type=None))

    def test_commands_in_the_agent_definition_are_allowed(self) -> None:
        """agent 本文のコードブロックのうち wrapper 名を含むものを、すべて reviewer が
        実行できる。"""
        commands = [
            block
            for block in fenced_blocks(REVIEWER_AGENT.read_text(encoding="utf-8"))
            if WRAPPER_NAME in block
        ]
        self.assertGreaterEqual(len(commands), 2, "起動と、wrapper の列挙がある")
        for command in commands:
            with self.subTest(command=command):
                self.assert_allowed(self.guard(command))

    def test_missing_jq_is_ignored(self) -> None:
        payload = {"tool_name": "Bash", "tool_input": {"command": WRAPPER_COMMAND}}
        self.assert_allowed(
            self.run_hook(
                WRAPPER_GUARD, payload, environment=self.environment_without("jq")
            )
        )


@unittest.skipUnless(HAS_TOOLS, "bash・git・jq が必要")
class AutoMarkTest(HookHarness):
    """auto-mark.sh による記録の昇格と破棄。"""

    AGENT_ID = "a1b2c3d4"

    def record(self, name: str) -> Path:
        return self.git_dir / name

    def launch_record(self, agent_id: str = AGENT_ID) -> Path:
        return self.record(f"{LAUNCH_PREFIX}{agent_id}")

    def done_record(self, agent_id: str = AGENT_ID) -> Path:
        return self.record(f"{DONE_PREFIX}{agent_id}")

    def handback_record(self, agent_id: str = AGENT_ID) -> Path:
        return self.record(f"{HANDBACK_PREFIX}{agent_id}")

    def write_pending(self, content: str | None = None) -> Path:
        pending = self.record(PENDING_RECORD)
        pending.write_text(content or record_content(self.head), encoding="utf-8")
        return pending

    def event(self, name: str, **fields: object) -> None:
        payload: dict = {
            "hook_event_name": name,
            "agent_id": self.AGENT_ID,
            "agent_type": REVIEWER,
        }
        payload.update(fields)
        self.run_hook(AUTO_MARK, payload)

    def start(self, **fields: object) -> None:
        self.event("SubagentStart", **fields)

    def stop(self, message: object, **fields: object) -> None:
        self.event(
            "SubagentStop",
            **{
                "stop_hook_active": False,
                "last_assistant_message": message,
                **fields,
            },
        )

    def handback(self, message: object, **fields: object) -> None:
        self.event(
            "PostToolUse",
            **{
                "tool_name": "SubagentHandback",
                "tool_input": {"message": message},
                "tool_response": {"success": True},
                **fields,
            },
        )

    def assert_promoted(self) -> None:
        final = self.record(FINAL_RECORD)
        self.assertTrue(final.is_file(), "final に昇格していない")
        self.assertEqual(record_content(self.head), final.read_text(encoding="utf-8"))
        self.assertFalse(self.record(PENDING_RECORD).exists())

    def assert_discarded(self) -> None:
        self.assertFalse(self.record(FINAL_RECORD).exists(), "final を書いている")
        self.assertFalse(self.record(PENDING_RECORD).exists(), "pending が残っている")

    def test_start_records_the_head(self) -> None:
        self.start()
        launch = self.launch_record()
        self.assertTrue(launch.is_file(), "launch の記録が無い")
        self.assertEqual(self.head, launch.read_text(encoding="utf-8").strip())

    def test_start_does_not_replace_existing_records(self) -> None:
        self.launch_record().write_text(OTHER_SHA, encoding="utf-8")
        self.start()
        self.assertEqual(OTHER_SHA, self.launch_record().read_text(encoding="utf-8"))
        self.done_record("finished").write_text(self.head, encoding="utf-8")
        self.start(agent_id="finished")
        self.assertFalse(self.launch_record("finished").exists())

    def test_start_prunes_only_its_own_stale_records(self) -> None:
        two_days_ago = time.time() - 2 * 24 * 60 * 60
        stale = [self.launch_record("old"), self.handback_record("old")]
        # done の記録と、pre-merge-cross-review の記録は古くても残す。
        kept_old = [
            self.done_record("old"),
            self.record(".claude-pre-merge-launch-old"),
            self.record(".claude-pre-merge-handback-old"),
        ]
        recent = self.launch_record("recent")
        for path in (*stale, *kept_old, recent):
            path.write_text("x", encoding="utf-8")
        for path in (*stale, *kept_old):
            os.utime(path, (two_days_ago, two_days_ago))
        self.start()
        self.assertEqual([], [path.name for path in stale if path.exists()])
        self.assertEqual(
            [], [path.name for path in (*kept_old, recent) if not path.exists()]
        )

    def test_stop_with_a_valid_report_promotes(self) -> None:
        for index, report in enumerate((PASS_REPORT, FINDINGS_REPORT)):
            with self.subTest(report=report):
                agent_id = f"valid{index}"
                self.record(FINAL_RECORD).unlink(missing_ok=True)
                self.start(agent_id=agent_id)
                self.write_pending()
                self.stop(report, agent_id=agent_id)
                self.assert_promoted()
                self.assertFalse(self.launch_record(agent_id).exists())
                self.assertTrue(self.done_record(agent_id).exists())

    def test_handback_before_stop_promotes(self) -> None:
        self.start()
        self.write_pending()
        self.handback(FINDINGS_REPORT)
        self.assertTrue(self.handback_record().is_file(), "handback の記録が無い")
        self.assertEqual(
            "findings", self.handback_record().read_text(encoding="utf-8")
        )
        self.stop(CLOSING_MESSAGE)
        self.assert_promoted()
        self.assertFalse(self.handback_record().exists())

    def test_handback_after_stop_changes_nothing(self) -> None:
        self.start()
        self.write_pending()
        self.stop(PASS_REPORT)
        self.handback(PASS_REPORT)
        self.assert_promoted()
        self.assertFalse(self.handback_record().exists())

    def test_handback_result_wins_over_the_last_message(self) -> None:
        self.start()
        self.write_pending()
        self.handback(FAILED_REPORT)
        self.stop(PASS_REPORT)
        self.assert_discarded()

    def test_duplicate_handback_is_invalid(self) -> None:
        self.start()
        self.write_pending()
        self.handback(PASS_REPORT)
        self.handback(PASS_REPORT)
        self.stop(PASS_REPORT)
        self.assert_discarded()

    def test_undelivered_handback_is_not_recorded(self) -> None:
        self.start()
        for response in ({"success": False}, '{"success": false}'):
            with self.subTest(response=response):
                self.handback(PASS_REPORT, tool_response=response)
                self.assertFalse(self.handback_record().exists())

    def test_reports_without_a_valid_status_are_discarded(self) -> None:
        for index, report in enumerate(
            (
                FAILED_REPORT,
                SKIPPED_REPORT,
                "# Antigravity Review\n\nFindings: 0",
                "Status: pass\nStatus: findings",
                "Status: pass\nStatus: unknown",
                "Status: ok",
                None,
                {"Status": "pass"},
            )
        ):
            with self.subTest(report=report):
                agent_id = f"invalid{index}"
                self.start(agent_id=agent_id)
                self.write_pending()
                self.stop(report, agent_id=agent_id)
                self.assert_discarded()

    def test_head_that_moved_during_the_review_is_discarded(self) -> None:
        self.start()
        self.head = commit_file(self.repo, "code.txt", "moved\n")
        self.write_pending()
        self.stop(PASS_REPORT)
        self.assert_discarded()

    def test_unusable_pending_is_discarded(self) -> None:
        for index, content in enumerate(
            (
                record_content(OTHER_SHA),
                f"head={self.head}\n",
                "pr=x\nhead=y\n",
                f"{record_content(self.head)}extra\n",
            )
        ):
            with self.subTest(content=content):
                agent_id = f"pending{index}"
                self.start(agent_id=agent_id)
                self.write_pending(content)
                self.stop(PASS_REPORT, agent_id=agent_id)
                self.assert_discarded()
        target = self.base / "record"
        target.write_text(record_content(self.head), encoding="utf-8")
        self.start(agent_id="symlink")
        pending = self.record(PENDING_RECORD)
        pending.unlink(missing_ok=True)
        pending.symlink_to(target)
        self.stop(PASS_REPORT, agent_id="symlink")
        self.assertFalse(self.record(FINAL_RECORD).exists())
        self.assertFalse(pending.is_symlink())

    def test_stop_removes_the_result_file(self) -> None:
        result_file = self.record(RESULT_FILE)
        for index, report in enumerate((PASS_REPORT, FAILED_REPORT)):
            with self.subTest(report=report):
                agent_id = f"result{index}"
                self.start(agent_id=agent_id)
                self.write_pending()
                result_file.write_text("exit=0\nStatus: pass\n", encoding="utf-8")
                self.stop(report, agent_id=agent_id, stop_hook_active=True)
                self.assertTrue(result_file.exists(), "途中の stop では消さない")
                self.stop(report, agent_id=agent_id)
                self.assertFalse(result_file.exists())
        # 再開した subagent の終了では、起動し直した review の結果を消さない。
        result_file.write_text("exit=0\nStatus: pass\n", encoding="utf-8")
        for agent_id in ("result0", "unknown"):
            with self.subTest(agent_id=agent_id):
                self.stop(PASS_REPORT, agent_id=agent_id)
                self.assertTrue(result_file.exists())

    def test_intermediate_stop_consumes_nothing(self) -> None:
        self.start()
        pending = self.write_pending()
        self.stop(PASS_REPORT, stop_hook_active=True)
        self.assertTrue(pending.exists())
        self.assertTrue(self.launch_record().exists())
        self.assertFalse(self.record(FINAL_RECORD).exists())
        self.stop(PASS_REPORT)
        self.assert_promoted()

    def test_stop_without_a_launch_record_is_discarded(self) -> None:
        self.write_pending()
        self.stop(PASS_REPORT)
        self.assert_discarded()

    def test_resumed_agent_cannot_promote_again(self) -> None:
        self.start()
        self.stop(FAILED_REPORT)
        self.start()
        self.assertFalse(self.launch_record().exists())
        # launch の記録を消せずに残った場合も、done の記録があれば昇格しない。
        self.launch_record().write_text(self.head, encoding="utf-8")
        self.write_pending()
        self.handback(PASS_REPORT)
        self.assertFalse(self.handback_record().exists())
        self.stop(PASS_REPORT)
        self.assert_discarded()

    def test_final_record_survives_later_failures(self) -> None:
        final = self.record(FINAL_RECORD)
        final.write_text(record_content(self.head), encoding="utf-8")
        self.stop(PASS_REPORT)
        self.start(agent_id="later")
        self.write_pending()
        self.stop(FAILED_REPORT, agent_id="later")
        self.assertEqual(record_content(self.head), final.read_text(encoding="utf-8"))

    def test_launch_failure_discards_only_this_reviewers_pending(self) -> None:
        pending = self.write_pending()
        failure = {"tool_name": "Agent", "agent_type": None, "agent_id": None}
        self.event(
            "PostToolUseFailure",
            **failure,
            tool_input={"subagent_type": CODEX_REVIEWER},
        )
        self.assertTrue(pending.exists())
        self.event(
            "PostToolUseFailure", **failure, tool_input={"subagent_type": REVIEWER}
        )
        self.assertFalse(pending.exists())

    def test_other_agents_and_bad_agent_ids_touch_nothing(self) -> None:
        pending = self.write_pending()
        for fields in (
            {"agent_type": CODEX_REVIEWER},
            {"agent_id": "../escape"},
            {"agent_id": ""},
        ):
            with self.subTest(fields=fields):
                self.start(**fields)
                self.handback(PASS_REPORT, **fields)
                self.stop(PASS_REPORT, **fields)
        self.assertTrue(pending.exists())
        self.assertEqual(
            [PENDING_RECORD],
            sorted(path.name for path in self.git_dir.glob(f"{RECORD_PREFIX}*")),
        )

    def test_payload_cwd_decides_the_repository(self) -> None:
        other = self.base / "other"
        init_repository(other)
        payload = {
            "hook_event_name": "SubagentStart",
            "agent_id": self.AGENT_ID,
            "agent_type": REVIEWER,
            "cwd": str(self.repo),
        }
        self.run_hook(AUTO_MARK, payload, cwd=other)
        self.assertTrue(self.launch_record().is_file())
        self.assertEqual([], list((other / ".git").glob(f"{RECORD_PREFIX}*")))

    def test_environment_failures_are_silent(self) -> None:
        payload = {
            "hook_event_name": "SubagentStart",
            "agent_id": self.AGENT_ID,
            "agent_type": REVIEWER,
        }
        plain = self.base / "plain"
        plain.mkdir()
        self.assert_allowed(self.run_hook(AUTO_MARK, payload, cwd=plain))
        self.assert_allowed(
            self.run_hook(
                AUTO_MARK, payload, environment=self.environment_without("jq")
            )
        )

    def test_lifecycle_records_let_the_gate_pass(self) -> None:
        """昇格した記録を gate が受け付け、commit を足すと受け付けなくなる。"""
        merge = {
            "tool_name": "Bash",
            "tool_input": {"command": MERGE_COMMAND},
            "cwd": str(self.repo),
        }
        self.start()
        self.write_pending()
        self.assert_denied(self.run_hook(GATE, merge))
        self.stop(PASS_REPORT)
        self.assert_allowed(self.run_hook(GATE, merge))
        self.head = commit_file(self.repo, "code.txt", "after the review\n")
        self.set_pull_request()
        self.assert_denied(self.run_hook(GATE, merge))


class InjectMergeOrderRulesTest(unittest.TestCase):
    """inject-merge-order-rules.sh と注入文。"""

    def run_script(
        self, script: Path, environment: dict[str, str] | None = None
    ) -> str:
        result = subprocess.run(
            [str(SH), str(script)],
            input='{"hook_event_name": "SessionStart"}',
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        return result.stdout

    @unittest.skipUnless(shutil.which("jq"), "jq が必要")
    def test_injects_the_whole_prompt(self) -> None:
        output = self.run_script(INJECT)
        self.assertNotEqual("", output, "注入文を出していない")
        hook_output = json.loads(output)["hookSpecificOutput"]
        self.assertEqual("SessionStart", hook_output["hookEventName"])
        self.assertEqual(
            PROMPT.read_text(encoding="utf-8").rstrip("\n"),
            hook_output["additionalContext"],
        )

    def test_missing_jq_or_prompt_prints_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            tools = base / "bin"
            tools.mkdir()
            for name in ("cat", "dirname"):
                (tools / name).symlink_to(str(shutil.which(name)))
            self.assertEqual("", self.run_script(INJECT, {"PATH": str(tools)}))
            hooks = base / "hooks"
            shutil.copytree(HOOKS_DIR, hooks)
            prompt = hooks / "prompts" / PROMPT.name
            script = hooks / "scripts" / INJECT.name
            prompt.write_text("", encoding="utf-8")
            self.assertEqual("", self.run_script(script))
            prompt.unlink()
            self.assertEqual("", self.run_script(script))

    def test_prompt_contract(self) -> None:
        text = PROMPT.read_text(encoding="utf-8")
        self.assertLessEqual(len(text.encode("utf-16-le")) // 2, PROMPT_SIZE_LIMIT)
        for literal in (
            REVIEWER,
            CODEX_REVIEWER,
            'model: "sonnet"',
            LAUNCH_PROMPT,
            "`gh pr merge` を実行する前に",
            "working tree が clean",
            "head SHA ごとに 1 回",
            "completion notification",
            "work tree のファイルと git の状態を変更しない",
            "`Status: skipped`",
            "`Status: execution-failed`",
            "並列に起動",
            "--delete-branch",
            "AskUserQuestion",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, text)


class HooksManifestTest(unittest.TestCase):
    """hooks.json の matcher と、配布する lib。"""

    def test_matchers(self) -> None:
        hooks = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(
            {
                "SessionStart": [None],
                "PreToolUse": ["Bash"],
                "SubagentStart": [LIFECYCLE_MATCHER],
                "PostToolUse": ["^SubagentHandback$"],
                "SubagentStop": [LIFECYCLE_MATCHER],
                "PostToolUseFailure": ["Agent|Task"],
            },
            {
                event: [group.get("matcher") for group in groups]
                for event, groups in hooks.items()
            },
        )

    def test_lib_files(self) -> None:
        self.assertEqual(
            ["markers.sh", "text-paths.sh"],
            sorted(path.name for path in (SCRIPTS_DIR / "lib").iterdir()),
        )


if __name__ == "__main__":
    unittest.main()
