"""natsuume-writing の review の記録と、記録を照合する push gate の挙動契約テスト。

対象:

- `hooks/scripts/record-review.sh`: PostToolUse (Skill) と UserPromptExpansion で
  `/natsuume-writing:review` の起動を検知し、args に書かれた既存の文書ファイルについて、
  そのファイルが属する work tree の git-dir 直下の `.claude-natsuume-writing-reviewed` に
  `<branch>\\t<HEAD の OID>\\t<repo 相対 path>` の行を追記する
- `hooks/scripts/block-unreviewed-doc-push.sh`: PreToolUse (Bash) で `git push` を検知し、
  branch で追加・変更したテキスト系文書のうち、現在の branch の記録か、default branch の
  記録で記録時点の HEAD が現在の merge-base と一致するものが無い文書があれば deny する
- `hooks/scripts/lib/review-records.sh`: 2 つの script が共有する関数
- `hooks/hooks.json`: 3 つの hook の event と matcher

lib の関数は `bash -c 'source <lib>; <関数> "$@"' _ <引数>` の形で呼ぶ。hook は hook input
JSON を stdin で渡して起動する。push gate は hook の process の cwd を push の基準にするため、
process の cwd を対象の repository (またはその中の directory) にして起動する。

allow を期待するテストの多くは、同じ fixture で通常の push が deny されることを先に確かめる
(何もしない gate でも allow になるため)。除外の規則を確かめるテストは、除外される変更と
普通の文書の追加を一緒に積み、deny の理由に普通の文書だけが載ることも確かめる。

git repository はすべて一時ディレクトリに作り、実行環境の git の system / global 設定を
読まないようにする。期待値の path は、symlink を解決した一時ディレクトリの path
(macOS の `/tmp` → `/private/tmp` 等) と `git rev-parse --show-toplevel` の出力で揃える。
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "natsuume-writing"
SCRIPTS = PLUGIN / "hooks" / "scripts"
RECORD_HOOK = SCRIPTS / "record-review.sh"
PUSH_GATE = SCRIPTS / "block-unreviewed-doc-push.sh"
RECORDS_LIB = SCRIPTS / "lib" / "review-records.sh"
HOOKS_MANIFEST = PLUGIN / "hooks" / "hooks.json"
PLACEHOLDER_SCRIPTS = "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/"

RECORD_FILE_NAME = ".claude-natsuume-writing-reviewed"
REVIEW_SKILL = "natsuume-writing:review"
DRAFT_SKILL = "natsuume-writing:draft"
REVIEW_COMMAND = "/natsuume-writing:review"
DENY_HEADLINE = "プッシュをブロックしました"
FEATURE_BRANCH = "feature"
DEFAULT_BRANCH = "master"
PLAIN_PUSH = "git push origin HEAD"
SESSION_ID = "natsuume-writing-review-gate-test"

BASH = shutil.which("bash")
GIT = shutil.which("git")
JQ = shutil.which("jq")

# bash 3.2 (macOS) に無い構文。新しい script に含まれないことを静的に確かめる。
BASH4_ONLY_CONSTRUCTS = (",,}", "^^}", "declare -A", "local -A", "mapfile", "readarray")
# locale で意味が変わる文字の範囲・文字クラス。path 文字は明示的に列挙して照合する。
LOCALE_DEPENDENT_CLASSES = (
    "a-z",
    "A-Z",
    "[[:alnum:]]",
    "[[:alpha:]]",
    "[[:upper:]]",
    "[[:lower:]]",
)

README_BASE = "# sample\n\n## バージョン\n\nv1.2.3\n\n本文の最初の文です。\n"
README_VERSION_ONLY = README_BASE.replace("v1.2.3", "v1.2.4")
README_VERSION_AND_WORD = README_VERSION_ONLY.replace("最初", "最後")
# 1 行だけ変えても既定の rename 検出 (類似度 50%) では rename と判定される長さにする。
LONG_DOCUMENT = "".join(f"{index} 行目の文です。\n" for index in range(1, 21))
NEW_DOCUMENT = "docs/new.md"

# base commit に置くファイル。文書・コード・agent が指示として読む Markdown を含む。
BASE_FILES = {
    "README.md": README_BASE,
    "docs/a.md": LONG_DOCUMENT,
    "docs/guide.md": "guide\n",
    "tool.py": "print('base')\n",
    "sub/keep.txt": "keep\n",
    "skills/x/SKILL.md": "skill\n",
    "rules/x.md": "rule\n",
    "CLAUDE.md": "instructions\n",
}


def run_process(
    command: list[str], cwd: Path, env: dict[str, str], stdin: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=env,
        input=stdin,
        capture_output=True,
        check=False,
        timeout=120,
    )


def decode(output: bytes) -> str:
    return output.decode("utf-8", errors="surrogateescape")


def normalized_locale_name(name: str) -> str:
    """`locale -a` の綴りの違い (`C.utf8` / `C.UTF-8`) を吸収した比較用の名前。"""
    return name.lower().replace("-", "")


def find_utf8_locale() -> str | None:
    """`locale -a` から C.UTF-8 / en_US.UTF-8 の順で選び、`locale -a` の綴りで返す。"""
    locale_command = shutil.which("locale")
    if locale_command is None:
        return None
    result = subprocess.run(
        [locale_command, "-a"], capture_output=True, check=False, timeout=60
    )
    available: dict[str, str] = {}
    for name in result.stdout.decode("utf-8", errors="replace").split():
        available.setdefault(normalized_locale_name(name), name)
    for wanted in ("C.UTF-8", "en_US.UTF-8"):
        name = available.get(normalized_locale_name(wanted))
        if name is not None:
            return name
    return None


def skill_payload(
    args: str | None,
    cwd: Path | None,
    *,
    skill: str = REVIEW_SKILL,
    tool_name: str = "Skill",
    event: str = "PostToolUse",
) -> dict:
    """Skill tool で skill を起動したときの hook input。"""
    tool_input: dict[str, str] = {"skill": skill}
    if args is not None:
        tool_input["args"] = args
    payload: dict = {
        "session_id": SESSION_ID,
        "transcript_path": "/dev/null",
        "hook_event_name": event,
        "tool_name": tool_name,
        "tool_input": tool_input,
    }
    if cwd is not None:
        payload["cwd"] = str(cwd)
    return payload


def expansion_payload(
    args: str, cwd: Path | None, *, command_name: str = REVIEW_SKILL
) -> dict:
    """ユーザが slash command を直接入力したときの hook input。"""
    payload: dict = {
        "session_id": SESSION_ID,
        "transcript_path": "/dev/null",
        "hook_event_name": "UserPromptExpansion",
        "expansion_type": "slash_command",
        "command_name": command_name,
        "command_args": args,
        "command_source": "plugin",
        "prompt": f"/{command_name} {args}",
    }
    if cwd is not None:
        payload["cwd"] = str(cwd)
    return payload


class Repository:
    """一時ディレクトリ上の git repository (work tree) を操作する fixture helper。"""

    def __init__(self, path: Path, env: dict[str, str]) -> None:
        self.path = path
        self.env = env

    def git(self, *args: str, cwd: Path | None = None) -> str:
        assert GIT is not None
        result = run_process([GIT, *args], cwd or self.path, self.env)
        if result.returncode != 0:
            raise AssertionError(
                f"git {' '.join(args)} が失敗しました: {decode(result.stderr)}"
            )
        return decode(result.stdout)

    def write(self, relative: str, content: str = "content\n") -> None:
        target = self.path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def remove(self, relative: str) -> None:
        (self.path / relative).unlink()

    def commit_all(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.head()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD").strip()

    def git_dir(self) -> Path:
        return Path(self.git("rev-parse", "--absolute-git-dir").strip())

    def toplevel(self) -> str:
        return self.git("rev-parse", "--show-toplevel").strip()

    def absolute(self, relative: str) -> str:
        """deny の理由に載る絶対 path (`--show-toplevel` + `/` + repo 相対 path)。"""
        return f"{self.toplevel()}/{relative}"

    def merge_base(self, base: str = f"refs/remotes/origin/{DEFAULT_BRANCH}") -> str:
        return self.git("merge-base", base, "HEAD").strip()

    def changed_paths(self, base_oid: str, *options: str) -> list[str]:
        """`git diff --name-status` の行 (fixture の確認用)。"""
        output = self.git(
            "-c",
            "core.quotePath=false",
            "diff",
            "--name-status",
            *options,
            base_oid,
            "HEAD",
        )
        return [line for line in output.splitlines() if line]


@unittest.skipUnless(BASH and GIT and JQ, "requires bash, git and jq")
class WorkspaceTestCase(unittest.TestCase):
    """隔離した一時ディレクトリと git の環境を用意する共通 base。"""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # macOS の一時ディレクトリは symlink なので、解決済みの path を使う。
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        tmp = self.root / "tmp"
        tmp.mkdir()
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("GIT_") and key != "XDG_CONFIG_HOME"
        }
        env["HOME"] = str(self.home)
        env["TMPDIR"] = str(tmp)
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_CEILING_DIRECTORIES"] = str(self.root)
        for role in ("AUTHOR", "COMMITTER"):
            env[f"GIT_{role}_NAME"] = "Review Gate Test"
            env[f"GIT_{role}_EMAIL"] = "review-gate@example.invalid"
        self.env = env

    # --- fixture -----------------------------------------------------------------

    def create_repository(
        self,
        name: str = "repo",
        branch: str | None = FEATURE_BRANCH,
        extra_files: dict[str, str] | None = None,
    ) -> Repository:
        """master に base commit を持ち、branch (None なら master のまま) に切り替えた
        repository を作る。remote は持たない。"""
        path = self.root / name
        path.mkdir()
        repository = Repository(path, self.env)
        repository.git("-c", f"init.defaultBranch={DEFAULT_BRANCH}", "init", "-q")
        for relative, content in {**BASE_FILES, **(extra_files or {})}.items():
            repository.write(relative, content)
        repository.commit_all("base")
        if branch is not None:
            repository.git("switch", "-q", "-c", branch)
        return repository

    def create_cloned_repository(
        self, branch: str | None = FEATURE_BRANCH
    ) -> Repository:
        """bare な origin に base commit を push し、それを clone した work tree を作る。
        origin/HEAD は master を指し、branch (None なら master のまま) に切り替える。"""
        origin = self.root / "origin.git"
        seed = self.create_repository("seed", branch=None)
        seed.git(
            "-c",
            f"init.defaultBranch={DEFAULT_BRANCH}",
            "init",
            "-q",
            "--bare",
            str(origin),
        )
        seed.git("remote", "add", "origin", str(origin))
        seed.git("push", "-q", "origin", DEFAULT_BRANCH)
        work_path = self.root / "work"
        seed.git("clone", "-q", str(origin), str(work_path), cwd=self.root)
        work = Repository(work_path, self.env)
        work.git("remote", "set-head", "origin", DEFAULT_BRANCH)
        self.assertEqual(
            work.git("symbolic-ref", "refs/remotes/origin/HEAD").strip(),
            f"refs/remotes/origin/{DEFAULT_BRANCH}",
        )
        if branch is not None:
            work.git("switch", "-q", "-c", branch)
        return work

    def add_document(self, repository: Repository, relative: str = NEW_DOCUMENT) -> str:
        repository.write(relative, "新しい文書です。\n")
        repository.commit_all(f"add {relative}")
        return relative

    def path_without_jq(self) -> str:
        """現在の PATH の実行ファイルのうち jq だけを除いた directory を作り、その path を返す。"""
        directory = self.root / "bin-without-jq"
        directory.mkdir()
        for entry in os.environ.get("PATH", "").split(os.pathsep):
            if not entry or not os.path.isdir(entry):
                continue
            try:
                names = os.listdir(entry)
            except OSError:
                continue
            for name in names:
                if name == "jq":
                    continue
                link = directory / name
                if link.exists() or link.is_symlink():
                    continue
                source = Path(entry) / name
                # macOS の /usr/sbin には stat できないファイルがあるため、読めないものは飛ばす。
                try:
                    usable = source.is_file() and os.access(source, os.X_OK)
                except OSError:
                    continue
                if usable:
                    link.symlink_to(source)
        self.assertIsNone(shutil.which("jq", path=str(directory)))
        self.assertIsNotNone(shutil.which("git", path=str(directory)))
        return str(directory)

    # --- 記録 ----------------------------------------------------------------------

    def read_records(self, git_dir: Path) -> list[tuple[str, str, str]]:
        """記録ファイルの行を (branch, HEAD, path) で返す。ファイルが無ければ空。"""
        record = git_dir / RECORD_FILE_NAME
        if not record.exists():
            return []
        records: list[tuple[str, str, str]] = []
        for line in record.read_text(encoding="utf-8").split("\n"):
            if not line:
                continue
            fields = line.split("\t")
            self.assertEqual(len(fields), 3, f"記録の行が 3 項目でない: {line!r}")
            records.append((fields[0], fields[1], fields[2]))
        return records

    def write_record(self, git_dir: Path, branch: str, head: str, path: str) -> None:
        with (git_dir / RECORD_FILE_NAME).open("a", encoding="utf-8") as stream:
            stream.write(f"{branch}\t{head}\t{path}\n")

    def clear_records(self, git_dir: Path) -> None:
        (git_dir / RECORD_FILE_NAME).unlink(missing_ok=True)

    def all_record_files(self) -> list[Path]:
        return sorted(self.root.rglob(RECORD_FILE_NAME))

    def run_record_hook(
        self, payload: dict | str, cwd: Path, env: dict[str, str] | None = None
    ) -> None:
        """record-review.sh を起動する。常に exit 0 で、stdout に何も出さないこと。"""
        assert BASH is not None
        text = (
            payload
            if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False)
        )
        result = run_process(
            [BASH, str(RECORD_HOOK)], cwd, env or self.env, text.encode("utf-8")
        )
        self.assertEqual(result.returncode, 0, decode(result.stderr))
        self.assertEqual(result.stdout, b"", decode(result.stdout))

    # --- lib -----------------------------------------------------------------------

    def call_lib(
        self,
        function: str,
        *arguments: str,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        assert BASH is not None
        script = f'source {shlex.quote(str(RECORDS_LIB))}; {function} "$@"'
        return run_process(
            [BASH, "-c", script, "_", *arguments], cwd or self.root, env or self.env
        )

    def utf8_env_or_skip(self) -> dict[str, str]:
        """UTF-8 の locale を LC_ALL に設定した環境。使える locale が無ければ skip する。"""
        assert BASH is not None
        name = find_utf8_locale()
        if name is None:
            self.skipTest("C.UTF-8 / en_US.UTF-8 の locale が無い")
        env = {**self.env, "LC_ALL": name}
        probe = run_process([BASH, "-c", 's="と"; printf "%s" "${#s}"'], self.root, env)
        if probe.stdout != b"1":
            self.skipTest(f"{name} で bash が UTF-8 の 1 文字を 1 文字と数えない")
        return env

    def c_locale_env(self) -> dict[str, str]:
        return {**self.env, "LC_ALL": "C"}

    # --- push gate -----------------------------------------------------------------

    def run_gate(
        self,
        command: str,
        cwd: Path | None,
        env: dict[str, str] | None = None,
        process_cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        """PreToolUse (Bash) の hook input で push gate を起動する (gate は常に exit 0)。

        cwd は hook input の `cwd` (None なら入れない)。process_cwd は hook の process の cwd で、
        省略すると cwd と同じにする。
        """
        assert BASH is not None
        payload: dict = {
            "session_id": SESSION_ID,
            "transcript_path": "/dev/null",
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": command, "description": "push する"},
        }
        if cwd is not None:
            payload["cwd"] = str(cwd)
        run_cwd = process_cwd or cwd or self.root
        stdin = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        result = run_process([BASH, str(PUSH_GATE)], run_cwd, env or self.env, stdin)
        self.assertEqual(result.returncode, 0, decode(result.stderr))
        return result

    def assert_allowed(self, result: subprocess.CompletedProcess[bytes]) -> None:
        """gate が何も出さずに通したこと。"""
        self.assertEqual(result.stdout, b"", decode(result.stdout))

    def deny_reason(self, result: subprocess.CompletedProcess[bytes]) -> str:
        """gate の deny の理由文 (deny でなければ失敗にする)。"""
        self.assertTrue(result.stdout.strip(), "gate が deny を返していない")
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        self.assertEqual(output["permissionDecision"], "deny")
        reason = output["permissionDecisionReason"]
        self.assertIsInstance(reason, str)
        return reason

    def assert_plain_push_denied(
        self, repository: Repository, cwd: Path | None = None
    ) -> str:
        """対照: 同じ状態で通常の push が deny されること。理由文を返す。"""
        reason = self.deny_reason(self.run_gate(PLAIN_PUSH, cwd or repository.path))
        self.assertIn(DENY_HEADLINE, reason)
        return reason


class ExtractReviewPathsTest(WorkspaceTestCase):
    """extract_review_paths <cwd> <args>: args から既存の文書ファイルの path を取り出す。"""

    # (args, cwd からの相対 path の期待値 (出力の順))
    EXAMPLES: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("README.md", ("README.md",)),
        ("docs/a.md（説明）と README.md", ("docs/a.md", "README.md")),
        ("docs/a.mdとREADME.md", ("docs/a.md", "README.md")),
        ("`README.md`", ("README.md",)),
        ('"docs/a.md"', ("docs/a.md",)),
        ("@README.md", ("README.md",)),
        ("./docs/a.md", ("docs/a.md",)),
        ("(docs/a.md)", ("docs/a.md",)),
        ("README.md, docs/a.md", ("README.md", "docs/a.md")),
        ("my doc.md", ("my doc.md",)),
        ("README.md。", ("README.md",)),
        ("README.md.", ("README.md",)),
        ("README.md.bak README.mdx README.md~ README.md-old", ()),
        ("README.mdを", ("README.md",)),
        ("nodir/README.md", ()),
        ("docs/missing.md", ()),
        (
            "docs/B.MD docs/c.rst docs/d.adoc docs/e.markdown",
            ("docs/B.MD", "docs/c.rst", "docs/d.adoc", "docs/e.markdown"),
        ),
        ("notes.txt tool.py", ()),
        ("dir.md", ()),
        ("tab\tname.md", ()),
    )

    def setUp(self) -> None:
        super().setUp()
        self.repository = self.create_repository()
        for relative in (
            "my doc.md",
            "docs/B.MD",
            "docs/c.rst",
            "docs/d.adoc",
            "docs/e.markdown",
            "notes.txt",
            "tab\tname.md",
        ):
            self.repository.write(relative)
        (self.repository.path / "dir.md").mkdir()

    def extract(
        self, cwd: Path, args: str, env: dict[str, str] | None = None
    ) -> list[Path]:
        result = self.call_lib("extract_review_paths", str(cwd), args, env=env)
        self.assertEqual(result.returncode, 0, decode(result.stderr))
        lines = [line for line in decode(result.stdout).split("\n") if line]
        return [Path(line).resolve() for line in lines]

    def expected(self, relatives: tuple[str, ...]) -> list[Path]:
        return [(self.repository.path / relative).resolve() for relative in relatives]

    def assert_examples(self, env: dict[str, str]) -> None:
        for args, relatives in self.EXAMPLES:
            with self.subTest(args=args):
                self.assertEqual(
                    self.extract(self.repository.path, args, env),
                    self.expected(relatives),
                )

    def test_examples_in_the_c_locale(self) -> None:
        self.assert_examples(self.c_locale_env())

    def test_examples_in_a_utf8_locale(self) -> None:
        self.assert_examples(self.utf8_env_or_skip())

    def test_c_and_utf8_locales_give_the_same_output(self) -> None:
        utf8_env = self.utf8_env_or_skip()
        for args, _relatives in self.EXAMPLES:
            with self.subTest(args=args):
                outputs = [
                    self.call_lib(
                        "extract_review_paths", str(self.repository.path), args, env=env
                    ).stdout
                    for env in (self.c_locale_env(), utf8_env)
                ]
                self.assertEqual(outputs[0], outputs[1])

    def test_absolute_path_is_extracted(self) -> None:
        absolute = str(self.repository.path / "docs" / "a.md")
        self.assertEqual(
            self.extract(self.root, f"{absolute} を見る"), self.expected(("docs/a.md",))
        )

    def test_home_relative_path_is_extracted(self) -> None:
        (self.home / "notes.md").write_text("home\n", encoding="utf-8")
        self.assertEqual(
            self.extract(self.repository.path, "~/notes.md"),
            [(self.home / "notes.md").resolve()],
        )

    def test_relative_path_uses_the_given_cwd(self) -> None:
        self.assertEqual(
            self.extract(self.repository.path / "docs", "a.md"),
            self.expected(("docs/a.md",)),
        )


class RecordReviewPathTest(WorkspaceTestCase):
    """record_review_path <cwd> <file>: cwd の work tree の中の file を、その git-dir に記録する。"""

    def record(self, file: Path, cwd: Path | None = None) -> None:
        if cwd is None:
            cwd = self.root / "repo"
        result = self.call_lib("record_review_path", str(cwd), str(file))
        self.assertEqual(result.returncode, 0, decode(result.stderr))
        self.assertEqual(result.stdout, b"", decode(result.stdout))

    def test_appends_the_branch_head_and_path_and_allows_duplicates(self) -> None:
        repository = self.create_repository()
        target = repository.path / "docs" / "a.md"
        self.record(target)
        self.record(target)
        expected = (FEATURE_BRANCH, repository.head(), "docs/a.md")
        self.assertEqual(self.read_records(repository.git_dir()), [expected, expected])

    def test_unborn_head_is_recorded_with_an_empty_oid(self) -> None:
        path = self.root / "unborn"
        path.mkdir()
        repository = Repository(path, self.env)
        repository.git("-c", f"init.defaultBranch={DEFAULT_BRANCH}", "init", "-q")
        repository.write("README.md", README_BASE)
        self.record(path / "README.md", path)
        self.assertEqual(
            self.read_records(repository.git_dir()), [(DEFAULT_BRANCH, "", "README.md")]
        )

    def test_path_containing_a_tab_is_not_recorded(self) -> None:
        repository = self.create_repository()
        repository.write("tab\tdir/x.md")
        self.record(repository.path / "tab\tdir" / "x.md")
        self.assertEqual(self.all_record_files(), [])

    def test_file_inside_the_git_directory_is_not_recorded(self) -> None:
        repository = self.create_repository()
        inside = repository.git_dir() / "notes.md"
        inside.write_text("notes\n", encoding="utf-8")
        self.record(inside)
        self.assertEqual(self.all_record_files(), [])

    def test_symlinked_record_file_is_not_written(self) -> None:
        repository = self.create_repository()
        outside = self.root / "outside.txt"
        outside.write_text("", encoding="utf-8")
        record_file = repository.git_dir() / RECORD_FILE_NAME
        record_file.symlink_to(outside)
        self.record(repository.path / "docs" / "a.md")
        self.assertTrue(record_file.is_symlink())
        self.assertEqual(outside.read_text(encoding="utf-8"), "")

    def test_file_in_a_subdirectory_of_the_cwd_is_recorded_from_the_toplevel(
        self,
    ) -> None:
        repository = self.create_repository()
        self.record(repository.path / "docs" / "a.md", repository.path / "sub")
        self.assertEqual(
            self.read_records(repository.git_dir()),
            [(FEATURE_BRANCH, repository.head(), "docs/a.md")],
        )

    def test_cwd_outside_any_repository_records_nothing(self) -> None:
        repository = self.create_repository()
        outside = self.root / "plain"
        outside.mkdir()
        self.record(repository.path / "docs" / "a.md", outside)
        self.assertEqual(self.all_record_files(), [])


class RecordReviewHookTest(WorkspaceTestCase):
    """record-review.sh: review の起動を検知して記録を書く。"""

    JAPANESE_SEPARATED_ARGS = ("docs/a.md（説明）と README.md", "docs/a.mdとREADME.md")

    def assert_recorded_paths(
        self,
        repository: Repository,
        payload: dict,
        expected_paths: list[str],
        env: dict[str, str] | None = None,
        cwd: Path | None = None,
    ) -> None:
        """記録を消してから hook を起動し、現在の branch と HEAD で expected_paths が
        記録されたこと (順は問わない) を確かめる。"""
        self.clear_records(repository.git_dir())
        self.run_record_hook(payload, cwd or repository.path, env)
        head = repository.head()
        self.assertEqual(
            sorted(self.read_records(repository.git_dir())),
            sorted((FEATURE_BRANCH, head, path) for path in expected_paths),
        )

    def test_skill_review_records_the_branch_head_and_path(self) -> None:
        repository = self.create_repository()
        self.run_record_hook(
            skill_payload("README.md", repository.path), repository.path
        )
        record = repository.git_dir() / RECORD_FILE_NAME
        self.assertTrue(record.is_file(), f"{record} が無い")
        self.assertEqual(
            record.read_text(encoding="utf-8"),
            f"{FEATURE_BRANCH}\t{repository.head()}\tREADME.md\n",
        )

    def test_skill_name_with_a_slash_or_spaces_is_recorded(self) -> None:
        repository = self.create_repository()
        for skill in (f"/{REVIEW_SKILL}", f"  {REVIEW_SKILL} ", f" /{REVIEW_SKILL}"):
            with self.subTest(skill=skill):
                self.clear_records(repository.git_dir())
                self.run_record_hook(
                    skill_payload("README.md", repository.path, skill=skill),
                    repository.path,
                )
                self.assertEqual(
                    self.read_records(repository.git_dir()),
                    [(FEATURE_BRANCH, repository.head(), "README.md")],
                )

    def assert_japanese_separated_args_are_recorded(self, env: dict[str, str]) -> None:
        repository = self.create_repository()
        for args in self.JAPANESE_SEPARATED_ARGS:
            with self.subTest(args=args):
                self.assert_recorded_paths(
                    repository,
                    skill_payload(args, repository.path),
                    ["docs/a.md", "README.md"],
                    env,
                )

    def test_japanese_separated_args_are_recorded_in_the_c_locale(self) -> None:
        self.assert_japanese_separated_args_are_recorded(self.c_locale_env())

    def test_japanese_separated_args_are_recorded_in_a_utf8_locale(self) -> None:
        self.assert_japanese_separated_args_are_recorded(self.utf8_env_or_skip())

    def test_quoted_and_prefixed_paths_are_recorded_as_repository_paths(self) -> None:
        repository = self.create_repository()
        cases = {
            "`README.md`": "README.md",
            '"docs/a.md"': "docs/a.md",
            "@README.md": "README.md",
            "./docs/a.md": "docs/a.md",
            str(repository.path / "docs" / "a.md"): "docs/a.md",
            "README.md。": "README.md",
            "README.mdを": "README.md",
        }
        for args, expected in cases.items():
            with self.subTest(args=args):
                self.assert_recorded_paths(
                    repository, skill_payload(args, repository.path), [expected]
                )

    def test_file_name_with_a_space_is_recorded(self) -> None:
        repository = self.create_repository()
        repository.write("my doc.md")
        self.assert_recorded_paths(
            repository, skill_payload("my doc.md", repository.path), ["my doc.md"]
        )

    def test_missing_files_and_empty_args_are_not_recorded(self) -> None:
        repository = self.create_repository()
        payloads = {
            "親ディレクトリが無い path": skill_payload(
                "nodir/README.md", repository.path
            ),
            "存在しない path": skill_payload("docs/missing.md", repository.path),
            "空の args": skill_payload("", repository.path),
            "args が無い": skill_payload(None, repository.path),
        }
        for label, payload in payloads.items():
            with self.subTest(case=label):
                self.run_record_hook(payload, repository.path)
                self.assertEqual(self.all_record_files(), [])

    def test_file_outside_any_repository_is_not_recorded(self) -> None:
        repository = self.create_repository()
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "note.md").write_text("note\n", encoding="utf-8")
        payloads = {
            "repo の cwd から絶対 path": skill_payload(
                str(outside / "note.md"), repository.path
            ),
            "repo の外の cwd から相対 path": skill_payload("note.md", outside),
        }
        for label, payload in payloads.items():
            with self.subTest(case=label):
                self.run_record_hook(payload, outside)
                self.assertEqual(self.all_record_files(), [])

    def test_other_skills_tools_and_commands_are_not_recorded(self) -> None:
        repository = self.create_repository()
        payloads = {
            "draft skill": skill_payload(
                "README.md", repository.path, skill=DRAFT_SKILL
            ),
            "他の plugin の review skill": skill_payload(
                "README.md", repository.path, skill="pre-push-review:review"
            ),
            "Skill 以外の tool": skill_payload(
                "README.md", repository.path, tool_name="Bash"
            ),
            "PostToolUse 以外の event": skill_payload(
                "README.md", repository.path, event="PreToolUse"
            ),
            "draft command": expansion_payload(
                "README.md", repository.path, command_name=DRAFT_SKILL
            ),
        }
        for label, payload in payloads.items():
            with self.subTest(case=label):
                self.run_record_hook(payload, repository.path)
                self.assertEqual(self.all_record_files(), [])

    def test_invalid_input_is_ignored(self) -> None:
        repository = self.create_repository()
        self.run_record_hook("not json", repository.path)
        self.assertEqual(self.all_record_files(), [])

    def test_user_prompt_expansion_records_like_the_skill(self) -> None:
        repository = self.create_repository()
        self.run_record_hook(
            expansion_payload("README.md", repository.path), repository.path
        )
        expected = (FEATURE_BRANCH, repository.head(), "README.md")
        self.assertEqual(self.read_records(repository.git_dir()), [expected])
        self.run_record_hook(
            skill_payload("README.md", repository.path), repository.path
        )
        self.assertEqual(self.read_records(repository.git_dir()), [expected, expected])

    def test_relative_paths_use_the_input_cwd(self) -> None:
        repository = self.create_repository()
        self.assert_recorded_paths(
            repository,
            skill_payload("a.md", repository.path / "docs"),
            ["docs/a.md"],
            cwd=self.root,
        )

    def test_missing_cwd_falls_back_to_the_process_directory(self) -> None:
        repository = self.create_repository()
        self.assert_recorded_paths(
            repository, skill_payload("README.md", None), ["README.md"]
        )

    def test_file_in_a_linked_worktree_is_recorded_when_the_cwd_is_there(
        self,
    ) -> None:
        repository = self.create_repository()
        linked_path = self.root / "linked"
        repository.git("worktree", "add", "-b", "wt-branch", str(linked_path))
        linked = Repository(linked_path, self.env)
        linked.write("docs/wt.md", "linked worktree の文書です。\n")
        self.assertNotEqual(linked.git_dir(), repository.git_dir())
        self.assertEqual(linked.git_dir().parent, repository.git_dir() / "worktrees")
        self.run_record_hook(skill_payload("docs/wt.md", linked_path), linked_path)
        self.assertEqual(
            self.read_records(linked.git_dir()),
            [("wt-branch", linked.head(), "docs/wt.md")],
        )
        self.assertEqual(self.read_records(repository.git_dir()), [])

    def test_files_outside_the_cwd_work_tree_are_not_recorded(self) -> None:
        repository = self.create_repository()
        linked_path = self.root / "linked"
        repository.git("worktree", "add", "-b", "wt-branch", str(linked_path))
        linked = Repository(linked_path, self.env)
        linked.write("docs/wt.md", "linked worktree の文書です。\n")
        inner_path = repository.path / "inner-linked"
        repository.git("worktree", "add", "-b", "inner-branch", str(inner_path))
        Repository(inner_path, self.env).write("docs/in.md", "中の worktree です。\n")
        nested_path = repository.path / "vendor" / "nested"
        nested_path.mkdir(parents=True)
        nested = Repository(nested_path, self.env)
        nested.git("init", "-q")
        nested.write("docs/n.md", "入れ子の repo の文書です。\n")
        cases = {
            "外の linked worktree (絶対 path)": str(linked_path / "docs" / "wt.md"),
            "外の linked worktree (相対 path)": "../linked/docs/wt.md",
            "work tree の中の linked worktree": "inner-linked/docs/in.md",
            "work tree の中の入れ子の repo": "vendor/nested/docs/n.md",
        }
        for label, args in cases.items():
            with self.subTest(case=label):
                self.run_record_hook(
                    skill_payload(args, repository.path), repository.path
                )
                self.assertEqual(self.all_record_files(), [])

    def test_git_does_not_run_in_the_directories_of_other_repositories(
        self,
    ) -> None:
        repository = self.create_repository()
        nested_path = repository.path / "vendor" / "nested"
        nested_path.mkdir(parents=True)
        nested = Repository(nested_path, self.env)
        nested.git("init", "-q")
        nested.write("docs/n.md", "入れ子の repo の文書です。\n")
        outside_path = self.root / "outside-repo"
        outside_path.mkdir()
        outside = Repository(outside_path, self.env)
        outside.git("init", "-q")
        outside.write("docs/o.md", "外の repo の文書です。\n")
        log = self.root / "git-calls.log"
        shim_dir = self.root / "git-shim"
        shim_dir.mkdir()
        real_git = shutil.which("git", path=self.env.get("PATH"))
        self.assertIsNotNone(real_git)
        shim = shim_dir / "git"
        shim.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$PWD $*\" >>'{log}'\n"
            f"exec '{real_git}' \"$@\"\n",
            encoding="utf-8",
        )
        shim.chmod(0o755)
        env = {**self.env, "PATH": f"{shim_dir}:{self.env.get('PATH', '')}"}
        args = f"vendor/nested/docs/n.md {outside_path / 'docs' / 'o.md'} README.md"
        self.run_record_hook(skill_payload(args, repository.path), repository.path, env)
        calls = log.read_text(encoding="utf-8") if log.exists() else ""
        for foreign in (nested_path, outside_path):
            with self.subTest(repository=str(foreign)):
                self.assertNotIn(str(foreign), calls)
                self.assertNotIn(str(foreign.resolve()), calls)
        self.assertEqual(
            self.read_records(repository.git_dir()),
            [(FEATURE_BRANCH, repository.head(), "README.md")],
        )

    def test_detached_head_is_not_recorded(self) -> None:
        repository = self.create_repository()
        repository.git("switch", "-q", "--detach")
        self.run_record_hook(
            skill_payload("README.md", repository.path), repository.path
        )
        self.assertEqual(self.all_record_files(), [])

    def test_missing_jq_records_nothing(self) -> None:
        repository = self.create_repository()
        env = {**self.env, "PATH": self.path_without_jq()}
        self.run_record_hook(
            skill_payload("README.md", repository.path), repository.path, env
        )
        self.assertEqual(self.all_record_files(), [])


class DocPathsRequiringReviewTest(WorkspaceTestCase):
    """doc_paths_requiring_review <target_cwd> <merge_base>: 記録を求める文書の一覧。"""

    EXPECTED = ["README.md", "docs/a2.md", "docs/new.md", "docs/日本語.md"]

    def setUp(self) -> None:
        super().setUp()
        self.repository = self.create_repository(
            extra_files={
                "docs/version.md": "v1.0.0\n",
                "docs/old.md": "rename だけする文書です。\n",
                "docs/gone.md": "消す文書です。\n",
            }
        )
        self.merge_base = self.repository.git("rev-parse", DEFAULT_BRANCH).strip()
        repository = self.repository
        repository.write("docs/new.md", "追加した文書です。\n")
        repository.write("docs/日本語.md", "日本語の名前の文書です。\n")
        repository.write("notes.txt", "文書ではないテキストです。\n")
        repository.write("README.md", README_VERSION_AND_WORD)
        repository.write("docs/version.md", "v1.0.1\n")
        repository.git("mv", "docs/old.md", "docs/moved.md")
        repository.git("mv", "docs/a.md", "docs/a2.md")
        repository.write("docs/a2.md", LONG_DOCUMENT.replace("20 行目", "二十行目"))
        repository.remove("docs/gone.md")
        repository.write("skills/x/SKILL.md", "skill changed\n")
        repository.write("rules/x.md", "rule changed\n")
        repository.write("CLAUDE.md", "instructions changed\n")
        repository.write("tool.py", "print('changed')\n")
        repository.commit_all("change documents and code")
        # fixture の確認: 既定の rename 検出では docs/a2.md も rename と判定される。
        self.assertTrue(
            any(
                line.startswith("R") and line.endswith("docs/a.md\tdocs/a2.md")
                for line in repository.changed_paths(self.merge_base, "-M")
            ),
            repository.changed_paths(self.merge_base, "-M"),
        )

    def listing(self, target_cwd: Path) -> subprocess.CompletedProcess[bytes]:
        return self.call_lib(
            "doc_paths_requiring_review", str(target_cwd), self.merge_base
        )

    def entries(self, result: subprocess.CompletedProcess[bytes]) -> list[str]:
        self.assertEqual(result.returncode, 0, decode(result.stderr))
        return sorted(entry for entry in decode(result.stdout).split("\0") if entry)

    def test_lists_added_and_modified_documents_that_need_a_review(self) -> None:
        self.assertEqual(
            self.entries(self.listing(self.repository.path)), self.EXPECTED
        )

    def test_file_named_like_a_revision_does_not_break_the_listing(self) -> None:
        for name in ("HEAD", self.merge_base):
            with self.subTest(name=name):
                (self.repository.path / name).write_text("x\n", encoding="utf-8")
                self.assertEqual(
                    self.entries(self.listing(self.repository.path)), self.EXPECTED
                )
                (self.repository.path / name).unlink()

    def test_lists_repository_paths_from_a_subdirectory_with_diff_relative(
        self,
    ) -> None:
        self.repository.git("config", "diff.relative", "true")
        self.assertEqual(
            self.entries(self.listing(self.repository.path / "sub")), self.EXPECTED
        )

    def test_type_change_from_a_symlink_requires_a_review(self) -> None:
        repository = self.create_repository(name="typechange", branch=None)
        (repository.path / "docs" / "link.md").symlink_to("a.md")
        repository.commit_all("add a symlinked document")
        merge_base = repository.git("rev-parse", DEFAULT_BRANCH).strip()
        repository.git("switch", "-q", "-c", FEATURE_BRANCH)
        (repository.path / "docs" / "link.md").unlink()
        repository.write("docs/link.md", "symlink を本物の文書に置き換えました。\n")
        repository.commit_all("replace the symlink with a document")
        result = self.call_lib(
            "doc_paths_requiring_review", str(repository.path), merge_base
        )
        self.assertEqual(self.entries(result), ["docs/link.md"])

    def test_pure_rename_from_a_non_document_requires_a_review(self) -> None:
        repository = self.create_repository(
            name="renames",
            branch=None,
            extra_files={
                "notes.txt": "文書ではなかったテキストです。\n",
                "rules/moved.md": "除外 directory の文書です。\n",
            },
        )
        merge_base = repository.git("rev-parse", DEFAULT_BRANCH).strip()
        repository.git("switch", "-q", "-c", FEATURE_BRANCH)
        repository.git("mv", "notes.txt", "notes.md")
        (repository.path / "docs" / "moved").mkdir()
        repository.git("mv", "rules/moved.md", "docs/moved/moved.md")
        repository.git("mv", "docs/guide.md", "docs/guide2.md")
        repository.commit_all("rename without content changes")
        result = self.call_lib(
            "doc_paths_requiring_review", str(repository.path), merge_base
        )
        self.assertEqual(self.entries(result), ["docs/moved/moved.md", "notes.md"])

    def test_submodule_entries_named_like_documents_are_not_required(self) -> None:
        repository = self.create_repository(name="gitlink", branch=None)
        merge_base = repository.git("rev-parse", DEFAULT_BRANCH).strip()
        repository.git("switch", "-q", "-c", FEATURE_BRANCH)
        repository.git(
            "update-index", "--add", "--cacheinfo", f"160000,{merge_base},vendor/sub.md"
        )
        repository.git("commit", "-q", "-m", "add a submodule entry")
        self.assertEqual(
            repository.git("ls-tree", "HEAD", "--", "vendor/sub.md").split()[0],
            "160000",
        )
        result = self.call_lib(
            "doc_paths_requiring_review", str(repository.path), merge_base
        )
        self.assertEqual(self.entries(result), [])

    def test_documents_that_are_symlinks_in_head_are_not_required(self) -> None:
        repository = self.create_repository(name="symlinks", branch=None)
        merge_base = repository.git("rev-parse", DEFAULT_BRANCH).strip()
        repository.git("switch", "-q", "-c", FEATURE_BRANCH)
        (repository.path / "docs" / "dangling.md").symlink_to("missing.md")
        (repository.path / "docs" / "folder.md").symlink_to("../sub")
        (repository.path / "docs" / "guide.md").unlink()
        (repository.path / "docs" / "guide.md").symlink_to("a.md")
        repository.commit_all("add and switch documents to symlinks")
        result = self.call_lib(
            "doc_paths_requiring_review", str(repository.path), merge_base
        )
        self.assertEqual(self.entries(result), [])

    def test_git_failure_returns_non_zero(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        cases = {
            "存在しない merge-base": (str(self.repository.path), "0" * 40),
            "git repo ではない target": (str(outside), self.merge_base),
        }
        for label, (target_cwd, merge_base) in cases.items():
            with self.subTest(case=label):
                result = self.call_lib(
                    "doc_paths_requiring_review", target_cwd, merge_base
                )
                self.assertNotEqual(result.returncode, 0)


class VersionOnlyChangeTest(WorkspaceTestCase):
    """is_version_only_change <target_cwd> <merge_base> <path>: 版数だけの変更なら 0。"""

    def setUp(self) -> None:
        super().setUp()
        self.repository = self.create_repository(
            extra_files={
                "docs/v1.md": "v1.0.0\n",
                "docs/v2.md": "a 1.2.3 b 4.5.6\n",
                "docs/v3.md": "v1.0.0 本文\n",
                "docs/v4.md": "v1.2\n",
                "docs/v5.md": "version X.Y.Z\n",
                "docs/gone.md": "v1.0.0\n",
            }
        )
        self.merge_base = self.repository.git("rev-parse", DEFAULT_BRANCH).strip()
        repository = self.repository
        repository.write("docs/v1.md", "v1.0.1\n")
        repository.write("docs/v2.md", "a 1.2.4 b 10.0.0\n")
        repository.write("docs/v3.md", "v1.0.1 本文を変えた\n")
        repository.write("docs/v4.md", "v1.3\n")
        repository.write("docs/v5.md", "version 1.2.3\n")
        repository.write("docs/added.md", "v1.0.0\n")
        repository.remove("docs/gone.md")
        repository.write("README.md", README_VERSION_ONLY)
        repository.commit_all("change versions")

    def status(self, path: str) -> int:
        return self.call_lib(
            "is_version_only_change", str(self.repository.path), self.merge_base, path
        ).returncode

    def test_version_only_changes_return_0(self) -> None:
        for path in ("docs/v1.md", "docs/v2.md", "README.md"):
            with self.subTest(path=path):
                self.assertEqual(self.status(path), 0)

    def test_other_changes_and_git_failures_return_1(self) -> None:
        cases = {
            "版数と本文の変更": "docs/v3.md",
            "X.Y.Z の形でない版数": "docs/v4.md",
            "X.Y.Z という文字を版数に書き換えた変更": "docs/v5.md",
            "merge-base に無い文書": "docs/added.md",
            "HEAD に無い文書": "docs/gone.md",
        }
        for label, path in cases.items():
            with self.subTest(case=label):
                self.assertEqual(self.status(path), 1)


class HasReviewRecordTest(WorkspaceTestCase):
    """has_review_record <git_dir> <branch> <base_branch> <merge_base> <path>。"""

    MERGE_BASE = "a" * 40
    OTHER_COMMIT = "b" * 40

    def setUp(self) -> None:
        super().setUp()
        self.git_dir = self.root / "git-dir"
        self.git_dir.mkdir()

    def status(self, path: str, branch: str = FEATURE_BRANCH) -> int:
        return self.call_lib(
            "has_review_record",
            str(self.git_dir),
            branch,
            DEFAULT_BRANCH,
            self.MERGE_BASE,
            path,
        ).returncode

    def test_missing_record_file_returns_1(self) -> None:
        self.assertEqual(self.status("docs/a.md"), 1)

    def test_records_that_count_return_0(self) -> None:
        cases = {
            "現在の branch の記録 (HEAD は問わない)": (
                FEATURE_BRANCH,
                self.OTHER_COMMIT,
                "docs/a.md",
            ),
            "現在の branch の unborn の記録": (FEATURE_BRANCH, "", "docs/a.md"),
            "default branch の merge-base での記録": (
                DEFAULT_BRANCH,
                self.MERGE_BASE,
                "docs/a.md",
            ),
            "空白を含む path": (FEATURE_BRANCH, self.OTHER_COMMIT, "my doc.md"),
        }
        for label, (branch, head, path) in cases.items():
            with self.subTest(case=label):
                self.clear_records(self.git_dir)
                self.write_record(self.git_dir, branch, head, path)
                self.assertEqual(self.status(path), 0)

    def test_records_that_do_not_count_return_1(self) -> None:
        cases = {
            "別の branch の記録": ("other", self.MERGE_BASE, "docs/a.md"),
            "名前の先頭が同じ別の branch": (
                f"{FEATURE_BRANCH}-x",
                self.MERGE_BASE,
                "docs/a.md",
            ),
            "default branch の別の commit での記録": (
                DEFAULT_BRANCH,
                self.OTHER_COMMIT,
                "docs/a.md",
            ),
            "default branch の unborn の記録": (DEFAULT_BRANCH, "", "docs/a.md"),
            "別の path": (FEATURE_BRANCH, self.MERGE_BASE, "docs/b.md"),
            "後ろに文字が続く path": (FEATURE_BRANCH, self.MERGE_BASE, "docs/a.md.bak"),
            "前に文字が付く path": (FEATURE_BRANCH, self.MERGE_BASE, "x/docs/a.md"),
            "glob の文字を含む path": (FEATURE_BRANCH, self.MERGE_BASE, "docs/*.md"),
        }
        for label, (branch, head, path) in cases.items():
            with self.subTest(case=label):
                self.clear_records(self.git_dir)
                self.write_record(self.git_dir, branch, head, path)
                self.assertEqual(self.status("docs/a.md"), 1)

    def test_one_matching_line_among_others_returns_0(self) -> None:
        self.write_record(self.git_dir, "other", self.MERGE_BASE, "docs/a.md")
        self.write_record(self.git_dir, FEATURE_BRANCH, self.OTHER_COMMIT, "README.md")
        self.write_record(self.git_dir, FEATURE_BRANCH, self.OTHER_COMMIT, "docs/a.md")
        self.assertEqual(self.status("docs/a.md"), 0)


class ReviewRecordFileTest(WorkspaceTestCase):
    """review_record_file <git_dir>: 記録ファイルの path。"""

    def test_prints_the_record_file_path_in_the_git_dir(self) -> None:
        git_dir = self.root / "git-dir"
        result = self.call_lib("review_record_file", str(git_dir))
        self.assertEqual(result.returncode, 0, decode(result.stderr))
        self.assertEqual(
            decode(result.stdout).rstrip("\n"), f"{git_dir}/{RECORD_FILE_NAME}"
        )


class PushGateCommandTest(WorkspaceTestCase):
    """push gate: 検査の対象にするコマンドと、検査せずに通すコマンド。"""

    def test_commands_without_a_push_are_allowed(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        for command in (
            "git status",
            'echo "git push は後で実行する"',
            'grep -r "git push" docs',
            "git log --oneline -1",
        ):
            with self.subTest(command=command):
                self.assert_allowed(self.run_gate(command, repository.path))

    def test_code_only_branch_push_is_allowed(self) -> None:
        repository = self.create_cloned_repository()
        repository.write("tool.py", "print('changed')\n")
        repository.commit_all("change code")
        for command in ("git push", PLAIN_PUSH, f"git push -u origin {FEATURE_BRANCH}"):
            with self.subTest(command=command):
                self.assert_allowed(self.run_gate(command, repository.path))

    def test_detached_head_is_allowed(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        self.assert_plain_push_denied(repository)
        repository.git("switch", "-q", "--detach")
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))

    def test_push_on_the_default_branch_is_allowed(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        self.assert_plain_push_denied(repository)
        repository.git("switch", "-q", DEFAULT_BRANCH)
        self.add_document(repository, "docs/master-only.md")
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))

    def test_delete_pushes_are_allowed(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        self.assert_plain_push_denied(repository)
        for command in (
            "git push --delete origin foo",
            "git push -d origin foo",
            "git push origin --delete foo",
            "git push origin :foo",
            "git push origin :foo :bar",
        ):
            with self.subTest(command=command):
                self.assert_allowed(self.run_gate(command, repository.path))

    def test_dry_run_and_help_are_allowed(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        self.assert_plain_push_denied(repository)
        for command in (
            "git push --dry-run",
            "git push -n origin HEAD",
            "git push -h",
            "git push --help",
        ):
            with self.subTest(command=command):
                self.assert_allowed(self.run_gate(command, repository.path))

    def test_existing_tag_only_pushes_are_allowed(self) -> None:
        repository = self.create_cloned_repository()
        repository.git("tag", "v1", DEFAULT_BRANCH)
        repository.git("tag", "v2", DEFAULT_BRANCH)
        self.add_document(repository)
        self.assert_plain_push_denied(repository)
        for command in (
            "git push origin v1",
            "git push origin +v1",
            "git push origin v1 v2",
            "git push --repo=origin v1",
        ):
            with self.subTest(command=command):
                self.assert_allowed(self.run_gate(command, repository.path))

    def test_pushes_that_may_send_the_branch_are_checked(self) -> None:
        repository = self.create_cloned_repository()
        repository.git("tag", "v1", DEFAULT_BRANCH)
        self.add_document(repository)
        for command in (
            "git push",
            f"git push origin {FEATURE_BRANCH}",
            "git push origin v1 HEAD",
            "git push origin no-such-tag",
            "git push -o -d origin HEAD",
            "git push --push-option -d origin HEAD",
            "git push -- origin -d",
        ):
            with self.subTest(command=command):
                reason = self.deny_reason(self.run_gate(command, repository.path))
                self.assertIn(repository.absolute(NEW_DOCUMENT), reason)

    def test_unresolvable_target_is_denied(self) -> None:
        repository = self.create_cloned_repository()
        repository.write("tool.py", "print('changed')\n")
        repository.commit_all("change code")
        (repository.path / "x").mkdir()
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))
        reason = self.deny_reason(self.run_gate("pushd x && git push", repository.path))
        self.assertIn(DENY_HEADLINE, reason)

    def test_two_pushes_in_one_command_are_denied(self) -> None:
        repository = self.create_cloned_repository()
        repository.write("tool.py", "print('changed')\n")
        repository.commit_all("change code")
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))
        for command in (f"{PLAIN_PUSH} && {PLAIN_PUSH}", "git push; git push"):
            with self.subTest(command=command):
                reason = self.deny_reason(self.run_gate(command, repository.path))
                self.assertIn(DENY_HEADLINE, reason)

    def test_head_moving_command_before_the_push_is_denied(self) -> None:
        repository = self.create_cloned_repository()
        repository.write("tool.py", "print('changed')\n")
        repository.commit_all("change code")
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))
        commands = (
            f"git add docs/new.md && git commit -m add && {PLAIN_PUSH}",
            f"git switch other; {PLAIN_PUSH}",
            f"git -C . merge other && {PLAIN_PUSH}",
            f"git commit --amend --no-edit && cd . && {PLAIN_PUSH}",
        )
        for command in commands:
            with self.subTest(command=command):
                reason = self.deny_reason(self.run_gate(command, repository.path))
                self.assertIn(DENY_HEADLINE, reason)
                self.assertIn("HEAD", reason)

    def test_other_commands_around_the_push_are_allowed(self) -> None:
        repository = self.create_cloned_repository()
        repository.write("tool.py", "print('changed')\n")
        repository.commit_all("change code")
        commands = (
            f"git status && {PLAIN_PUSH}",
            f"git fetch origin && {PLAIN_PUSH}",
            f"{PLAIN_PUSH} && git switch {DEFAULT_BRANCH}",
        )
        for command in commands:
            with self.subTest(command=command):
                self.assert_allowed(self.run_gate(command, repository.path))


class PushGateFailClosedTest(WorkspaceTestCase):
    """push gate: 判定できない状態は deny に倒す。"""

    def test_repository_without_origin_is_denied(self) -> None:
        repository = self.create_repository()
        self.add_document(repository)
        reason = self.deny_reason(self.run_gate(PLAIN_PUSH, repository.path))
        self.assertIn(DENY_HEADLINE, reason)
        self.assertIn("remote set-head", reason)

    def test_missing_jq_is_denied(self) -> None:
        repository = self.create_cloned_repository()
        env = {**self.env, "PATH": self.path_without_jq()}
        reason = self.deny_reason(self.run_gate(PLAIN_PUSH, repository.path, env))
        self.assertIn(DENY_HEADLINE, reason)
        self.assertIn("jq", reason)


class PushGateDocumentSelectionTest(WorkspaceTestCase):
    """push gate: 記録を求める文書の選び方と deny の理由。"""

    def test_unreviewed_document_push_is_denied(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        reason = self.deny_reason(self.run_gate(PLAIN_PUSH, repository.path))
        self.assertIn(DENY_HEADLINE, reason)
        self.assertIn(repository.absolute(NEW_DOCUMENT), reason)
        self.assertIn(REVIEW_COMMAND, reason)

    def test_many_unreviewed_documents_are_still_denied(self) -> None:
        repository = self.create_cloned_repository()
        long_dir = "docs/" + "d" * 200
        for index in range(800):
            repository.write(f"{long_dir}/document-{index:04d}.md", f"文書 {index}\n")
        repository.commit_all("add many documents")
        reason = self.deny_reason(self.run_gate(PLAIN_PUSH, repository.path))
        self.assertIn(DENY_HEADLINE, reason)
        self.assertGreater(len(reason.encode("utf-8")), 131072)

    def test_deny_reason_names_the_context_and_the_review_command(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        target = repository.path / "sub"
        reason = self.deny_reason(self.run_gate(PLAIN_PUSH, target))
        self.assertIn(str(target), reason)
        self.assertIn(FEATURE_BRANCH, reason)
        self.assertIn(DEFAULT_BRANCH, reason)
        self.assertIn(f"{REVIEW_COMMAND} {repository.absolute(NEW_DOCUMENT)}", reason)
        self.assertNotIn(f"{target}/{NEW_DOCUMENT}", reason)
        toplevel = repository.git("rev-parse", "--show-toplevel").strip()
        self.assertIn(f"cd {toplevel}", reason)
        for keyword in ("Skill", "args", "版数", "rename", "作業ディレクトリ"):
            with self.subTest(keyword=keyword):
                self.assertIn(keyword, reason)

    def test_deny_reason_lists_every_unreviewed_document(self) -> None:
        repository = self.create_cloned_repository()
        repository.write("README.md", README_VERSION_AND_WORD)
        repository.write(NEW_DOCUMENT, "新しい文書です。\n")
        repository.commit_all("change documents")
        reason = self.deny_reason(self.run_gate(PLAIN_PUSH, repository.path))
        absolutes = [
            repository.absolute("README.md"),
            repository.absolute(NEW_DOCUMENT),
        ]
        command_lines = [
            line for line in reason.splitlines() if f"{REVIEW_COMMAND} " in line
        ]
        self.assertTrue(
            any(all(path in line for path in absolutes) for line in command_lines),
            reason,
        )

    def test_version_only_change_is_allowed(self) -> None:
        repository = self.create_cloned_repository()
        repository.write("README.md", README_VERSION_ONLY)
        repository.commit_all("bump the version")
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))

    def test_version_only_change_is_not_listed_with_an_unreviewed_document(
        self,
    ) -> None:
        repository = self.create_cloned_repository()
        repository.write("README.md", README_VERSION_ONLY)
        repository.write(NEW_DOCUMENT, "新しい文書です。\n")
        repository.commit_all("bump the version and add a document")
        reason = self.assert_plain_push_denied(repository)
        self.assertIn(repository.absolute(NEW_DOCUMENT), reason)
        self.assertNotIn(repository.absolute("README.md"), reason)

    def test_version_and_word_change_is_denied(self) -> None:
        repository = self.create_cloned_repository()
        repository.write("README.md", README_VERSION_AND_WORD)
        repository.commit_all("bump the version and change a word")
        reason = self.assert_plain_push_denied(repository)
        self.assertIn(repository.absolute("README.md"), reason)

    def rename_document(self, repository: Repository, change_content: bool) -> None:
        repository.git("mv", "docs/a.md", "docs/renamed.md")
        if change_content:
            repository.write(
                "docs/renamed.md", LONG_DOCUMENT.replace("20 行目", "二十行目")
            )

    def test_pure_rename_is_allowed(self) -> None:
        repository = self.create_cloned_repository()
        self.rename_document(repository, change_content=False)
        repository.commit_all("rename a document")
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))

    def test_pure_rename_is_not_listed_with_an_unreviewed_document(self) -> None:
        repository = self.create_cloned_repository()
        self.rename_document(repository, change_content=False)
        repository.write(NEW_DOCUMENT, "新しい文書です。\n")
        repository.commit_all("rename a document and add one")
        reason = self.assert_plain_push_denied(repository)
        self.assertIn(repository.absolute(NEW_DOCUMENT), reason)
        self.assertNotIn(repository.absolute("docs/renamed.md"), reason)

    def test_rename_with_a_content_change_requires_the_new_path(self) -> None:
        repository = self.create_cloned_repository()
        self.rename_document(repository, change_content=True)
        repository.commit_all("rename and change a document")
        merge_base = repository.merge_base()
        # fixture の確認: 既定の rename 検出では rename と判定される変更である。
        self.assertTrue(
            any(
                line.startswith("R")
                for line in repository.changed_paths(merge_base, "-M")
            ),
            repository.changed_paths(merge_base, "-M"),
        )
        reason = self.assert_plain_push_denied(repository)
        self.assertIn(repository.absolute("docs/renamed.md"), reason)
        self.assertNotIn(repository.absolute("docs/a.md"), reason)

    def change_excluded_documents_and_delete_one(self, repository: Repository) -> None:
        repository.write("skills/x/SKILL.md", "skill changed\n")
        repository.write("rules/x.md", "rule changed\n")
        repository.write("CLAUDE.md", "instructions changed\n")
        repository.write("skills/y/SKILL.md", "new skill\n")
        repository.remove("docs/guide.md")

    def test_excluded_documents_and_deletions_are_allowed(self) -> None:
        repository = self.create_cloned_repository()
        self.change_excluded_documents_and_delete_one(repository)
        repository.commit_all("change excluded documents")
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))

    def test_excluded_documents_and_deletions_are_not_listed(self) -> None:
        repository = self.create_cloned_repository()
        self.change_excluded_documents_and_delete_one(repository)
        repository.write(NEW_DOCUMENT, "新しい文書です。\n")
        repository.commit_all("change excluded documents and add one")
        reason = self.assert_plain_push_denied(repository)
        self.assertIn(repository.absolute(NEW_DOCUMENT), reason)
        for relative in (
            "skills/x/SKILL.md",
            "rules/x.md",
            "CLAUDE.md",
            "skills/y/SKILL.md",
            "docs/guide.md",
        ):
            with self.subTest(path=relative):
                self.assertNotIn(repository.absolute(relative), reason)

    def test_documents_merged_from_the_default_branch_are_not_required(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        repository.git("switch", "-q", DEFAULT_BRANCH)
        self.add_document(repository, "docs/master-doc.md")
        repository.git("push", "-q", "origin", DEFAULT_BRANCH)
        repository.git("switch", "-q", FEATURE_BRANCH)
        repository.git("merge", "-q", "--no-ff", "--no-edit", DEFAULT_BRANCH)
        self.assertTrue((repository.path / "docs" / "master-doc.md").is_file())
        reason = self.assert_plain_push_denied(repository)
        self.assertIn(repository.absolute(NEW_DOCUMENT), reason)
        self.assertNotIn(repository.absolute("docs/master-doc.md"), reason)
        self.write_record(
            repository.git_dir(), FEATURE_BRANCH, repository.head(), NEW_DOCUMENT
        )
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))


class PushGateRecordMatchingTest(WorkspaceTestCase):
    """push gate: 記録の照合。"""

    def test_record_of_the_current_branch_allows_the_push(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        self.assert_plain_push_denied(repository)
        self.write_record(
            repository.git_dir(), FEATURE_BRANCH, repository.head(), NEW_DOCUMENT
        )
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))

    def test_record_of_another_branch_does_not_allow_the_push(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        self.write_record(
            repository.git_dir(), "other", repository.head(), NEW_DOCUMENT
        )
        reason = self.assert_plain_push_denied(repository)
        self.assertIn(repository.absolute(NEW_DOCUMENT), reason)

    def create_branch_from_the_default_branch_with_a_document(self) -> Repository:
        """master の上で文書を書き、`git switch -c` で作った branch で commit する。"""
        repository = self.create_cloned_repository(branch=None)
        repository.write(NEW_DOCUMENT, "master の上で書いた文書です。\n")
        repository.git("switch", "-q", "-c", FEATURE_BRANCH)
        repository.commit_all("add a document written on master")
        return repository

    def test_default_branch_record_at_the_merge_base_allows_the_push(self) -> None:
        repository = self.create_branch_from_the_default_branch_with_a_document()
        self.assert_plain_push_denied(repository)
        self.write_record(
            repository.git_dir(), DEFAULT_BRANCH, repository.merge_base(), NEW_DOCUMENT
        )
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))

    def test_default_branch_record_at_another_commit_does_not_allow_the_push(
        self,
    ) -> None:
        repository = self.create_branch_from_the_default_branch_with_a_document()
        self.assertNotEqual(repository.head(), repository.merge_base())
        self.write_record(
            repository.git_dir(), DEFAULT_BRANCH, repository.head(), NEW_DOCUMENT
        )
        self.write_record(repository.git_dir(), DEFAULT_BRANCH, "", NEW_DOCUMENT)
        reason = self.assert_plain_push_denied(repository)
        self.assertIn(repository.absolute(NEW_DOCUMENT), reason)

    def test_linked_worktree_target_uses_its_own_records(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        linked_path = self.root / "linked"
        repository.git(
            "worktree",
            "add",
            "-b",
            "wt-feature",
            str(linked_path),
            f"origin/{DEFAULT_BRANCH}",
        )
        linked = Repository(linked_path, self.env)
        self.add_document(linked, "docs/wt.md")
        command = f"cd {shlex.quote(str(linked_path))} && {PLAIN_PUSH}"

        reason = self.deny_reason(self.run_gate(command, repository.path))
        self.assertIn(linked.absolute("docs/wt.md"), reason)
        self.assertNotIn(repository.absolute(NEW_DOCUMENT), reason)

        self.write_record(
            repository.git_dir(), "wt-feature", linked.head(), "docs/wt.md"
        )
        self.deny_reason(self.run_gate(command, repository.path))

        self.write_record(linked.git_dir(), "wt-feature", linked.head(), "docs/wt.md")
        self.assert_allowed(self.run_gate(command, repository.path))

    def test_push_runs_in_the_payload_cwd_not_the_hook_process_cwd(self) -> None:
        repository = self.create_cloned_repository()
        repository.git("switch", "-q", DEFAULT_BRANCH)
        linked_path = self.root / "linked"
        repository.git(
            "worktree",
            "add",
            "-b",
            "wt-feature",
            str(linked_path),
            f"origin/{DEFAULT_BRANCH}",
        )
        linked = Repository(linked_path, self.env)
        self.add_document(linked, "docs/wt.md")
        # 前の Bash 呼び出しで worktree に cd した後の push: payload の cwd は worktree で、
        # hook の process の cwd は master のメインの checkout。
        reason = self.deny_reason(
            self.run_gate(PLAIN_PUSH, linked_path, process_cwd=repository.path)
        )
        self.assertIn(linked.absolute("docs/wt.md"), reason)
        self.write_record(linked.git_dir(), "wt-feature", linked.head(), "docs/wt.md")
        self.assert_allowed(
            self.run_gate(PLAIN_PUSH, linked_path, process_cwd=repository.path)
        )

    def test_push_without_a_usable_payload_cwd_is_denied(self) -> None:
        repository = self.create_cloned_repository()
        repository.write("tool.py", "print('changed')\n")
        repository.commit_all("change code")
        cases = {
            "cwd が無い": None,
            "存在しない directory": self.root / "missing",
        }
        for label, cwd in cases.items():
            with self.subTest(case=label):
                reason = self.deny_reason(
                    self.run_gate(PLAIN_PUSH, cwd, process_cwd=repository.path)
                )
                self.assertIn(DENY_HEADLINE, reason)
                self.assertIn("cwd", reason)


class RecordThenPushTest(WorkspaceTestCase):
    """record-review.sh が書いた記録で push gate が通る (2 つの script の結合)。"""

    def test_review_on_the_branch_allows_the_push(self) -> None:
        repository = self.create_cloned_repository()
        self.add_document(repository)
        self.assert_plain_push_denied(repository)
        self.run_record_hook(
            skill_payload(NEW_DOCUMENT, repository.path), repository.path
        )
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))

    def test_review_on_the_default_branch_before_branching_allows_the_push(
        self,
    ) -> None:
        repository = self.create_cloned_repository(branch=None)
        repository.write(NEW_DOCUMENT, "master の上で書いた文書です。\n")
        self.run_record_hook(
            expansion_payload(NEW_DOCUMENT, repository.path), repository.path
        )
        repository.git("switch", "-q", "-c", FEATURE_BRANCH)
        repository.commit_all("add a document reviewed on master")
        self.assert_allowed(self.run_gate(PLAIN_PUSH, repository.path))
        self.clear_records(repository.git_dir())
        self.assert_plain_push_denied(repository)


class HooksRegistrationTest(unittest.TestCase):
    """hooks.json が 3 つの hook を event と matcher に結びつける。"""

    def groups(self, event: str) -> list[dict]:
        manifest = json.loads(HOOKS_MANIFEST.read_text(encoding="utf-8"))
        return manifest["hooks"].get(event, [])

    def commands(self, group: dict) -> list[str]:
        return [hook.get("command", "") for hook in group["hooks"]]

    def test_each_hook_is_registered_with_its_matcher(self) -> None:
        cases = {
            "PreToolUse": ("Bash", "block-unreviewed-doc-push.sh"),
            "PostToolUse": ("^Skill$", "record-review.sh"),
            "UserPromptExpansion": (None, "record-review.sh"),
        }
        for event, (matcher, script) in cases.items():
            with self.subTest(event=event):
                matching = [
                    group
                    for group in self.groups(event)
                    if f"{PLACEHOLDER_SCRIPTS}{script}" in self.commands(group)
                ]
                self.assertEqual(len(matching), 1, self.groups(event))
                self.assertEqual(matching[0].get("matcher"), matcher)


class ScriptSourceTest(unittest.TestCase):
    """新しい script が bash 3.2 (macOS) で動く書き方であること。"""

    SCRIPTS = (RECORD_HOOK, PUSH_GATE, RECORDS_LIB)

    def code_lines(self, path: Path) -> str:
        # コメント行は構文の名前を説明に含みうるため対象外にする。
        return "\n".join(
            line
            for line in path.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("#")
        )

    def test_scripts_start_with_a_bash_shebang(self) -> None:
        for path in self.SCRIPTS:
            with self.subTest(script=path.name):
                self.assertTrue(
                    path.read_text(encoding="utf-8").startswith("#!/bin/bash\n")
                )

    def test_scripts_avoid_constructs_missing_from_bash_3_2(self) -> None:
        for path in self.SCRIPTS:
            code = self.code_lines(path)
            for construct in BASH4_ONLY_CONSTRUCTS:
                with self.subTest(script=path.name, construct=construct):
                    self.assertNotIn(construct, code)

    def test_records_lib_does_not_use_locale_dependent_classes(self) -> None:
        code = self.code_lines(RECORDS_LIB)
        for character_class in LOCALE_DEPENDENT_CLASSES:
            with self.subTest(character_class=character_class):
                self.assertNotIn(character_class, code)


if __name__ == "__main__":
    unittest.main()
