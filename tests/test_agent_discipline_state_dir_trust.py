"""配送済みマーカーを置く一時ディレクトリを、実行ユーザーだけのものに限る契約のテスト (#574)。

agent-discipline の hook は、配送済みマーカーを ``${TMPDIR:-/tmp}`` 配下の次のディレクトリに置く。

- ``agent-discipline-state``: inject-auto.sh / inject-rules-part.sh / inject-temporary.sh が
  マーカーを読み書きし、inject-always.sh が SessionStart で消す
- ``agent-discipline-markers``: check-uncommitted-on-session-start.sh が session 初回の
  チェック済みマーカーを置く

``/tmp`` を他のユーザーと共有するホストでは、他のユーザーが先に作ったディレクトリを使うと、
マーカーで配送を止められたり、リンクを辿って実行ユーザーのファイルを書き換えられたりする。
そのため、次をすべて満たすディレクトリだけをマーカーに使う。

- symlink ではないディレクトリである
- 実行ユーザーが所有している
- グループとその他のユーザーが書き込めない

満たさないときは、各スクリプトがマーカーを使えない場合の挙動に従う。

- inject-auto.sh / inject-rules-part.sh: 毎回配送する
- inject-temporary.sh: SessionStart では配送し、UserPromptSubmit では何もしない
- check-uncommitted-on-session-start.sh: 警告しない
- inject-always.sh: マーカーを消さない (本文の配送は続ける)

新しく作るディレクトリは、実行ユーザーだけが読み書きできる権限 (700) にする。実行ユーザーが
所有し、グループやその他のユーザーが書き込めるディレクトリ (旧版が umask のまま作ったもの) は、
書き込めた間に他のユーザーが置いたかもしれない中身を信頼せず、ディレクトリごと退けて 700 で
作り直してから使う (中にあった自分のマーカーも失うので、多く配送されうる)。作り直せないときは
使わない。他のユーザーが所有するディレクトリは root 権限なしには作れないため、``PATH`` の先頭に
置いた偽の ``ls`` で ``ls -ldn`` の uid を差し替えて確かめる。作り直せない場合は偽の ``mv`` で
確かめる。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "plugins" / "agent-discipline"
SESSION_ID = "state-dir-trust-session"
STATE_DIR_NAME = "agent-discipline-state"
MARKERS_DIR_NAME = "agent-discipline-markers"

# 信頼できないディレクトリの作り方 (他のユーザーが所有するディレクトリはテストで作れない)。
UNTRUSTED_KINDS = ("symlink",)


class StateDirTrustTest(unittest.TestCase):
    def setUp(self) -> None:
        self.reset_env()

    def reset_env(self) -> None:
        """隔離した TMPDIR と plugin の複製を作り直す (後片付けは addCleanup で行う)。"""
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        self.temp = Path(tempdir.name)
        self.tmpdir = self.temp / "tmp"
        self.tmpdir.mkdir()
        # 暫定ルールの配送を確かめるため、plugin を複製して暫定ルールを 1 つだけ置く。
        self.plugin = self.temp / "agent-discipline"
        shutil.copytree(PLUGIN_DIR, self.plugin)
        temporary = self.plugin / "hooks" / "prompts" / "temporary"
        for prompt in temporary.glob("*.md"):
            prompt.unlink()
        (temporary / "10-rule.md").write_text("temporary rule\n", encoding="utf-8")

    def script(self, name: str) -> Path:
        return self.plugin / "hooks" / "scripts" / name

    def run_script(
        self,
        name: str,
        payload: dict[str, str],
        *args: str,
        cwd: Path = ROOT,
        path_prefix: Path | None = None,
    ) -> str:
        env = {**os.environ, "TMPDIR": str(self.tmpdir)}
        if path_prefix is not None:
            env["PATH"] = f"{path_prefix}{os.pathsep}{env['PATH']}"
        result = subprocess.run(
            ["/bin/bash", str(self.script(name)), *args],
            cwd=cwd,
            env=env,
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        return result.stdout

    def make_untrusted_dir(self, name: str, kind: str) -> Path:
        """信頼できないディレクトリを作り、マーカーが置かれうる実体のディレクトリを返す。"""
        self.assertEqual("symlink", kind)
        path = self.tmpdir / name
        target = self.temp / f"{name}-target"
        target.mkdir(mode=0o700)
        path.symlink_to(target, target_is_directory=True)
        return target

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

    def auto_prompt(self, path_prefix: Path | None = None) -> str:
        return self.run_script(
            "inject-auto.sh",
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": SESSION_ID,
                "permission_mode": "auto",
            },
            path_prefix=path_prefix,
        )

    def make_shim(self, name: str, body: str) -> Path:
        """PATH の先頭に置く偽のコマンドを作り、そのディレクトリを返す。"""
        shims = self.temp / "shims"
        shims.mkdir(exist_ok=True)
        shim = shims / name
        shim.write_text("#!/bin/bash\n" + body, encoding="utf-8")
        shim.chmod(0o755)
        return shims

    def assert_private(self, path: Path) -> None:
        mode = stat.S_IMODE(path.stat().st_mode)
        self.assertEqual(0, mode & 0o077, oct(mode))

    # ------------------------------------------------------------------
    # 新しく作るディレクトリの権限
    # ------------------------------------------------------------------

    def test_new_state_dir_is_private(self) -> None:
        self.assertIn("additionalContext", self.auto_prompt())
        state_dir = self.tmpdir / STATE_DIR_NAME
        self.assert_private(state_dir)
        self.assertTrue((state_dir / f"delivered-auto-{SESSION_ID}").is_file())

    def test_new_markers_dir_is_private(self) -> None:
        repo = self.make_dirty_repo()
        output = self.run_script(
            "check-uncommitted-on-session-start.sh",
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": SESSION_ID,
                "permission_mode": "auto",
                "cwd": str(repo),
            },
        )
        self.assertIn("additionalContext", output)
        self.assert_private(self.tmpdir / MARKERS_DIR_NAME)

    # ------------------------------------------------------------------
    # 実行ユーザーが所有するディレクトリは、700 に絞り直して使う
    # ------------------------------------------------------------------

    def test_own_writable_state_dir_is_tightened_and_used(self) -> None:
        state_dir = self.tmpdir / STATE_DIR_NAME
        state_dir.mkdir()
        state_dir.chmod(0o777)
        self.assertIn("additionalContext", self.auto_prompt())
        self.assert_private(state_dir)
        self.assertTrue((state_dir / f"delivered-auto-{SESSION_ID}").is_file())
        self.assertEqual("", self.auto_prompt())

    def test_writable_dir_contents_are_not_kept(self) -> None:
        # 書き込めた間に置かれたリンク (symlink や hardlink) を辿って、実行ユーザーの
        # ファイルを書き換えないため、中身は 1 つも引き継がない。
        state_dir = self.tmpdir / STATE_DIR_NAME
        state_dir.mkdir()
        state_dir.chmod(0o777)
        victim = self.temp / "victim.txt"
        victim.write_text("keep\n", encoding="utf-8")
        planted_symlink = state_dir / f"delivered-auto-{SESSION_ID}.tmp.planted"
        planted_symlink.symlink_to(victim)
        planted_hardlink = state_dir / "planted-hardlink"
        os.link(victim, planted_hardlink)
        self.assertIn("additionalContext", self.auto_prompt())
        self.assertFalse(planted_symlink.is_symlink())
        self.assertFalse(planted_hardlink.exists())
        self.assertEqual("keep\n", victim.read_text(encoding="utf-8"))
        self.assertEqual(
            [f"delivered-auto-{SESSION_ID}"], sorted(e.name for e in state_dir.iterdir())
        )

    def test_own_writable_state_dir_markers_are_removed_on_session_start(self) -> None:
        state_dir = self.tmpdir / STATE_DIR_NAME
        state_dir.mkdir()
        state_dir.chmod(0o777)
        marker = state_dir / f"delivered-rules-2-{SESSION_ID}"
        marker.write_text("", encoding="utf-8")
        self.run_script(
            "inject-always.sh",
            {"hook_event_name": "SessionStart", "session_id": SESSION_ID},
        )
        self.assert_private(state_dir)
        self.assertFalse(marker.exists())

    def test_own_writable_markers_dir_is_tightened_and_used(self) -> None:
        markers_dir = self.tmpdir / MARKERS_DIR_NAME
        markers_dir.mkdir()
        markers_dir.chmod(0o775)
        repo = self.make_dirty_repo()
        output = self.run_script(
            "check-uncommitted-on-session-start.sh",
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": SESSION_ID,
                "permission_mode": "auto",
                "cwd": str(repo),
            },
        )
        self.assertIn("additionalContext", output)
        self.assert_private(markers_dir)

    # ------------------------------------------------------------------
    # 信頼できないディレクトリはマーカーに使わない
    # ------------------------------------------------------------------

    def test_dir_owned_by_another_user_is_not_used(self) -> None:
        # ls -ldn だけ uid を差し替え、他のユーザーが所有するディレクトリに見せる。
        real_ls = shutil.which("ls")
        shims = self.make_shim(
            "ls",
            f'''for arg in "$@"; do
  if [ "$arg" = "-ldn" ]; then
    "{real_ls}" "$@" | awk '{{ $3 = "99999"; print }}'
    exit
  fi
done
exec "{real_ls}" "$@"
''',
        )
        self.assertIn("additionalContext", self.auto_prompt(shims))
        self.assertIn("additionalContext", self.auto_prompt(shims))
        self.assertEqual([], list((self.tmpdir / STATE_DIR_NAME).iterdir()))

    def test_writable_dir_that_cannot_be_recreated_is_not_used(self) -> None:
        state_dir = self.tmpdir / STATE_DIR_NAME
        state_dir.mkdir()
        state_dir.chmod(0o777)
        shims = self.make_shim("mv", "exit 1\n")
        self.assertIn("additionalContext", self.auto_prompt(shims))
        self.assertIn("additionalContext", self.auto_prompt(shims))
        self.assertEqual([], list(state_dir.iterdir()))

    def test_inject_auto_delivers_every_time_with_untrusted_state_dir(self) -> None:
        for kind in UNTRUSTED_KINDS:
            with self.subTest(kind=kind):
                self.reset_env()
                real = self.make_untrusted_dir(STATE_DIR_NAME, kind)
                self.assertIn("additionalContext", self.auto_prompt())
                self.assertIn("additionalContext", self.auto_prompt())
                self.assertEqual([], list(real.iterdir()))

    def test_inject_rules_part_delivers_every_time_with_untrusted_state_dir(
        self,
    ) -> None:
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": SESSION_ID}
        for kind in UNTRUSTED_KINDS:
            with self.subTest(kind=kind):
                self.reset_env()
                real = self.make_untrusted_dir(STATE_DIR_NAME, kind)
                for _ in range(2):
                    output = self.run_script("inject-rules-part.sh", payload, "2")
                    self.assertIn("additionalContext", output)
                self.assertEqual([], list(real.iterdir()))

    def test_inject_always_keeps_markers_in_untrusted_state_dir(self) -> None:
        payload = {"hook_event_name": "SessionStart", "session_id": SESSION_ID}
        for kind in UNTRUSTED_KINDS:
            with self.subTest(kind=kind):
                self.reset_env()
                real = self.make_untrusted_dir(STATE_DIR_NAME, kind)
                planted = real / f"delivered-rules-2-{SESSION_ID}"
                planted.write_text("", encoding="utf-8")
                output = self.run_script("inject-always.sh", payload)
                self.assertIn("additionalContext", output)
                self.assertTrue(planted.exists())

    def test_inject_temporary_skips_markers_in_untrusted_state_dir(self) -> None:
        for kind in UNTRUSTED_KINDS:
            with self.subTest(kind=kind):
                self.reset_env()
                real = self.make_untrusted_dir(STATE_DIR_NAME, kind)
                session_start = self.run_script(
                    "inject-temporary.sh",
                    {"hook_event_name": "SessionStart", "session_id": SESSION_ID},
                )
                self.assertEqual(
                    "temporary rule",
                    json.loads(session_start)["hookSpecificOutput"]["additionalContext"],
                )
                prompt = self.run_script(
                    "inject-temporary.sh",
                    {"hook_event_name": "UserPromptSubmit", "session_id": SESSION_ID},
                )
                self.assertEqual("", prompt)
                self.assertEqual([], list(real.iterdir()))

    def test_uncommitted_check_is_silent_with_untrusted_markers_dir(self) -> None:
        for kind in UNTRUSTED_KINDS:
            with self.subTest(kind=kind):
                self.reset_env()
                real = self.make_untrusted_dir(MARKERS_DIR_NAME, kind)
                repo = self.make_dirty_repo()
                output = self.run_script(
                    "check-uncommitted-on-session-start.sh",
                    {
                        "hook_event_name": "UserPromptSubmit",
                        "session_id": SESSION_ID,
                        "permission_mode": "auto",
                        "cwd": str(repo),
                    },
                )
                self.assertEqual("", output)
                self.assertEqual([], list(real.iterdir()))


if __name__ == "__main__":
    unittest.main()
