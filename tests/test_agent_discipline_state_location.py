"""配送済みマーカーの置き場所の契約テスト (#574)。

agent-discipline の hook は、配送済みマーカーをユーザーごとの場所に置く。

- ``<base>/state/``: inject-auto.sh / inject-rules-part.sh / inject-temporary.sh の配送済み
  マーカー。inject-always.sh が SessionStart で消す
- ``<base>/markers/``: check-uncommitted-on-session-start.sh の session 初回のチェック済み
  マーカー

``<base>`` は ``${XDG_STATE_HOME}/agent-discipline``。``XDG_STATE_HOME`` が空か相対パスなら
``$HOME/.local/state/agent-discipline`` を使う。``HOME`` も空か相対パスのとき、またはディレクトリ
を作れないときは、各スクリプトがマーカーを使えない場合の挙動に従う。

- inject-auto.sh / inject-rules-part.sh: 毎回配送する
- inject-temporary.sh: SessionStart では全件配送し、UserPromptSubmit では何もしない
- check-uncommitted-on-session-start.sh: 警告しない
- inject-always.sh: マーカーを消さない (本文の配送は続ける)

新しく作るディレクトリは実行ユーザーだけが読み書きできる権限にし、``TMPDIR`` 配下にはマーカー
を置かない。置き場所は再起動で消えないため、inject-always.sh が SessionStart のたびに、
``state/`` と ``markers/`` の直下にある自分の名前のファイル (``delivered-*`` と ``*.checked``) の
うち、更新から 7 日より経ったものを消す。使用中の session のマーカーを消さないよう、
check-uncommitted-on-session-start.sh はマーカーがあるときに更新時刻を新しくする。書き込めても中に
入れない (実行権限の無い) ディレクトリは、作れない場合と同じく使わない。lint-payload-size.sh は、
``TMPDIR`` が相対パスでも実際のホームのマーカーを読み書きしない。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "plugins" / "agent-discipline"
SESSION_ID = "state-location-session"
DAY = 24 * 60 * 60


class StateLocationTest(unittest.TestCase):
    def setUp(self) -> None:
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        self.temp = Path(tempdir.name)
        self.tmpdir = self.temp / "tmp"
        self.home = self.temp / "home"
        self.state_home = self.temp / "state-home"
        self.work = self.temp / "work"
        for directory in (self.tmpdir, self.home, self.work):
            directory.mkdir()
        # 暫定ルールの配送を確かめるため、plugin を複製して暫定ルールを 1 つだけ置く。
        self.plugin = self.temp / "agent-discipline"
        shutil.copytree(PLUGIN_DIR, self.plugin)
        temporary = self.plugin / "hooks" / "prompts" / "temporary"
        for prompt in temporary.glob("*.md"):
            prompt.unlink()
        (temporary / "10-rule.md").write_text("temporary rule\n", encoding="utf-8")

    def env(self, **overrides: str | None) -> dict[str, str]:
        env = {
            **os.environ,
            "TMPDIR": str(self.tmpdir),
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.state_home),
        }
        for key, value in overrides.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        return env

    def run_script(
        self, name: str, payload: dict[str, str], *args: str, env: dict[str, str]
    ) -> str:
        # 相対パスの HOME などで作業ディレクトリに書き込まないことも確かめるため、
        # リポジトリではなく一時ディレクトリを作業ディレクトリにする。
        result = subprocess.run(
            ["/bin/bash", str(self.plugin / "hooks" / "scripts" / name), *args],
            cwd=self.work,
            env=env,
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        return result.stdout

    def auto_prompt(self, env: dict[str, str]) -> str:
        return self.run_script(
            "inject-auto.sh",
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": SESSION_ID,
                "permission_mode": "auto",
            },
            env=env,
        )

    def make_dirty_repo(self) -> Path:
        repo = self.temp / "repo"
        repo.mkdir()
        subprocess.run(
            ["git", "init", "-q", str(repo)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        (repo / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
        return repo

    def uncommitted_check(self, env: dict[str, str]) -> str:
        return self.run_script(
            "check-uncommitted-on-session-start.sh",
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": SESSION_ID,
                "permission_mode": "auto",
                "cwd": str(self.make_dirty_repo()),
            },
            env=env,
        )

    def assert_private(self, path: Path) -> None:
        mode = stat.S_IMODE(path.stat().st_mode)
        self.assertEqual(0, mode & 0o077, f"{path}: {oct(mode)}")

    def assert_no_files_under(self, path: Path) -> None:
        files = [p for p in path.rglob("*") if not p.is_dir()] if path.exists() else []
        self.assertEqual([], files)

    # ------------------------------------------------------------------
    # 置き場所
    # ------------------------------------------------------------------

    def test_delivery_markers_are_placed_under_xdg_state_home(self) -> None:
        env = self.env()
        self.assertIn("additionalContext", self.auto_prompt(env))
        base = self.state_home / "agent-discipline"
        self.assertTrue((base / "state" / f"delivered-auto-{SESSION_ID}").is_file())
        self.assert_private(base)
        self.assert_private(base / "state")
        self.assertEqual("", self.auto_prompt(env))
        self.assert_no_files_under(self.tmpdir)

    def test_uncommitted_marker_is_placed_under_xdg_state_home(self) -> None:
        self.assertIn("additionalContext", self.uncommitted_check(self.env()))
        markers = self.state_home / "agent-discipline" / "markers"
        self.assertTrue((markers / f"{SESSION_ID}.checked").is_file())
        self.assert_private(markers)
        self.assert_no_files_under(self.tmpdir)

    def test_empty_or_relative_xdg_state_home_falls_back_to_home(self) -> None:
        for value in ("", "relative/state"):
            with self.subTest(xdg_state_home=value):
                self.setUp()
                self.assertIn("additionalContext", self.auto_prompt(self.env(XDG_STATE_HOME=value)))
                marker = (
                    self.home / ".local" / "state" / "agent-discipline" / "state"
                    / f"delivered-auto-{SESSION_ID}"
                )
                self.assertTrue(marker.is_file())
                self.assert_no_files_under(self.work)

    # ------------------------------------------------------------------
    # 使える置き場所が無い、または作れない
    # ------------------------------------------------------------------

    def unusable_envs(self) -> dict[str, dict[str, str]]:
        # XDG_STATE_HOME を通常のファイルにすると、その下にディレクトリを作れない。
        blocked = self.temp / "blocked"
        blocked.write_text("not a directory\n", encoding="utf-8")
        return {
            "no-home": self.env(XDG_STATE_HOME=None, HOME=None),
            "empty-home": self.env(XDG_STATE_HOME="", HOME=""),
            "relative-home": self.env(XDG_STATE_HOME=None, HOME="relative-home"),
            "uncreatable": self.env(XDG_STATE_HOME=str(blocked)),
            "unsearchable": self.env(XDG_STATE_HOME=str(self.unsearchable_state_home())),
        }

    def unsearchable_state_home(self) -> Path:
        """state/ と markers/ が書込可能だが実行権限の無い (中に入れない) 置き場所を作る。"""
        state_home = self.temp / "unsearchable"
        base = state_home / "agent-discipline"
        for name in ("state", "markers"):
            directory = base / name
            directory.mkdir(parents=True, exist_ok=True)
            directory.chmod(0o600)
            self.addCleanup(directory.chmod, 0o700)
        return state_home

    def test_unusable_location_delivers_every_time(self) -> None:
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": SESSION_ID}
        for name, env in self.unusable_envs().items():
            with self.subTest(case=name):
                for _ in range(2):
                    self.assertIn("additionalContext", self.auto_prompt(env))
                    output = self.run_script("inject-rules-part.sh", payload, "2", env=env)
                    self.assertIn("additionalContext", output)
                self.assert_no_files_under(self.work)
                self.assert_no_files_under(self.tmpdir)

    def test_unusable_location_keeps_temporary_rules_on_session_start_only(self) -> None:
        for name, env in self.unusable_envs().items():
            with self.subTest(case=name):
                session_start = self.run_script(
                    "inject-temporary.sh",
                    {"hook_event_name": "SessionStart", "session_id": SESSION_ID},
                    env=env,
                )
                self.assertEqual(
                    "temporary rule",
                    json.loads(session_start)["hookSpecificOutput"]["additionalContext"],
                )
                prompt = self.run_script(
                    "inject-temporary.sh",
                    {"hook_event_name": "UserPromptSubmit", "session_id": SESSION_ID},
                    env=env,
                )
                self.assertEqual("", prompt)

    def test_unusable_location_silences_uncommitted_check(self) -> None:
        for name, env in self.unusable_envs().items():
            with self.subTest(case=name):
                self.setUp()
                self.assertEqual("", self.uncommitted_check(env))

    def test_unusable_location_still_delivers_session_start_rules(self) -> None:
        payload = {"hook_event_name": "SessionStart", "session_id": SESSION_ID}
        for name, env in self.unusable_envs().items():
            with self.subTest(case=name):
                self.assertIn(
                    "additionalContext", self.run_script("inject-always.sh", payload, env=env)
                )

    # ------------------------------------------------------------------
    # 古いマーカーの削除
    # ------------------------------------------------------------------

    def test_uncommitted_check_keeps_the_marker_of_a_session_in_use_fresh(self) -> None:
        # 使用中の session のチェック済みマーカーを古いマーカーとして消さないため、
        # マーカーがあるとき (2 回目以降のプロンプト) に更新時刻を新しくする。
        env = self.env()
        self.assertIn("additionalContext", self.uncommitted_check(env))
        marker = self.state_home / "agent-discipline" / "markers" / f"{SESSION_ID}.checked"
        old = time.time() - 8 * DAY
        os.utime(marker, (old, old))
        shutil.rmtree(self.temp / "repo")
        self.assertEqual("", self.uncommitted_check(env))
        self.assertGreater(marker.stat().st_mtime, time.time() - DAY)
        self.run_script(
            "inject-always.sh",
            {"hook_event_name": "SessionStart", "session_id": "other-session"},
            env=env,
        )
        self.assertTrue(marker.is_file())

    def test_lint_with_relative_tmpdir_does_not_touch_the_real_state(self) -> None:
        # lint は TMPDIR 配下にケースごとの XDG_STATE_HOME を作る。TMPDIR が相対パスでも、
        # 実際のホーム (ここでは隔離した HOME) の置き場所を読み書きしない。
        # lint はリポジトリのルートから実行する。TMPDIR には、リポジトリの外の一時ディレクトリを
        # 指す相対パスを渡す。
        relative_tmp = self.work / "relative-tmp"
        relative_tmp.mkdir()
        env = self.env(TMPDIR=os.path.relpath(relative_tmp, ROOT), XDG_STATE_HOME=None)
        result = subprocess.run(
            ["bash", str(PLUGIN_DIR / "scripts" / "lint-payload-size.sh")],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertFalse((self.home / ".local" / "state" / "agent-discipline").exists())

    def test_session_start_prunes_only_old_own_markers(self) -> None:
        base = self.state_home / "agent-discipline"
        state = base / "state"
        markers = base / "markers"
        state.mkdir(parents=True)
        markers.mkdir()
        old = time.time() - 8 * DAY
        recent = time.time() - 6 * DAY

        def touch(path: Path, mtime: float) -> Path:
            if not path.exists():
                path.write_text("", encoding="utf-8")
            os.utime(path, (mtime, mtime))
            return path

        pruned = [
            touch(state / "delivered-rules-2-old-session", old),
            touch(state / "delivered-temporary-old-session", old),
            touch(markers / "old-session.checked", old),
        ]
        kept = [
            touch(state / "delivered-auto-recent-session", recent),
            touch(markers / "recent-session.checked", recent),
            touch(state / "unrelated.txt", old),
            touch(markers / "unrelated.txt", old),
            touch(base / "delivered-rules-2-outside", old),
        ]
        nested = state / "delivered-nested"
        nested.mkdir()
        touch(nested / "delivered-rules-2-deep", old)
        os.utime(nested, (old, old))
        kept.append(nested / "delivered-rules-2-deep")

        output = self.run_script(
            "inject-always.sh",
            {"hook_event_name": "SessionStart", "session_id": "other-session"},
            env=self.env(),
        )
        self.assertIn("additionalContext", output)
        for path in pruned:
            self.assertFalse(path.exists(), path)
        for path in kept:
            self.assertTrue(path.exists(), path)


if __name__ == "__main__":
    unittest.main()
