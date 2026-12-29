"""pre-merge-antigravity-review plugin の wrapper と plugin 構造の契約を検査する。

wrapper (`scripts/run-pre-merge-antigravity-review.sh`) の検査は fake `agy` と fake `gh` を
使う。fake `agy` は受け取った引数・cwd・cwd の中のファイル・cwd が git の work tree の中かを
記録し、環境変数で指定された書き換えを review の対象のリポジトリに行ったうえで、指定された
stdout と exit code を返す。fake `gh` は受け取った引数と cwd を記録し、環境変数で指定された
JSON を stdout に出して、指定された exit code で終わる。wrapper に渡す PATH は fake の置き場所と、
wrapper が使うコマンドへの symlink の置き場所だけで組み立てるため、実物の agy と gh は起動しない。
git だけは symlink ではなく、呼び出しを記録してから本物の git を実行する shim を置く。

review の対象のリポジトリは、tempfile の一時ディレクトリの中で、master に commit し、
`refs/remotes/origin/master` を update-ref で作り、feature branch で commit して作る。
fake gh は既定で、この repo の HEAD を PR の head、master の commit を PR の base commit と
して返す。wrapper の fetch の検査は、同じ一時ディレクトリに作る local の bare repository を
origin にして行い、ネットワークを使わない。wrapper の一時ディレクトリが残らないことは、
TMPDIR をテスト専用の空ディレクトリにして、終了後も空であることで確かめる。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGINS_DIR = ROOT / "plugins"
PLUGIN_NAME = "pre-merge-antigravity-review"
PLUGIN_DIR = PLUGINS_DIR / PLUGIN_NAME
PLUGIN_JSON = PLUGIN_DIR / ".claude-plugin" / "plugin.json"
PLUGIN_README = PLUGIN_DIR / "README.md"
WRAPPER_NAME = "run-pre-merge-antigravity-review.sh"
WRAPPER = PLUGIN_DIR / "scripts" / WRAPPER_NAME
REVIEWER_AGENT = PLUGIN_DIR / "agents" / "antigravity-reviewer.md"
ADVISOR_PLUGIN_JSON = (
    PLUGINS_DIR / "antigravity-advisor" / ".claude-plugin" / "plugin.json"
)
MARKETPLACE_JSON = ROOT / ".claude-plugin" / "marketplace.json"
REPO_README = ROOT / "README.md"

EXPECTED_VERSION = "1.0.1"
EXPECTED_DESCRIPTION = (
    "merge 前に Antigravity (agy) で PR の差分を read-only でレビューし、"
    "レビューを終えていない PR の merge を止める"
)
EXPECTED_KEYWORDS = [
    "antigravity",
    "agy",
    "review",
    "pre-merge",
    "gate",
    "hook",
    "gemini",
]
# marketplace.json で、この plugin の項目を直前に置く plugin。
PRECEDING_MARKETPLACE_PLUGIN = "antigravity-advisor"
REVIEWER_SUBAGENT_TYPE = "pre-merge-antigravity-review:antigravity-reviewer"
# 親が runner を起動するときに渡す固定の prompt。
LAUNCH_PROMPT = (
    "current branch の PR の merge-base..head 差分に対して、agent body の契約に従い "
    "agy による review を 1 回実行し、parent-safe な markdown report を返してください。"
)
WRAPPER_LAUNCH_COMMAND = (
    'bash "${CLAUDE_PLUGIN_ROOT}/scripts/run-pre-merge-antigravity-review.sh"'
)
# runner が plugin cache にある wrapper を列挙するコマンド。wrapper の起動を検査する hook が
# pipeline を含む形を deny するため、pipeline を使わない。
FALLBACK_LOOKUP_COMMAND = (
    'for candidate in "$HOME"/.claude/plugins/cache/*/pre-merge-antigravity-review/*/'
    "scripts/run-pre-merge-antigravity-review.sh; do "
    'if [ -f "$candidate" ]; then echo "$candidate"; fi; done'
)
# wrapper が review を終えたときに git-dir 直下に書く仮の記録と、hook が昇格した記録。
PENDING_RECORD = ".claude-pre-merge-antigravity-reviewed.pending"
FINAL_RECORD = ".claude-pre-merge-antigravity-reviewed"
# 文書だけの PR で、wrapper が agy を起動せずに stdout に出す 1 行。
SKIPPED_OUTPUT = "Review skipped: text-only changes"
# wrapper が終了するときに git-dir 直下に書く、終了コードと回答のファイル。
RESULT_FILE = ".claude-pre-merge-antigravity-result"
# Bash が background に移されたときに、runner が結果を待つコマンド。1 回の長さは、background
# subagent の Bash が background へ移される 180 秒より短くする。
WAIT_COMMAND = (
    'RESULT="$(git rev-parse --absolute-git-dir)/.claude-pre-merge-antigravity-result"; '
    "end=$((SECONDS + 150)); until grep -q '^exit=' \"$RESULT\" 2>/dev/null "
    '|| [ "$SECONDS" -ge "$end" ]; do sleep 5; done; '
    "if grep -q '^exit=' \"$RESULT\" 2>/dev/null; "
    'then echo "finished"; else echo "running"; fi'
)
# 既存の wrapper 検出 gate が Bash の command と照合する文字列。この plugin の wrapper の
# 名前と runner の command は、これらを部分文字列として含まない。
GATE_MATCH_STRINGS = (
    "run-pre-merge-codex-review.sh",
    "run-pre-push-codex-review.sh",
    "run-codex-advisor.sh",
)

LOG_PREFIX = "[run-pre-merge-antigravity-review]"
AGY_CWD_PREFIX = "pre-merge-antigravity-review-cwd"
STATE_DIRECTORY_PREFIX = "pre-merge-antigravity-review-state"
DIFF_FILE_NAME = "changes.diff"
# wrapper が差分のファイルを作るときに git diff に付けるオプション。
DIFF_OPTIONS = (
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--ignore-submodules=none",
    "--src-prefix=a/",
    "--dst-prefix=b/",
)
# fake gh が既定で返す PR の番号。prompt に含まれることを確かめやすい値にする。
PR_NUMBER = 4817
# wrapper が gh に求める PR の項目。
PULL_REQUEST_FIELDS = "number,baseRefName,headRefOid,baseRefOid"
# fake gh の JSON から項目を除くときに、値の代わりに渡す印。
MISSING = object()
# どの repo にも無い、形式としては正しい commit の名前。
UNKNOWN_COMMIT = "0123456789abcdef0123456789abcdef01234567"

# wrapper が agy に必ず渡す権限設定。ファイルの書き込み・shell・MCP・URL の取得・実行・
# download を拒否し、$HOME の下の認証情報の置き場所の読み取りを拒否する。
FIXED_DENY_RULES = [
    "write_file(*)",
    "command(*)",
    "mcp(*)",
    "read_url(*)",
    "execute_url(*)",
    "download_url(*)",
]
CREDENTIAL_LOCATIONS = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".config",
    ".gemini",
    ".claude",
    ".netrc",
    ".git-credentials",
    ".docker",
    ".kube",
)
# header で、実行時の $HOME の値の代わりに書く文字列。
HOME_PLACEHOLDER = "<HOME>"


def deny_rules(*homes: str) -> list[str]:
    """wrapper が渡す deny の規則。認証情報の置き場所は、homes の順に各 home を前に付けた
    絶対パスで書く。"""
    return [
        *FIXED_DENY_RULES,
        *(
            f"read_file({home}/{name})"
            for home in homes
            for name in CREDENTIAL_LOCATIONS
        ),
    ]


def settings_argument(*homes: str) -> str:
    """wrapper が --settings に渡す、空白を含まない JSON の文字列。"""
    return json.dumps(
        {"allowNonWorkspaceAccess": True, "permissions": {"deny": deny_rules(*homes)}},
        separators=(",", ":"),
        ensure_ascii=False,
    )


SETTINGS_TEMPLATE = settings_argument(HOME_PLACEHOLDER)

# wrapper が prompt に literal に書く、agy に求める回答の形式の各行。
ANSWER_FORMAT_LINES = (
    "Status: pass",
    "Status: findings",
    "## Finding 1",
    "- Severity: P0 | P1 | P2 | P3",
    "- Confidence: high | medium | low",
    "- Location: <path>:<line or range>",
    "- Cause class: <conceptual cause>",
    "- Violated invariant: <expected property>",
    "- Impact: <what goes wrong, for which input or state>",
    "- Verification: verified | partially-verified | unverified",
    "- Fix direction: <conceptual remediation>",
    "- Disposition: must-fix-before-merge | may-defer",
)
# runner が report の finding の節に書く項目の行。
REPORT_FINDING_LINES = (
    "## Finding <ID>",
    "- Severity: P1 | P2 | P3",
    "- Source severity: P0 | P1 | P2 | P3 | unknown",
    "- Confidence: high | medium | low",
    "- Location: <path>:<line or range>",
    "- Cause class: <conceptual cause>",
    "- Violated invariant: <expected property>",
    "- Impact: <decision-relevant impact>",
    "- Verification: verified | partially-verified | unverified",
    "- Fix direction: <conceptual remediation>",
    "- Disposition: must-fix-before-merge | may-defer",
)

# wrapper の終了コードと、runner が report に書く Failure class の対応。
FAILURE_CLASS_BY_EXIT = {
    1: "other",
    2: "invalid-request",
    3: "tool-unavailable",
    4: "agy-failed",
    5: "workspace-modified",
    6: "incomplete-response",
    7: "pr-resolution",
    8: "dirty-worktree",
    9: "empty-diff",
}
FAILURE_CLASSES = (
    "invalid-request",
    "tool-unavailable",
    "agy-failed",
    "workspace-modified",
    "incomplete-response",
    "pr-resolution",
    "dirty-worktree",
    "empty-diff",
    "other",
)
# 複数の失敗条件が同時に成り立つときに採用する exit code の順。
EXIT_PRECEDENCE = "5 (workspace-modified) > 4 (agy-failed) > 6 (incomplete-response)"

# wrapper を起動する bash。macOS では bash 3.2 の /bin/bash を使い、互換性を検査する。
BASH = "/bin/bash" if Path("/bin/bash").exists() else shutil.which("bash")
REAL_GIT = shutil.which("git")

# wrapper と fake のコマンドが使いうるコマンド。PATH を組み立てるときに、見つかったものだけを
# symlink で並べる。git は shim を置くため含めない。agy と gh は fake を置くため含めない。
TOOL_COMMANDS = (
    "awk",
    "basename",
    "bash",
    "cat",
    "chmod",
    "cmp",
    "cp",
    "cut",
    "date",
    "diff",
    "dirname",
    "env",
    "find",
    "grep",
    "head",
    "id",
    "jq",
    "ls",
    "mkdir",
    "mktemp",
    "mv",
    "od",
    "printf",
    "readlink",
    "realpath",
    "rm",
    "rmdir",
    "sed",
    "sh",
    "sleep",
    "sort",
    "stat",
    "tail",
    "test",
    "touch",
    "tr",
    "uniq",
    "wc",
)

# FAKE_GIT_LOG が設定されているときだけ、git の呼び出し (GIT_OPTIONAL_LOCKS の値と引数)
# を記録してから本物の git を実行する shim。FAKE_GIT_TRIGGER_ARG の引数を含む呼び出しでは、
# 本物の git の後に、FAKE_GIT_COMMIT_AFTER の repo で空の commit を作り、FAKE_GIT_CREATE_AFTER
# のファイルを作る (HEAD の照合から実行前の記録までの間に、別の操作で HEAD や working tree が
# 変わった状態を作るため)。FAKE_GIT_UPDATE_REF_AFTER の `<ref> <commit>` があれば cwd の repo の
# ref を更新する (並列に動く他の fetch が、同じ ref を先に更新した状態を作るため)。
GIT_SHIM_TEMPLATE = r"""#!/bin/bash
if [ -n "${FAKE_GIT_LOG:-}" ]; then
  {
    printf 'optional_locks=%s' "${GIT_OPTIONAL_LOCKS:-}"
    for arg in "$@"; do
      printf ' %s' "$arg"
    done
    printf '\n'
  } >> "$FAKE_GIT_LOG"
fi
if [ -n "${FAKE_GIT_TRIGGER_ARG:-}" ]; then
  for arg in "$@"; do
    if [ "$arg" = "$FAKE_GIT_TRIGGER_ARG" ]; then
      "__REAL_GIT__" "$@"
      status=$?
      if [ -n "${FAKE_GIT_COMMIT_AFTER:-}" ]; then
        "__REAL_GIT__" -C "$FAKE_GIT_COMMIT_AFTER" -c core.hooksPath=/dev/null \
          commit --quiet --allow-empty -m "commit by another operation" > /dev/null 2>&1
      fi
      if [ -n "${FAKE_GIT_CREATE_AFTER:-}" ]; then
        printf 'created by another operation\n' > "$FAKE_GIT_CREATE_AFTER"
      fi
      if [ -n "${FAKE_GIT_UPDATE_REF_AFTER:-}" ]; then
        "__REAL_GIT__" update-ref $FAKE_GIT_UPDATE_REF_AFTER
      fi
      exit "$status"
    fi
  done
fi
exec "__REAL_GIT__" "$@"
"""

# 受け取った引数・cwd・cwd の中のファイルを記録し、環境変数で指定された書き換えと出力を
# 行う fake agy。リポジトリへの書き換えは wrapper の git の呼び出しとして記録しない。
FAKE_AGY_SCRIPT = r"""#!/bin/bash
unset FAKE_GIT_LOG
record_dir="${FAKE_AGY_RECORD_DIR:?}"
printf 'invoked\n' >> "$record_dir/invocations"
: > "$record_dir/args"
for arg in "$@"; do
  printf '%s\0' "$arg" >> "$record_dir/args"
done
pwd -P > "$record_dir/cwd"
mkdir -p "$record_dir/cwd-files"
cp -R ./. "$record_dir/cwd-files"/
if git rev-parse --is-inside-work-tree > /dev/null 2>&1; then
  printf 'inside\n' > "$record_dir/cwd-git"
else
  printf 'outside\n' > "$record_dir/cwd-git"
fi
if [ -n "${FAKE_AGY_OBSERVE:-}" ]; then
  cat "$FAKE_AGY_OBSERVE" > "$FAKE_AGY_OBSERVED"
fi
if [ -n "${FAKE_AGY_REPLACE:-}" ]; then
  printf '%s' "$FAKE_AGY_REPLACE_WITH" > "$FAKE_AGY_REPLACE"
fi
if [ -n "${FAKE_AGY_TERMINATE_PARENT:-}" ]; then
  kill -TERM "$PPID"
fi
if [ -n "${FAKE_AGY_CREATE_FILE:-}" ]; then
  printf 'created by fake agy\n' > "$FAKE_AGY_CREATE_FILE"
fi
if [ -n "${FAKE_AGY_APPEND_FILE:-}" ]; then
  printf 'appended by fake agy\n' >> "$FAKE_AGY_APPEND_FILE"
fi
if [ -n "${FAKE_AGY_COMMIT:-}" ]; then
  git -C "$FAKE_AGY_REPO" commit --quiet --allow-empty -m "commit by fake agy" > /dev/null 2>&1
fi
if [ -n "${FAKE_AGY_SYMBOLIC_REF:-}" ]; then
  git -C "$FAKE_AGY_REPO" symbolic-ref HEAD "$FAKE_AGY_SYMBOLIC_REF"
fi
if [ -n "${FAKE_AGY_ADD_REF:-}" ]; then
  git -C "$FAKE_AGY_REPO" update-ref "$FAKE_AGY_ADD_REF" HEAD
fi
if [ -n "${FAKE_AGY_CONFIG_KEY:-}" ]; then
  git -C "$FAKE_AGY_REPO" config "$FAKE_AGY_CONFIG_KEY" "${FAKE_AGY_CONFIG_VALUE:-}"
fi
if [ -n "${FAKE_AGY_STDERR:-}" ]; then
  printf '%s\n' "$FAKE_AGY_STDERR" >&2
fi
if [ -n "${FAKE_AGY_STDOUT_FILE:-}" ]; then
  cat "$FAKE_AGY_STDOUT_FILE"
fi
exit "${FAKE_AGY_EXIT:-0}"
"""

# 受け取った引数と cwd を記録し、FAKE_GH_STDOUT の JSON を stdout に、FAKE_GH_STDERR を
# stderr に出して、FAKE_GH_EXIT で終わる fake gh。
FAKE_GH_SCRIPT = r"""#!/bin/bash
unset FAKE_GIT_LOG
record_dir="${FAKE_GH_RECORD_DIR:?}"
printf 'invoked\n' >> "$record_dir/gh-invocations"
: > "$record_dir/gh-args"
for arg in "$@"; do
  printf '%s\0' "$arg" >> "$record_dir/gh-args"
done
pwd -P > "$record_dir/gh-cwd"
printf '%s' "${FAKE_GH_STDOUT:-}"
if [ -n "${FAKE_GH_STDERR:-}" ]; then
  printf '%s\n' "$FAKE_GH_STDERR" >&2
fi
exit "${FAKE_GH_EXIT:-0}"
"""

JAPANESE_CHARACTER = re.compile(r"[぀-ヿ㐀-鿿]")
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
ISSUE_OR_PR_REFERENCE = re.compile(r"(?<![\w&])#\d+\b")
# wrapper に残さない語。Failure class の名前 `invalid-request` を除き、小文字にした本文と
# 照合する。
WORDS_ABSENT_FROM_WRAPPER = ("advisor", "相談", "request")
FAILURE_CLASS_CONTAINING_A_WORD = "invalid-request"


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def load_json(path: Path) -> dict:
    return json.loads(read_text(path))


def success_payload(response: str, **extra: object) -> dict:
    """agy の成功時の stdout と同じ形の JSON object。"""
    payload: dict = {
        "conversation_id": "conversation-1",
        "status": "SUCCESS",
        "response": response,
        "duration_seconds": 1.5,
        "num_turns": 2,
        "usage": {"input_tokens": 120, "output_tokens": 40},
    }
    payload.update(extra)
    return payload


def frontmatter_fields(text: str) -> dict[str, str]:
    """平坦な `key: value` 形式の frontmatter を辞書にする。"""
    match = FRONTMATTER.match(text)
    if match is None:
        return {}
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    return fields


def body_after_frontmatter(text: str) -> str:
    match = FRONTMATTER.match(text)
    return text if match is None else text[match.end() :]


def git_environment(home: Path) -> dict[str, str]:
    """利用者の git 設定と GIT_* 変数の影響を受けない、テスト用 git 操作の環境。"""
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_") and not key.startswith("ANTIGRAVITY_")
    }
    environment.update(
        {
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }
    )
    return environment


def run_git_bytes(repo: Path, home: Path, *args: str) -> bytes:
    assert REAL_GIT is not None
    return subprocess.run(
        [REAL_GIT, *args],
        cwd=str(repo),
        env=git_environment(home),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    ).stdout


def run_git(repo: Path, home: Path, *args: str) -> str:
    return run_git_bytes(repo, home, *args).decode("utf-8")


def init_pull_request_repository(repo: Path, home: Path) -> None:
    """master に commit し、origin/master を作り、feature branch で commit した repo を作る。

    feature branch は base.txt を変え、feature.txt を加える。sub/kept.txt は master の
    commit にだけ置く。
    """
    repo.mkdir(parents=True)
    run_git(repo, home, "init", "--quiet", "--initial-branch=master")
    run_git(repo, home, "config", "user.name", "pre-merge-antigravity-review test")
    run_git(
        repo,
        home,
        "config",
        "user.email",
        "pre-merge-antigravity-review@example.invalid",
    )
    run_git(repo, home, "config", "commit.gpgsign", "false")
    (repo / "base.txt").write_text("base line\n", encoding="utf-8")
    (repo / "sub").mkdir()
    (repo / "sub" / "kept.txt").write_text("kept\n", encoding="utf-8")
    run_git(repo, home, "add", "base.txt", "sub/kept.txt")
    run_git(repo, home, "commit", "--quiet", "-m", "base")
    run_git(repo, home, "update-ref", "refs/remotes/origin/master", "HEAD")
    run_git(repo, home, "switch", "--quiet", "-c", "feature")
    (repo / "base.txt").write_text("base line\nchanged on feature\n", encoding="utf-8")
    (repo / "feature.txt").write_text("feature line\n", encoding="utf-8")
    run_git(repo, home, "add", "base.txt", "feature.txt")
    run_git(repo, home, "commit", "--quiet", "-m", "feature")


def directory_digest(directory: Path) -> dict[str, str]:
    """ディレクトリ配下の各ファイルの相対パスと内容の SHA-256。"""
    return {
        path.relative_to(directory).as_posix(): hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in sorted(directory.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


class WrapperHarness(unittest.TestCase):
    """fake agy・fake gh と隔離した PATH・TMPDIR で wrapper を実行する共通部分。

    wrapper の挙動の検査は、どれも最初に終了コードを確かめる。
    """

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(os.path.realpath(temporary.name))
        self.home = self.base / "home"
        self.records = self.base / "records"
        self.wrapper_tmpdir = self.base / "wrapper-tmp"
        self.workdir = self.base / "workdir"
        self.fake_agy_bin = self.base / "fake-agy-bin"
        self.fake_gh_bin = self.base / "fake-gh-bin"
        self.agy_stdout_file = self.base / "agy-stdout"
        for directory in (
            self.home,
            self.records,
            self.wrapper_tmpdir,
            self.workdir,
            self.fake_agy_bin,
            self.fake_gh_bin,
        ):
            directory.mkdir()
        for directory, name, script in (
            (self.fake_agy_bin, "agy", FAKE_AGY_SCRIPT),
            (self.fake_gh_bin, "gh", FAKE_GH_SCRIPT),
        ):
            fake = directory / name
            fake.write_text(script, encoding="utf-8")
            fake.chmod(0o755)
        self.repo = self.base / "repo"
        init_pull_request_repository(self.repo, self.home)
        # master の commit。PR の base commit (baseRefOid) の既定値で、merge-base でもある。
        self.base_commit = self.git("rev-parse", "master").strip()

    def git(self, *args: str) -> str:
        return run_git(self.repo, self.home, *args)

    def pull_request_payload(self, **overrides: object) -> dict:
        """`gh pr view --json number,baseRefName,headRefOid,baseRefOid` の stdout と同じ形の
        JSON object。headRefOid の既定値は呼び出した時点のローカルの HEAD。値に MISSING を
        渡したキーは含めない。"""
        payload: dict = {
            "baseRefName": "master",
            "baseRefOid": self.base_commit,
            "headRefOid": self.git("rev-parse", "HEAD").strip(),
            "number": PR_NUMBER,
        }
        payload.update(overrides)
        return {key: value for key, value in payload.items() if value is not MISSING}

    def add_local_origin(self) -> Path:
        """テストの一時ディレクトリに bare repository を作って origin として登録し、master を
        push する。ネットワークを使わずに wrapper の fetch を検査するために使う。"""
        origin = self.base / "origin.git"
        run_git(
            self.base,
            self.home,
            "init",
            "--quiet",
            "--bare",
            "--initial-branch=master",
            str(origin),
        )
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "--quiet", "origin", "master")
        return origin

    def recorded_git_calls(self, git_log: Path) -> list[str]:
        return read_text(git_log).splitlines() if git_log.exists() else []

    def recorded_fetch_calls(self, git_log: Path) -> list[str]:
        return [
            call for call in self.recorded_git_calls(git_log) if " fetch " in f"{call} "
        ]

    def tool_bin(self, *, with_jq: bool) -> Path:
        """wrapper が使うコマンドへの symlink と git の shim だけを置いたディレクトリ。"""
        name = "tool-bin" if with_jq else "tool-bin-without-jq"
        directory = self.base / name
        if directory.exists():
            return directory
        directory.mkdir()
        for command in TOOL_COMMANDS:
            if command == "jq" and not with_jq:
                continue
            found = shutil.which(command)
            if found is not None:
                (directory / command).symlink_to(found)
        if REAL_GIT is not None:
            shim = directory / "git"
            shim.write_text(
                GIT_SHIM_TEMPLATE.replace("__REAL_GIT__", REAL_GIT), encoding="utf-8"
            )
            shim.chmod(0o755)
        return directory

    def wrapper_environment(
        self,
        *,
        with_agy: bool,
        with_gh: bool,
        with_jq: bool,
        extra_env: dict[str, str],
    ) -> dict[str, str]:
        path_entries = [str(self.tool_bin(with_jq=with_jq))]
        if with_gh:
            path_entries.insert(0, str(self.fake_gh_bin))
        if with_agy:
            path_entries.insert(0, str(self.fake_agy_bin))
        environment = {
            "PATH": os.pathsep.join(path_entries),
            "HOME": str(self.home),
            "TMPDIR": str(self.wrapper_tmpdir),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CEILING_DIRECTORIES": str(self.base),
            "FAKE_AGY_RECORD_DIR": str(self.records),
            "FAKE_GH_RECORD_DIR": str(self.records),
            "FAKE_AGY_REPO": str(self.repo),
        }
        environment.update(extra_env)
        return environment

    def run_wrapper(
        self,
        args: list[str] | None = None,
        *,
        cwd: Path | None = None,
        agy_stdout: str | dict | list | None = None,
        agy_exit: int = 0,
        gh_stdout: str | dict | None = None,
        gh_exit: int = 0,
        with_agy: bool = True,
        with_gh: bool = True,
        with_jq: bool = True,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if agy_stdout is None:
            agy_stdout = success_payload("Status: pass")
        if isinstance(agy_stdout, (dict, list)):
            agy_stdout = json.dumps(agy_stdout, ensure_ascii=False)
        self.agy_stdout_file.write_text(agy_stdout, encoding="utf-8")
        if gh_stdout is None:
            gh_stdout = self.pull_request_payload()
        if isinstance(gh_stdout, dict):
            gh_stdout = json.dumps(gh_stdout, ensure_ascii=False)
        fake_env = {
            "FAKE_AGY_STDOUT_FILE": str(self.agy_stdout_file),
            "FAKE_AGY_EXIT": str(agy_exit),
            "FAKE_GH_STDOUT": gh_stdout,
            "FAKE_GH_EXIT": str(gh_exit),
        }
        fake_env.update(extra_env or {})
        return subprocess.run(
            [BASH, str(WRAPPER), *(args or [])],
            cwd=str(cwd or self.repo),
            env=self.wrapper_environment(
                with_agy=with_agy,
                with_gh=with_gh,
                with_jq=with_jq,
                extra_env=fake_env,
            ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            check=False,
            timeout=60,
        )

    def invocation_count(self, name: str) -> int:
        invocations = self.records / name
        if not invocations.exists():
            return 0
        return len(read_text(invocations).splitlines())

    def agy_invocation_count(self) -> int:
        return self.invocation_count("invocations")

    def gh_invocation_count(self) -> int:
        return self.invocation_count("gh-invocations")

    def recorded_null_separated(self, name: str) -> list[str]:
        raw = (self.records / name).read_bytes().decode("utf-8")
        if raw == "":
            return []
        self.assertTrue(raw.endswith("\0"), f"{name} の記録が壊れている")
        return raw[:-1].split("\0")

    def recorded_args(self) -> list[str]:
        return self.recorded_null_separated("args")

    def recorded_gh_args(self) -> list[str]:
        return self.recorded_null_separated("gh-args")

    def recorded_prompt(self) -> str:
        args = self.recorded_args()
        self.assertEqual("-p", args[-2])
        return args[-1]

    def recorded_cwd(self) -> str:
        return read_text(self.records / "cwd").strip()

    def recorded_gh_cwd(self) -> str:
        return read_text(self.records / "gh-cwd").strip()

    def recorded_cwd_files(self) -> dict[str, bytes]:
        snapshot = self.records / "cwd-files"
        return {
            path.relative_to(snapshot).as_posix(): path.read_bytes()
            for path in sorted(snapshot.rglob("*"))
            if path.is_file()
        }

    def recorded_deny_rules(self) -> list[str]:
        args = self.recorded_args()
        return json.loads(args[args.index("--settings") + 1])["permissions"]["deny"]

    def merge_base(self, base_ref: str = "refs/remotes/origin/master") -> str:
        return self.git("merge-base", "HEAD", base_ref).strip()

    def expected_diff(self, base_ref: str = "refs/remotes/origin/master") -> bytes:
        """merge-base から HEAD までの差分を、wrapper と同じオプションで求める。"""
        return run_git_bytes(
            self.repo,
            self.home,
            "diff",
            *DIFF_OPTIONS,
            self.merge_base(base_ref),
            "HEAD",
        )

    def assert_succeeded(
        self, result: subprocess.CompletedProcess[str], response: str
    ) -> None:
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn(
            result.stdout,
            (response, response + "\n"),
            "stdout には .response の本文だけを出す",
        )
        self.assertEqual("", result.stderr, "成功の経路では stderr に何も出さない")
        self.assertEqual(1, self.gh_invocation_count(), "gh は 1 回だけ起動する")
        self.assertEqual(1, self.agy_invocation_count(), "agy は 1 回だけ起動する")

    def assert_failed(
        self,
        result: subprocess.CompletedProcess[str],
        expected_exit: int,
        *,
        agy_invoked: bool,
        gh_invoked: bool | None = None,
    ) -> None:
        self.assertEqual(expected_exit, result.returncode, result.stderr)
        self.assertEqual("", result.stdout, "失敗時は stdout に何も出さない")
        self.assertTrue(
            result.stderr.startswith(f"{LOG_PREFIX} "),
            f"stderr の行の先頭に {LOG_PREFIX} を付ける: {result.stderr!r}",
        )
        self.assertRegex(
            result.stderr, JAPANESE_CHARACTER, "失敗の理由を stderr に日本語で出す"
        )
        self.assertEqual(
            1 if agy_invoked else 0,
            self.agy_invocation_count(),
            "agy の起動回数",
        )
        if gh_invoked is not None:
            self.assertEqual(
                1 if gh_invoked else 0,
                self.gh_invocation_count(),
                "gh の起動回数",
            )

    def assert_wrapper_tmpdir_is_empty(self) -> None:
        self.assertEqual(
            [],
            sorted(path.name for path in self.wrapper_tmpdir.iterdir()),
            "wrapper の一時ディレクトリを残さない",
        )


class WrapperSuccessTest(WrapperHarness):
    """成功時に .response だけを出し、agy を決まった引数・cwd・差分のファイルで起動する。"""

    def test_prints_only_the_response_text(self) -> None:
        response = (
            "Status: findings\n\n## Finding 1\n\n- Severity: P2\n"
            '- Impact: "引用符" と\tタブ、`%s` や \\ を含む。'
        )
        result = self.run_wrapper(agy_stdout=success_payload(response))
        self.assert_succeeded(result, response)

    def test_success_keeps_stderr_empty_even_when_agy_writes_stderr(self) -> None:
        result = self.run_wrapper(extra_env={"FAKE_AGY_STDERR": "agy progress line"})
        self.assert_succeeded(result, "Status: pass")

    def test_empty_denied_actions_list_is_a_success(self) -> None:
        result = self.run_wrapper(
            agy_stdout=success_payload("Status: pass", denied_actions=[])
        )
        self.assert_succeeded(result, "Status: pass")

    def test_agy_command_line_puts_the_prompt_flag_last(self) -> None:
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        args = self.recorded_args()
        self.assertEqual(
            [
                "--mode",
                "plan",
                "--output-format",
                "json",
                "--settings",
                settings_argument(str(self.home)),
                "--print-timeout",
                "25m",
                "-p",
                args[-1],
            ],
            args,
        )
        self.assertNotIn("--add-dir", args)

    def test_settings_deny_writes_shell_mcp_url_access_and_credential_reads(
        self,
    ) -> None:
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        args = self.recorded_args()
        self.assertEqual(1, args.count("--settings"))
        self.assertEqual(
            {
                "allowNonWorkspaceAccess": True,
                "permissions": {"deny": deny_rules(str(self.home))},
            },
            json.loads(args[args.index("--settings") + 1]),
        )

    def test_home_through_a_symlink_gets_rules_for_both_paths(self) -> None:
        real_home = self.base / "real-home"
        real_home.mkdir()
        linked_home = self.base / "linked-home"
        linked_home.symlink_to(real_home, target_is_directory=True)
        result = self.run_wrapper(extra_env={"HOME": f"{linked_home}/"})
        self.assert_succeeded(result, "Status: pass")
        # 論理的な path の 10 規則に、物理的な path の 10 規則が続く。
        self.assertEqual(
            deny_rules(str(linked_home), str(real_home)), self.recorded_deny_rules()
        )

    def test_symlinked_credential_locations_also_deny_their_targets(self) -> None:
        elsewhere = self.base / "elsewhere"
        (elsewhere / "aws-real").mkdir(parents=True)
        (elsewhere / "netrc-real").write_text("machine example\n", encoding="utf-8")
        (self.home / ".aws").symlink_to(
            elsewhere / "aws-real", target_is_directory=True
        )
        (self.home / ".netrc").symlink_to(elsewhere / "netrc-real")
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        self.assertEqual(
            deny_rules(str(self.home))
            + [
                f"read_file({elsewhere}/aws-real)",
                f"read_file({elsewhere}/netrc-real)",
            ],
            self.recorded_deny_rules(),
        )

    def test_agy_cwd_is_a_directory_under_tmpdir_outside_work_trees(self) -> None:
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        agy_cwd = Path(self.recorded_cwd())
        self.assertEqual(Path(os.path.realpath(self.wrapper_tmpdir)), agy_cwd.parent)
        self.assertTrue(agy_cwd.name.startswith(f"{AGY_CWD_PREFIX}."), agy_cwd.name)
        self.assertEqual("outside", read_text(self.records / "cwd-git").strip())

    def test_agy_cwd_holds_only_the_merge_base_to_head_diff(self) -> None:
        expected = self.expected_diff()
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        self.assertEqual({DIFF_FILE_NAME: expected}, self.recorded_cwd_files())
        self.assertIn(b"+++ b/feature.txt", expected)
        self.assertIn(b"--- a/base.txt", expected)

    def test_diff_excludes_commits_that_reached_the_base_after_the_merge_base(
        self,
    ) -> None:
        self.git("switch", "--quiet", "master")
        (self.repo / "master-only.txt").write_text("master only\n", encoding="utf-8")
        self.git("add", "master-only.txt")
        self.git("commit", "--quiet", "-m", "advance master")
        self.git("update-ref", "refs/remotes/origin/master", "HEAD")
        self.git("switch", "--quiet", "feature")
        expected = self.expected_diff()
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        diff = self.recorded_cwd_files()[DIFF_FILE_NAME]
        self.assertEqual(expected, diff)
        self.assertNotIn(b"master-only.txt", diff)

    def test_repository_diff_settings_do_not_change_the_diff_file(self) -> None:
        expected = self.expected_diff()
        self.git("config", "color.ui", "always")
        self.git("config", "diff.noprefix", "true")
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        self.assertEqual({DIFF_FILE_NAME: expected}, self.recorded_cwd_files())

    def test_prompt_names_the_diff_file_pr_base_commits_and_root(self) -> None:
        # base branch が master 以外でも、PR の baseRefName の remote-tracking ref を使う。
        base = "release/next"
        self.git(
            "update-ref", f"refs/remotes/origin/{base}", "refs/remotes/origin/master"
        )
        expected = self.expected_diff(f"refs/remotes/origin/{base}")
        result = self.run_wrapper(gh_stdout=self.pull_request_payload(baseRefName=base))
        self.assert_succeeded(result, "Status: pass")
        prompt = self.recorded_prompt()
        self.assertEqual({DIFF_FILE_NAME: expected}, self.recorded_cwd_files())
        for expected_text in (
            f"{self.recorded_cwd()}/{DIFF_FILE_NAME}",
            str(PR_NUMBER),
            base,
            self.merge_base(f"refs/remotes/origin/{base}"),
            self.git("rev-parse", "HEAD").strip(),
            os.path.realpath(self.repo),
        ):
            with self.subTest(expected=expected_text):
                self.assertIn(expected_text, prompt)

    def test_prompt_is_an_english_read_only_review_instruction(self) -> None:
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        prompt = self.recorded_prompt()
        self.assertNotRegex(prompt, JAPANESE_CHARACTER, "prompt は英語の固定文")
        for keyword in (
            "read-only",
            "shell",
            "absolute path",
            "correctness",
            "security",
            "japanese",
        ):
            with self.subTest(keyword=keyword):
                self.assertIn(keyword, prompt.lower())

    def test_prompt_keeps_enumerated_values_in_english(self) -> None:
        # 列挙値まで日本語に訳されると、runner が値を候補に無いものとして扱うため、
        # 日本語で書く項目を自由記述の項目に限る。
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        prompt = self.recorded_prompt()
        self.assertIn(
            "Write the values of Cause class, Violated invariant, Impact, and Fix"
            " direction in Japanese.",
            prompt,
        )
        self.assertIn(
            "For Status, Severity, Confidence, Verification, and Disposition, write"
            " exactly one of the English values listed, without translating it.",
            prompt,
        )
        self.assertNotIn("Write the field values in Japanese", prompt)

    def test_external_diff_is_never_run(self) -> None:
        # 空の差分の判定と差分のファイルの書き出しのどちらでも、利用者の external diff を
        # 起動しない。
        marker = self.base / "external-diff-ran"
        external = self.base / "external-diff"
        external.write_text(
            f"#!/bin/sh\nprintf 'ran\\n' >> '{marker}'\nexit 0\n", encoding="utf-8"
        )
        external.chmod(0o755)
        self.git("config", "diff.external", str(external))
        self.git("config", "diff.trustExitCode", "true")
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        self.assertFalse(marker.exists())

    def test_file_named_like_a_revision_does_not_make_the_diff_ambiguous(
        self,
    ) -> None:
        # revision と同じ名前のファイルがルートにあっても、git diff の引数が曖昧にならない。
        (self.repo / "HEAD").write_text("a file named HEAD\n", encoding="utf-8")
        self.git("add", "HEAD")
        self.git("commit", "--quiet", "-m", "add a file named HEAD")
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        self.assertIn(b"a file named HEAD", self.recorded_cwd_files()[DIFF_FILE_NAME])

    def test_prompt_spells_out_the_answer_format(self) -> None:
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        prompt = self.recorded_prompt()
        for line in ANSWER_FORMAT_LINES:
            with self.subTest(line=line):
                self.assertIn(line, prompt)

    def test_subdirectory_cwd_reviews_the_whole_repository(self) -> None:
        subdirectory = self.repo / "sub"
        expected = self.expected_diff()
        result = self.run_wrapper(cwd=subdirectory)
        self.assert_succeeded(result, "Status: pass")
        self.assertEqual({DIFF_FILE_NAME: expected}, self.recorded_cwd_files())
        prompt = self.recorded_prompt()
        self.assertIn(os.path.realpath(self.repo), prompt)
        self.assertNotIn(os.path.realpath(subdirectory), prompt)

    def test_gh_runs_in_the_wrapper_cwd_with_the_fixed_arguments(self) -> None:
        subdirectory = self.repo / "sub"
        result = self.run_wrapper(cwd=subdirectory)
        self.assert_succeeded(result, "Status: pass")
        self.assertEqual(
            ["pr", "view", "--json", PULL_REQUEST_FIELDS], self.recorded_gh_args()
        )
        self.assertEqual(os.path.realpath(subdirectory), self.recorded_gh_cwd())

    def test_temporary_directories_are_removed_after_success(self) -> None:
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        agy_cwd = Path(self.recorded_cwd())
        self.assertFalse(agy_cwd.exists(), f"{agy_cwd} が残っている")
        self.assert_wrapper_tmpdir_is_empty()


class WrapperModelEnvironmentTest(WrapperHarness):
    """ANTIGRAVITY_REVIEW_MODEL が非空で妥当なときだけ --model を渡す。"""

    def test_unset_model_passes_no_model_flag(self) -> None:
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        self.assertNotIn("--model", self.recorded_args())

    def test_empty_model_passes_no_model_flag(self) -> None:
        result = self.run_wrapper(extra_env={"ANTIGRAVITY_REVIEW_MODEL": ""})
        self.assert_succeeded(result, "Status: pass")
        self.assertNotIn("--model", self.recorded_args())

    def test_valid_model_is_passed_after_the_output_format(self) -> None:
        for model in ("gemini-3-pro", "Model_v1.5", "a"):
            with self.subTest(model=model):
                self.setUp()
                result = self.run_wrapper(extra_env={"ANTIGRAVITY_REVIEW_MODEL": model})
                self.assert_succeeded(result, "Status: pass")
                args = self.recorded_args()
                self.assertEqual(
                    ["--mode", "plan", "--output-format", "json", "--model", model],
                    args[:6],
                )
                self.assertEqual(1, args.count("--model"))
                self.assertEqual("-p", args[-2])

    def test_advisor_model_variable_is_not_read(self) -> None:
        for model in ("gemini-3-pro", "bad model"):
            with self.subTest(model=model):
                self.setUp()
                result = self.run_wrapper(
                    extra_env={"ANTIGRAVITY_ADVISOR_MODEL": model}
                )
                self.assert_succeeded(result, "Status: pass")
                self.assertNotIn("--model", self.recorded_args())

    def test_invalid_model_is_rejected_without_starting_agy(self) -> None:
        for model in ("gemini pro", "a/b", "x;y", "$(id)", "model\nnext", "モデル"):
            with self.subTest(model=model):
                self.setUp()
                result = self.run_wrapper(extra_env={"ANTIGRAVITY_REVIEW_MODEL": model})
                self.assert_failed(result, 2, agy_invoked=False, gh_invoked=False)
                self.assert_wrapper_tmpdir_is_empty()


class WrapperArgumentTest(WrapperHarness):
    """wrapper は引数を取らず、引数があれば exit 2 にする。"""

    def test_one_argument(self) -> None:
        result = self.run_wrapper([str(self.repo)])
        self.assert_failed(result, 2, agy_invoked=False, gh_invoked=False)

    def test_two_arguments(self) -> None:
        result = self.run_wrapper(["first", "second"])
        self.assert_failed(result, 2, agy_invoked=False, gh_invoked=False)


class WrapperRequiredCommandTest(WrapperHarness):
    """agy・jq・gh のどれかが PATH に無ければ exit 3 にし、どれが無いかを区別する。"""

    def test_missing_agy(self) -> None:
        result = self.run_wrapper(with_agy=False)
        self.assert_failed(result, 3, agy_invoked=False, gh_invoked=False)
        self.assertIn("agy", result.stderr)

    def test_missing_jq(self) -> None:
        result = self.run_wrapper(with_jq=False)
        self.assert_failed(result, 3, agy_invoked=False, gh_invoked=False)
        self.assertIn("jq", result.stderr)

    def test_missing_gh(self) -> None:
        result = self.run_wrapper(with_gh=False)
        self.assert_failed(result, 3, agy_invoked=False, gh_invoked=False)
        self.assertIn("gh", result.stderr)

    def test_each_missing_command_is_reported_differently(self) -> None:
        stderr_by_command = {}
        for command, options in (
            ("agy", {"with_agy": False}),
            ("jq", {"with_jq": False}),
            ("gh", {"with_gh": False}),
        ):
            result = self.run_wrapper(**options)
            self.assertEqual(3, result.returncode, result.stderr)
            stderr_by_command[command] = result.stderr
        self.assertEqual(3, len(set(stderr_by_command.values())), stderr_by_command)


class WrapperPullRequestResolutionTest(WrapperHarness):
    """review の範囲 (PR・base・merge-base) を決められなければ exit 7 にする。"""

    def test_cwd_outside_a_work_tree(self) -> None:
        result = self.run_wrapper(cwd=self.workdir)
        self.assert_failed(result, 7, agy_invoked=False, gh_invoked=False)
        self.assert_wrapper_tmpdir_is_empty()

    def test_detached_head(self) -> None:
        self.git("switch", "--quiet", "--detach")
        result = self.run_wrapper()
        self.assert_failed(result, 7, agy_invoked=False, gh_invoked=False)

    def test_gh_failure(self) -> None:
        result = self.run_wrapper(
            gh_stdout="",
            gh_exit=1,
            extra_env={"FAKE_GH_STDERR": "no pull requests found GH-DETAIL-7a2c"},
        )
        self.assert_failed(result, 7, agy_invoked=False, gh_invoked=True)
        self.assertNotIn("GH-DETAIL-7a2c", result.stderr, "gh の stderr を流さない")

    def test_pr_number_that_is_not_all_digits(self) -> None:
        cases: dict[str, object] = {
            "letters": "abc",
            "digits and letters": "12a",
            "empty": "",
            "null": None,
            "missing": MISSING,
            "negative": -1,
            "fraction": 1.5,
        }
        for label, number in cases.items():
            with self.subTest(case=label):
                self.setUp()
                result = self.run_wrapper(
                    gh_stdout=self.pull_request_payload(number=number)
                )
                self.assert_failed(result, 7, agy_invoked=False, gh_invoked=True)

    def test_base_name_starting_with_a_dash(self) -> None:
        # remote-tracking ref が存在しても、`-` で始まる base 名は受け付けない。
        self.git(
            "update-ref", "refs/remotes/origin/-master", "refs/remotes/origin/master"
        )
        result = self.run_wrapper(
            gh_stdout=self.pull_request_payload(baseRefName="-master")
        )
        self.assert_failed(result, 7, agy_invoked=False, gh_invoked=True)

    def test_base_name_that_violates_the_ref_name_rules(self) -> None:
        for base in ("", "bad..name", "has space", "tilde~1", "ends.lock"):
            with self.subTest(base=base):
                self.setUp()
                result = self.run_wrapper(
                    gh_stdout=self.pull_request_payload(baseRefName=base)
                )
                self.assert_failed(result, 7, agy_invoked=False, gh_invoked=True)

    def test_commit_names_that_are_not_40_lowercase_hex_digits(self) -> None:
        invalid_values: dict[str, object] = {
            "missing": MISSING,
            "null": None,
            "empty": "",
            "short": "0123abc",
            "not hex": "g" * 40,
            "64 digits": "0" * 64,
            "option": "--all",
        }
        for field in ("headRefOid", "baseRefOid"):
            for label in (*invalid_values, "uppercase"):
                with self.subTest(field=field, case=label):
                    # commit の名前は repo ごとに変わるため、値は setUp の後に決める。
                    self.setUp()
                    if label == "uppercase":
                        # 大文字にした正しい commit の名前。git は受け付けるが wrapper は拒否する。
                        value = str(self.pull_request_payload()[field]).upper()
                    else:
                        value = invalid_values[label]
                    result = self.run_wrapper(
                        gh_stdout=self.pull_request_payload(**{field: value})
                    )
                    self.assert_failed(result, 7, agy_invoked=False, gh_invoked=True)

    def test_local_head_that_differs_from_the_pr_head(self) -> None:
        for label in ("local head is ahead", "pr head is unknown locally"):
            with self.subTest(case=label):
                self.setUp()
                if label == "local head is ahead":
                    # ローカルに未 push の commit がある。
                    head = self.git("rev-parse", "HEAD~1").strip()
                else:
                    # remote の branch が先に進んでいる。
                    head = UNKNOWN_COMMIT
                result = self.run_wrapper(
                    gh_stdout=self.pull_request_payload(headRefOid=head)
                )
                self.assert_failed(result, 7, agy_invoked=False, gh_invoked=True)
                self.assert_wrapper_tmpdir_is_empty()

    def test_base_without_a_common_ancestor(self) -> None:
        empty_tree = self.git("hash-object", "-t", "tree", os.devnull).strip()
        orphan = self.git("commit-tree", empty_tree, "-m", "orphan").strip()
        self.git("update-ref", "refs/remotes/origin/orphan", orphan)
        result = self.run_wrapper(
            gh_stdout=self.pull_request_payload(baseRefName="orphan", baseRefOid=orphan)
        )
        self.assert_failed(result, 7, agy_invoked=False, gh_invoked=True)


class WrapperBaseFetchTest(WrapperHarness):
    """PR の base commit が origin/<base> に含まれないときだけ 1 度 fetch して判定し直す。

    origin は、テストの一時ディレクトリに作る local の bare repository である。
    """

    def setUp(self) -> None:
        super().setUp()
        self.git_log = self.base / "git-calls.log"

    def run_with_git_log(
        self, gh_stdout: dict | None = None
    ) -> subprocess.CompletedProcess[str]:
        return self.run_wrapper(
            gh_stdout=gh_stdout, extra_env={"FAKE_GIT_LOG": str(self.git_log)}
        )

    def test_base_commit_already_in_the_remote_tracking_ref_is_not_fetched(
        self,
    ) -> None:
        result = self.run_with_git_log()
        self.assert_succeeded(result, "Status: pass")
        self.assertEqual([], self.recorded_fetch_calls(self.git_log))

    def test_head_moved_during_the_fetch_stops_before_agy(self) -> None:
        # HEAD の照合の後 (fetch の間) に別の操作で HEAD が進むと、記録が review の範囲を
        # 表さないため、agy を起動せず exit 7 で終える。
        self.add_local_origin()
        self.git("update-ref", "-d", "refs/remotes/origin/master")
        result = self.run_wrapper(
            extra_env={"FAKE_GIT_TRIGGER_ARG": "fetch", "FAKE_GIT_COMMIT_AFTER": str(self.repo)}
        )
        self.assert_failed(result, 7, agy_invoked=False)
        self.assertIn("照合した後", result.stderr)

    def test_untracked_file_created_after_the_dirty_check_stops_before_agy(
        self,
    ) -> None:
        # dirty の検査の後 (空の差分の判定の間) に未追跡のファイルができると、実行前の記録で
        # 見つけて agy を起動せず exit 8 で終える。
        result = self.run_wrapper(
            extra_env={
                "FAKE_GIT_TRIGGER_ARG": "--quiet",
                "FAKE_GIT_CREATE_AFTER": str(self.repo / "late.txt"),
            }
        )
        self.assert_failed(result, 8, agy_invoked=False)
        self.assertIn("照合した後", result.stderr)

    def test_configured_refmap_does_not_update_other_refs(self) -> None:
        # origin の fetch の設定が base branch を別の ref にも対応づけていても、その ref を
        # 作らない。
        self.add_local_origin()
        self.git(
            "config",
            "--add",
            "remote.origin.fetch",
            "+refs/heads/master:refs/remotes/mirror/master",
        )
        self.git("update-ref", "-d", "refs/remotes/origin/master")
        self.git("update-ref", "-d", "refs/remotes/origin/HEAD")
        before = self.all_refs()
        result = self.run_with_git_log()
        self.assert_succeeded(result, "Status: pass")
        expected = dict(before)
        expected["refs/remotes/origin/master"] = self.base_commit
        self.assertEqual(expected, self.all_refs())

    def test_submodule_changes_are_not_hidden_by_the_diff_settings(self) -> None:
        # submodule の commit の更新だけの差分も、利用者の diff.ignoreSubmodules の設定に
        # よらず空の差分にせず、差分のファイルに含める。
        self.git(
            "update-index", "--add", "--cacheinfo", f"160000,{self.base_commit},vendored"
        )
        (self.repo / "vendored").mkdir()
        self.git("commit", "--quiet", "-m", "add a submodule pointer")
        self.git("config", "diff.ignoreSubmodules", "all")
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        self.assertIn(
            f"Subproject commit {self.base_commit}".encode(),
            self.recorded_cwd_files()[DIFF_FILE_NAME],
        )

    def test_stale_remote_tracking_ref_is_fetched_once(self) -> None:
        self.add_local_origin()
        self.git("switch", "--quiet", "master")
        (self.repo / "master-only.txt").write_text("master only\n", encoding="utf-8")
        self.git("add", "master-only.txt")
        self.git("commit", "--quiet", "-m", "advance master")
        advanced = self.git("rev-parse", "HEAD").strip()
        self.git("push", "--quiet", "origin", "master")
        # push で進んだ remote-tracking ref を、fetch する前の古い状態に戻す。
        self.git("update-ref", "refs/remotes/origin/master", self.base_commit)
        self.git("switch", "--quiet", "feature")
        expected = run_git_bytes(
            self.repo, self.home, "diff", *DIFF_OPTIONS, self.base_commit, "HEAD"
        )
        result = self.run_with_git_log(
            gh_stdout=self.pull_request_payload(baseRefOid=advanced)
        )
        self.assert_succeeded(result, "Status: pass")
        self.assertEqual(
            advanced, self.git("rev-parse", "refs/remotes/origin/master").strip()
        )
        fetch_calls = self.recorded_fetch_calls(self.git_log)
        self.assertEqual(1, len(fetch_calls), fetch_calls)
        self.assertIn(
            " origin +refs/heads/master:refs/remotes/origin/master",
            fetch_calls[0],
        )
        diff = self.recorded_cwd_files()[DIFF_FILE_NAME]
        self.assertEqual(expected, diff)
        self.assertNotIn(b"master-only.txt", diff)

    def test_missing_remote_tracking_ref_is_fetched(self) -> None:
        base = "release/next"
        self.add_local_origin()
        self.git("push", "--quiet", "origin", f"master:refs/heads/{base}")
        self.git("update-ref", "-d", f"refs/remotes/origin/{base}")
        result = self.run_with_git_log(
            gh_stdout=self.pull_request_payload(baseRefName=base)
        )
        self.assert_succeeded(result, "Status: pass")
        self.assertEqual(
            self.base_commit,
            self.git("rev-parse", f"refs/remotes/origin/{base}").strip(),
        )
        self.assertEqual(1, len(self.recorded_fetch_calls(self.git_log)))

    def test_fetch_runs_with_the_common_git_options(self) -> None:
        self.add_local_origin()
        self.git("update-ref", "-d", "refs/remotes/origin/master")
        result = self.run_with_git_log()
        self.assert_succeeded(result, "Status: pass")
        fetch_calls = self.recorded_fetch_calls(self.git_log)
        self.assertEqual(1, len(fetch_calls), fetch_calls)
        call = fetch_calls[0]
        self.assertTrue(call.startswith("optional_locks=0 "), call)
        for option in (
            " -c core.fsmonitor=false ",
            " -c core.splitIndex=false ",
            " -c core.hooksPath=/dev/null ",
            " -c fetch.writeCommitGraph=false ",
            " -c remote.origin.followRemoteHEAD=never ",
            " --no-tags ",
            " --refmap= ",
            " --no-write-fetch-head ",
            " --no-prune ",
            " --recurse-submodules=no ",
            " --no-auto-maintenance ",
        ):
            with self.subTest(option=option):
                self.assertIn(option, f"{call} ")

    def test_fetch_writes_only_the_remote_tracking_ref(self) -> None:
        # fetch の前後で ref の全体を比べ、変わるのが base の remote-tracking ref だけである
        # ことを確かめる。取得した履歴を指す tag を origin に置いても tag を作らず、
        # refs/remotes/origin/HEAD も FETCH_HEAD も作らない。
        self.add_local_origin()
        self.git("switch", "--quiet", "master")
        (self.repo / "master-only.txt").write_text("master only\n", encoding="utf-8")
        self.git("add", "master-only.txt")
        self.git("commit", "--quiet", "-m", "advance master")
        advanced = self.git("rev-parse", "HEAD").strip()
        self.git("tag", "fetched-tag", advanced)
        self.git("push", "--quiet", "origin", "master", "refs/tags/fetched-tag")
        self.git("tag", "-d", "fetched-tag")
        self.git("update-ref", "refs/remotes/origin/master", self.base_commit)
        self.git("update-ref", "-d", "refs/remotes/origin/HEAD")
        self.git("switch", "--quiet", "feature")
        git_dir = Path(self.git("rev-parse", "--absolute-git-dir").strip())
        (git_dir / "FETCH_HEAD").unlink(missing_ok=True)
        before = self.all_refs()
        result = self.run_with_git_log(
            gh_stdout=self.pull_request_payload(baseRefOid=advanced)
        )
        self.assert_succeeded(result, "Status: pass")
        expected = dict(before)
        expected["refs/remotes/origin/master"] = advanced
        self.assertEqual(expected, self.all_refs())
        self.assertFalse((git_dir / "FETCH_HEAD").exists())

    def all_refs(self) -> dict[str, str]:
        """repo の ref の全体 (symref を含む) を、名前から指す先への対応で返す。"""
        output = self.git(
            "for-each-ref", "--format=%(refname) %(symref) %(objectname)"
        )
        refs: dict[str, str] = {}
        for line in output.splitlines():
            name, symref, objectname = line.split(" ")
            refs[name] = symref or objectname
        return refs

    def test_base_commit_still_missing_after_the_fetch(self) -> None:
        self.add_local_origin()
        # ローカルにはあるが、origin の master からは到達できない commit。
        side = self.git(
            "commit-tree",
            f"{self.base_commit}^{{tree}}",
            "-p",
            self.base_commit,
            "-m",
            "side",
        ).strip()
        result = self.run_with_git_log(
            gh_stdout=self.pull_request_payload(baseRefOid=side)
        )
        self.assert_failed(result, 7, agy_invoked=False, gh_invoked=True)
        self.assertEqual(1, len(self.recorded_fetch_calls(self.git_log)))
        self.assert_wrapper_tmpdir_is_empty()

    def test_failed_fetch_is_enough_when_another_fetch_updated_the_ref(self) -> None:
        # origin が無いため fetch は失敗するが、その間に別の fetch が ref を更新している。
        self.git("update-ref", "-d", "refs/remotes/origin/master")
        git_log = self.base / "git-calls.log"
        result = self.run_wrapper(
            extra_env={
                "FAKE_GIT_LOG": str(git_log),
                "FAKE_GIT_TRIGGER_ARG": "fetch",
                "FAKE_GIT_UPDATE_REF_AFTER": (
                    f"refs/remotes/origin/master {self.base_commit}"
                ),
            }
        )
        self.assert_succeeded(result, "Status: pass")
        self.assertEqual(1, len(self.recorded_fetch_calls(git_log)))

    def test_fetch_failure(self) -> None:
        cases = {
            "no origin remote": {"with_origin": False, "base": "master"},
            "base branch missing on origin": {"with_origin": True, "base": "develop"},
        }
        for label, case in cases.items():
            with self.subTest(case=label):
                self.setUp()
                if case["with_origin"]:
                    self.add_local_origin()
                # どの repo にも無い base commit は、ローカルの ref に含まれず fetch を起こす。
                payload = self.pull_request_payload(
                    baseRefName=case["base"], baseRefOid=UNKNOWN_COMMIT
                )
                result = self.run_with_git_log(gh_stdout=payload)
                self.assert_failed(result, 7, agy_invoked=False, gh_invoked=True)
                self.assertEqual(1, len(self.recorded_fetch_calls(self.git_log)))
                for line in result.stderr.splitlines():
                    with self.subTest(line=line):
                        self.assertTrue(
                            line.startswith(f"{LOG_PREFIX} "),
                            "git fetch の出力をそのまま流さない",
                        )


class WrapperDirtyWorktreeTest(WrapperHarness):
    """未コミットの変更か未追跡のファイルがあれば、agy を起動せず exit 8 にする。"""

    def test_modified_tracked_file(self) -> None:
        (self.repo / "base.txt").write_text("uncommitted\n", encoding="utf-8")
        result = self.run_wrapper()
        self.assert_failed(result, 8, agy_invoked=False, gh_invoked=True)
        self.assert_wrapper_tmpdir_is_empty()

    def test_staged_change(self) -> None:
        (self.repo / "staged.txt").write_text("staged\n", encoding="utf-8")
        self.git("add", "staged.txt")
        result = self.run_wrapper()
        self.assert_failed(result, 8, agy_invoked=False, gh_invoked=True)

    def test_untracked_file(self) -> None:
        (self.repo / "untracked.txt").write_text("untracked\n", encoding="utf-8")
        result = self.run_wrapper()
        self.assert_failed(result, 8, agy_invoked=False, gh_invoked=True)
        self.assert_wrapper_tmpdir_is_empty()

    def test_untracked_file_when_status_hides_untracked_files(self) -> None:
        self.git("config", "status.showUntrackedFiles", "no")
        (self.repo / "untracked.txt").write_text("untracked\n", encoding="utf-8")
        result = self.run_wrapper()
        self.assert_failed(result, 8, agy_invoked=False, gh_invoked=True)


class WrapperEmptyDiffTest(WrapperHarness):
    """merge-base から HEAD までの差分が空なら、agy を起動せず exit 9 にする。"""

    def test_head_at_the_base(self) -> None:
        self.git("switch", "--quiet", "master")
        result = self.run_wrapper()
        self.assert_failed(result, 9, agy_invoked=False, gh_invoked=True)
        self.assert_wrapper_tmpdir_is_empty()

    def test_commits_whose_changes_cancel_out(self) -> None:
        self.git("revert", "--no-edit", "HEAD")
        result = self.run_wrapper()
        self.assert_failed(result, 9, agy_invoked=False, gh_invoked=True)


class WrapperAgyFailureTest(WrapperHarness):
    """working tree が変わっていなければ、agy の非 0 終了は stdout の内容に依らず exit 4。"""

    def test_agy_failure_wins_over_incomplete_response(self) -> None:
        result = self.run_wrapper(agy_stdout="not json", agy_exit=9)
        self.assert_failed(result, 4, agy_invoked=True)
        self.assert_wrapper_tmpdir_is_empty()

    def test_non_zero_agy_exit(self) -> None:
        for agy_exit in (1, 9, 124):
            with self.subTest(agy_exit=agy_exit):
                self.setUp()
                result = self.run_wrapper(
                    agy_stdout=success_payload("Status: pass"),
                    agy_exit=agy_exit,
                    extra_env={"FAKE_AGY_STDERR": "fake agy failure"},
                )
                self.assert_failed(result, 4, agy_invoked=True)
                self.assertIn(str(agy_exit), result.stderr)

    def test_agy_stderr_is_summarized_instead_of_streamed(self) -> None:
        result = self.run_wrapper(
            agy_exit=9,
            extra_env={
                "FAKE_AGY_STDERR": "first agy line\nsecond agy line\nthird agy line"
            },
        )
        self.assert_failed(result, 4, agy_invoked=True)
        self.assertNotIn("second agy line", result.stderr)
        self.assertNotIn("third agy line", result.stderr)


class WrapperIncompleteResponseTest(WrapperHarness):
    """agy の stdout が完全な成功応答でなければ exit 6 にする。"""

    def test_incomplete_responses(self) -> None:
        cases: dict[str, str | dict | list] = {
            "not json": "not json",
            "empty stdout": "",
            "status is not SUCCESS": success_payload("Status: pass", status="ERROR"),
            "status is missing": {"response": "Status: pass"},
            "denied actions": success_payload(
                "Status: pass",
                denied_actions=[{"action": "command", "display_name": "Bash"}],
            ),
            "soft-denied with empty response": success_payload(
                "",
                denied_actions=[{"action": "command", "display_name": "Bash"}],
            ),
            "empty response": success_payload(""),
            "missing response": {
                "conversation_id": "conversation-1",
                "status": "SUCCESS",
            },
            "null response": {**success_payload(""), "response": None},
            "two json values": json.dumps(success_payload("Status: pass"))
            + "\n"
            + json.dumps(success_payload("Status: pass")),
            "json array": [],
            "json string": '"SUCCESS"',
        }
        for label, agy_stdout in cases.items():
            with self.subTest(case=label):
                self.setUp()
                result = self.run_wrapper(agy_stdout=agy_stdout)
                self.assert_failed(result, 6, agy_invoked=True)
                self.assert_wrapper_tmpdir_is_empty()


class WrapperWorkspaceGuardTest(WrapperHarness):
    """agy の実行前後の変化を exit 5 として検知する。fetch が要らない場合、wrapper 自身は
    リポジトリを変えない。"""

    def test_created_untracked_file_is_workspace_modified(self) -> None:
        result = self.run_wrapper(
            extra_env={"FAKE_AGY_CREATE_FILE": str(self.repo / "created.txt")}
        )
        self.assert_failed(result, 5, agy_invoked=True)
        self.assert_wrapper_tmpdir_is_empty()

    def test_modified_tracked_file_is_workspace_modified(self) -> None:
        result = self.run_wrapper(
            extra_env={"FAKE_AGY_APPEND_FILE": str(self.repo / "base.txt")}
        )
        self.assert_failed(result, 5, agy_invoked=True)

    def test_new_commit_is_workspace_modified(self) -> None:
        result = self.run_wrapper(extra_env={"FAKE_AGY_COMMIT": "1"})
        self.assert_failed(result, 5, agy_invoked=True)

    def test_symbolic_ref_change_is_workspace_modified(self) -> None:
        self.git("branch", "other", "master")
        result = self.run_wrapper(
            extra_env={"FAKE_AGY_SYMBOLIC_REF": "refs/heads/other"}
        )
        self.assert_failed(result, 5, agy_invoked=True)

    def test_git_config_change_is_workspace_modified(self) -> None:
        result = self.run_wrapper(
            extra_env={
                "FAKE_AGY_CONFIG_KEY": "review.injected",
                "FAKE_AGY_CONFIG_VALUE": "1",
            }
        )
        self.assert_failed(result, 5, agy_invoked=True)

    def test_added_hook_is_workspace_modified(self) -> None:
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        result = self.run_wrapper(
            extra_env={"FAKE_AGY_CREATE_FILE": str(hooks / "pre-commit")}
        )
        self.assert_failed(result, 5, agy_invoked=True)

    def test_remote_tracking_ref_update_is_not_compared(self) -> None:
        result = self.run_wrapper(
            extra_env={"FAKE_AGY_ADD_REF": "refs/remotes/origin/master"}
        )
        self.assert_succeeded(result, "Status: pass")
        self.assertEqual(
            self.git("rev-parse", "HEAD"),
            self.git("rev-parse", "refs/remotes/origin/master"),
        )

    def test_workspace_change_wins_over_agy_failure(self) -> None:
        result = self.run_wrapper(
            agy_exit=9,
            extra_env={"FAKE_AGY_CREATE_FILE": str(self.repo / "created.txt")},
        )
        self.assert_failed(result, 5, agy_invoked=True)

    def test_workspace_change_wins_over_incomplete_response(self) -> None:
        result = self.run_wrapper(
            agy_stdout="not json",
            extra_env={"FAKE_AGY_CREATE_FILE": str(self.repo / "created.txt")},
        )
        self.assert_failed(result, 5, agy_invoked=True)

    def test_repository_objects_and_index_are_unchanged(self) -> None:
        before = directory_digest(self.repo / ".git")
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        after = directory_digest(self.repo / ".git")
        after.pop(PENDING_RECORD, None)
        after.pop(RESULT_FILE, None)
        self.assertEqual(before, after, "仮の記録と結果のほかは .git を変えない")
        self.assertEqual("", self.git("status", "--porcelain"))

    def test_every_git_call_disables_fsmonitor_hooks_and_optional_locks(self) -> None:
        git_log = self.base / "git-calls.log"
        result = self.run_wrapper(extra_env={"FAKE_GIT_LOG": str(git_log)})
        self.assert_succeeded(result, "Status: pass")
        calls = read_text(git_log).splitlines()
        self.assertTrue(calls, "wrapper の git の呼び出しが記録されていない")
        for call in calls:
            with self.subTest(call=call):
                self.assertTrue(call.startswith("optional_locks=0 "), call)
                self.assertIn(" -c core.fsmonitor=false ", f"{call} ")
                self.assertIn(" -c core.splitIndex=false ", f"{call} ")
                self.assertIn(" -c core.hooksPath=/dev/null ", f"{call} ")
        self.assertTrue(
            any(" check-ref-format " in f"{call} " for call in calls),
            "base 名の検査の check-ref-format も同じ形で実行する",
        )

    def test_existing_post_index_change_hook_is_not_run(self) -> None:
        # 一時的な index への書き込みでも、git は post-index-change の hook を起動する。
        marker = self.base / "hook-ran"
        hook = self.repo / ".git" / "hooks" / "post-index-change"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\n: > '{marker}'\n", encoding="utf-8")
        hook.chmod(0o755)
        result = self.run_wrapper()
        self.assert_succeeded(result, "Status: pass")
        self.assertFalse(marker.exists(), "wrapper の git の呼び出しが hook を実行した")


class WrapperReviewRecordTest(WrapperHarness):
    """review を終えたときだけ、git-dir 直下に仮の記録を書く。"""

    def setUp(self) -> None:
        super().setUp()
        self.pending = self.repo / ".git" / PENDING_RECORD
        self.final = self.repo / ".git" / FINAL_RECORD

    def write_stale_records(self) -> None:
        for path in (self.pending, self.final):
            path.write_text("pr=1\nhead=stale\n", encoding="utf-8")

    def assert_no_records(self) -> None:
        self.assertFalse(self.pending.exists(), "仮の記録が残っている")
        self.assertFalse(self.final.exists(), "古い記録が残っている")

    def test_success_writes_only_the_pending_record(self) -> None:
        self.write_stale_records()
        self.assert_succeeded(self.run_wrapper(), "Status: pass")
        self.assertFalse(self.final.exists(), "昇格は hook が行う")
        self.assertEqual(
            sorted([self.pending.name, RESULT_FILE]),
            sorted(path.name for path in (self.repo / ".git").glob(".claude-*")),
            "仮の記録と結果だけを残し、一時ファイルを残さない",
        )
        head = self.git("rev-parse", "HEAD").strip()
        self.assertEqual(f"pr={PR_NUMBER}\nhead={head}\n", read_text(self.pending))

    def test_linked_worktree_records_in_its_own_git_dir(self) -> None:
        worktree = self.base / "linked"
        self.git("switch", "--quiet", "master")
        self.git("worktree", "add", "--quiet", str(worktree), "feature")
        payload = self.pull_request_payload(
            headRefOid=self.git("rev-parse", "feature").strip()
        )
        result = self.run_wrapper(cwd=worktree, gh_stdout=payload)
        self.assert_succeeded(result, "Status: pass")
        self.assertFalse(self.pending.exists())
        self.assertTrue(
            (self.repo / ".git" / "worktrees" / "linked" / PENDING_RECORD).is_file()
        )

    def test_failed_review_leaves_no_record(self) -> None:
        self.write_stale_records()
        self.assert_failed(self.run_wrapper(agy_exit=3), 4, agy_invoked=True)
        self.assert_no_records()

    def test_incomplete_response_leaves_no_record(self) -> None:
        self.write_stale_records()
        result = self.run_wrapper(agy_stdout=success_payload(""))
        self.assert_failed(result, 6, agy_invoked=True)
        self.assert_no_records()

    def test_modified_workspace_leaves_no_record(self) -> None:
        self.write_stale_records()
        created = str(self.repo / "created.txt")
        result = self.run_wrapper(extra_env={"FAKE_AGY_CREATE_FILE": created})
        self.assert_failed(result, 5, agy_invoked=True)
        self.assert_no_records()

    def test_failure_before_agy_also_removes_stale_records(self) -> None:
        self.write_stale_records()
        self.assert_failed(self.run_wrapper(gh_exit=1), 7, agy_invoked=False)
        self.assert_no_records()

    def test_stale_record_that_cannot_be_removed_stops_before_agy(self) -> None:
        self.final.mkdir()
        self.assert_failed(self.run_wrapper(), 1, agy_invoked=False)


class WrapperResultFileTest(WrapperHarness):
    """終了コードと回答を git-dir 直下のファイルに残し、background に移されても読めるようにする。"""

    def setUp(self) -> None:
        super().setUp()
        self.result_file = self.repo / ".git" / RESULT_FILE

    def assert_failure_recorded(
        self, exit_code: int, result: subprocess.CompletedProcess[str]
    ) -> None:
        reason = result.stderr.split("] ", 1)[1]
        self.assertEqual(f"exit={exit_code}\n{reason}", read_text(self.result_file))

    def test_success_writes_the_exit_code_and_the_response(self) -> None:
        self.result_file.write_text("exit=4\n", encoding="utf-8")
        response = "Status: findings\n\n## Finding 1\n\n- Severity: P2"
        result = self.run_wrapper(agy_stdout=success_payload(response))
        self.assert_succeeded(result, response)
        self.assertEqual(f"exit=0\n{result.stdout}", read_text(self.result_file))

    def test_failure_writes_the_exit_code_and_the_reason(self) -> None:
        result = self.run_wrapper(agy_exit=3)
        self.assert_failed(result, 4, agy_invoked=True)
        self.assert_failure_recorded(4, result)

    def test_failure_before_agy_writes_the_exit_code(self) -> None:
        self.result_file.write_text("exit=0\nStatus: pass\n", encoding="utf-8")
        result = self.run_wrapper(gh_exit=1)
        self.assert_failed(result, 7, agy_invoked=False)
        self.assert_failure_recorded(7, result)

    def test_result_has_no_exit_code_while_agy_is_running(self) -> None:
        self.result_file.write_text("exit=0\nStatus: pass\n", encoding="utf-8")
        observed = self.base / "observed"
        result = self.run_wrapper(
            extra_env={
                "FAKE_AGY_OBSERVE": str(self.result_file),
                "FAKE_AGY_OBSERVED": str(observed),
            }
        )
        self.assert_succeeded(result, "Status: pass")
        self.assertRegex(read_text(observed), r"\Arunning=[0-9-]+\n\Z")

    def test_superseded_run_writes_neither_result_nor_record(self) -> None:
        for newer in ("running=other-run\n", "exit=0\nStatus: pass\n", ""):
            with self.subTest(newer=newer):
                (self.records / "invocations").unlink(missing_ok=True)
                result = self.run_wrapper(
                    extra_env={
                        "FAKE_AGY_REPLACE": str(self.result_file),
                        "FAKE_AGY_REPLACE_WITH": newer,
                    }
                )
                self.assert_failed(result, 1, agy_invoked=True)
                self.assertEqual(newer, read_text(self.result_file))
                self.assertFalse((self.repo / ".git" / PENDING_RECORD).exists())

    def test_termination_signal_writes_the_exit_code(self) -> None:
        result = self.run_wrapper(extra_env={"FAKE_AGY_TERMINATE_PARENT": "1"})
        self.assertEqual(143, result.returncode, result.stderr)
        self.assertEqual("exit=143\n", read_text(self.result_file))


class WrapperTextOnlyChangesTest(WrapperHarness):
    """文書だけの PR では agy を起動せず、記録も書かない。"""

    def setUp(self) -> None:
        super().setUp()
        self.git("switch", "--quiet", "-c", "docs", "master")
        (self.repo / "guide.md").write_text("guide\n", encoding="utf-8")
        self.git("add", "guide.md")
        self.git("commit", "--quiet", "-m", "docs")

    def assert_skipped(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(f"{SKIPPED_OUTPUT}\n", result.stdout)
        self.assertEqual("", result.stderr)
        self.assertEqual(0, self.agy_invocation_count(), "agy を起動しない")
        self.assertEqual(
            [RESULT_FILE],
            [path.name for path in (self.repo / ".git").glob(".claude-*")],
            "記録は書かず、結果だけを書く",
        )
        self.assertEqual(
            f"exit=0\n{SKIPPED_OUTPUT}\n",
            read_text(self.repo / ".git" / RESULT_FILE),
        )
        self.assert_wrapper_tmpdir_is_empty()

    def test_text_only_changes_are_skipped(self) -> None:
        self.assert_skipped(self.run_wrapper())

    def test_skip_uses_the_common_git_options(self) -> None:
        git_log = self.base / "git-calls.log"
        self.assert_skipped(self.run_wrapper(extra_env={"FAKE_GIT_LOG": str(git_log)}))
        for call in self.recorded_git_calls(git_log):
            with self.subTest(call=call):
                self.assertTrue(call.startswith("optional_locks=0 "), call)
                self.assertIn(" -c core.fsmonitor=false ", f"{call} ")
                self.assertIn(" -c core.hooksPath=/dev/null ", f"{call} ")

    def test_code_since_the_base_commit_is_reviewed_with_a_diverged_ref(self) -> None:
        # remote-tracking ref が PR のコードの commit を含んでいて、ref からの差分は文書だけ。
        (self.repo / "base.txt").write_text("changed\n", encoding="utf-8")
        self.git("add", "base.txt")
        self.git("commit", "--quiet", "-m", "code")
        self.git("update-ref", "refs/remotes/origin/master", "HEAD")
        (self.repo / "guide.md").write_text("guide 2\n", encoding="utf-8")
        self.git("add", "guide.md")
        self.git("commit", "--quiet", "-m", "docs 2")
        self.assert_succeeded(self.run_wrapper(), "Status: pass")
        self.assertEqual(
            {DIFF_FILE_NAME: self.expected_diff(self.base_commit)},
            self.recorded_cwd_files(),
            "agy に渡す差分は、PR の base commit からのコードの変更を含む",
        )
        self.assertIn(b"base.txt", self.recorded_cwd_files()[DIFF_FILE_NAME])

    def test_code_beside_documents_is_reviewed(self) -> None:
        (self.repo / "base.txt").write_text("changed\n", encoding="utf-8")
        self.git("add", "base.txt")
        self.git("commit", "--quiet", "-m", "code")
        self.assert_succeeded(self.run_wrapper(), "Status: pass")


class PluginMetadataContractTest(unittest.TestCase):
    """plugin.json・marketplace.json・2 つの README の version と記載が一致する。"""

    def test_plugin_manifest(self) -> None:
        manifest = load_json(PLUGIN_JSON)
        self.assertEqual(PLUGIN_NAME, manifest["name"])
        self.assertEqual(EXPECTED_VERSION, manifest["version"])
        self.assertEqual(EXPECTED_DESCRIPTION, manifest["description"])
        self.assertEqual(load_json(ADVISOR_PLUGIN_JSON)["author"], manifest["author"])

    def test_marketplace_entry(self) -> None:
        plugins = load_json(MARKETPLACE_JSON)["plugins"]
        names = [entry["name"] for entry in plugins]
        self.assertIn(PLUGIN_NAME, names)
        entry = plugins[names.index(PLUGIN_NAME)]
        self.assertEqual(f"./plugins/{PLUGIN_NAME}", entry["source"])
        self.assertEqual(EXPECTED_VERSION, entry["version"])
        self.assertEqual(EXPECTED_DESCRIPTION, entry["description"])
        self.assertEqual(EXPECTED_KEYWORDS, entry["keywords"])
        self.assertEqual(
            names.index(PRECEDING_MARKETPLACE_PLUGIN) + 1, names.index(PLUGIN_NAME)
        )

    def test_repository_readme_lists_the_plugin(self) -> None:
        readme = read_text(REPO_README)
        self.assertIn(
            f"| [{PLUGIN_NAME}](#{PLUGIN_NAME}) | {EXPECTED_VERSION} |", readme
        )
        self.assertIn(f"## {PLUGIN_NAME}", readme.splitlines())

    def test_plugin_readme_version_heading(self) -> None:
        lines = read_text(PLUGIN_README).splitlines()
        self.assertEqual(f"# {PLUGIN_NAME}", lines[0])
        self.assertIn("## バージョン", lines)
        following = [
            line.strip()
            for line in lines[lines.index("## バージョン") + 1 :]
            if line.strip()
        ]
        self.assertTrue(following)
        self.assertEqual(f"v{EXPECTED_VERSION}", following[0])

    def test_plugin_has_no_skills_or_commands(self) -> None:
        self.assertFalse((PLUGIN_DIR / "skills").exists(), "skill は持たない")
        self.assertFalse((PLUGIN_DIR / "commands").exists())

    def test_plugin_documents_have_no_issue_or_pr_references(self) -> None:
        for path in sorted(PLUGIN_DIR.rglob("*")):
            if not path.is_file():
                continue
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                self.assertIsNone(ISSUE_OR_PR_REFERENCE.search(read_text(path)))


class ReviewerAgentContractTest(unittest.TestCase):
    """runner agent の frontmatter・手順・Status の決め方・report の形式。"""

    def setUp(self) -> None:
        self.text = read_text(REVIEWER_AGENT)
        self.fields = frontmatter_fields(self.text)
        self.body = body_after_frontmatter(self.text)

    def test_frontmatter(self) -> None:
        self.assertEqual("antigravity-reviewer", self.fields.get("name"))
        self.assertEqual("Bash, Read", self.fields.get("tools"))
        self.assertEqual("sonnet", self.fields.get("model"))
        description = self.fields.get("description", "")
        for literal in (
            f'subagent_type="{REVIEWER_SUBAGENT_TYPE}"',
            'model="sonnet"',
            "read-only",
            "ファイルを書かず",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, description)

    def test_color_differs_from_every_other_agent(self) -> None:
        color = self.fields.get("color", "")
        self.assertTrue(color, "color を指定する")
        other_colors = {
            frontmatter_fields(read_text(path)).get("color")
            for path in sorted(PLUGINS_DIR.glob("*/agents/*.md"))
            if path != REVIEWER_AGENT
        }
        self.assertNotIn(color, other_colors)

    def test_launch_specification(self) -> None:
        self.assertRegex(
            self.body,
            rf'subagent_type: "{re.escape(REVIEWER_SUBAGENT_TYPE)}".{{0,60}}'
            r'model: "sonnet"',
        )
        self.assertIn(LAUNCH_PROMPT, self.body)

    def test_procedure(self) -> None:
        for literal in (
            WRAPPER_LAUNCH_COMMAND,
            "1800000",
            "run_in_background",
            FALLBACK_LOOKUP_COMMAND,
            'bash "<段 1 の出力から選んだ絶対 path>"',
            "数値として比べ",
            "SubagentHandback",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.body)

    def test_output_saved_to_a_file_is_read_in_full(self) -> None:
        # Bash tool は大きな出力をファイルに退避し、プレビューだけを返すことがある。
        for literal in (
            "退避したファイルを Read tool で全文読み",
            "行番号と、その後の区切りのタブを除いた本文",
            "全文を読めない場合",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.body)

    def test_background_move_is_collected_from_the_result_file(self) -> None:
        for literal in (
            "background へ移した",
            WAIT_COMMAND,
            "170000",
            "14 回",
            "`exit=<終了コード>`",
            "待っている間は report を返さず、turn を終えない",
            "wrapper を起動し直さない",
            "agy がまだ実行中の可能性",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.body)
        self.assertNotIn("結果を回収せず", self.body)

    def test_wait_command_reports_whether_the_result_exists(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            run_git(directory, directory, "init", "--quiet")
            result_file = directory / ".git" / RESULT_FILE
            result_file.write_text("running=1-2-3\n", encoding="utf-8")
            command = WAIT_COMMAND.replace("150", "1").replace(
                "sleep 5", "sleep 1"
            )
            for expected in ("running", "finished"):
                with self.subTest(expected=expected):
                    completed = subprocess.run(
                        [str(BASH), "-c", command],
                        cwd=directory,
                        stdout=subprocess.PIPE,
                        encoding="utf-8",
                        check=True,
                        timeout=30,
                    )
                    self.assertEqual(expected, completed.stdout.strip())
                result_file.write_text("exit=0\n", encoding="utf-8")

    def test_status_derivation(self) -> None:
        for literal in (
            "^Status: (pass|findings)$",
            "ちょうど 1 つ",
            "## Finding",
            "Failure class: incomplete-response",
            # 但し書きの付いた pass を pass にしない。
            "全体が `Status: pass` の 1 行だけの場合は",
            "`Status: pass` の前後に他の文がある場合",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.body)

    def test_report_format(self) -> None:
        for literal in (
            "# Antigravity Review",
            "Status: pass\nFindings: 0",
            "Status: findings",
            *REPORT_FINDING_LINES,
            "Status: execution-failed",
            "Exit status: <数値 or unknown>",
            "Failure class: " + " | ".join(FAILURE_CLASSES),
            "Recovery direction: <概念的な次の一手>",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.body)

    def test_skipped_report(self) -> None:
        for literal in (
            f"`{SKIPPED_OUTPUT}` の 1 行だけ",
            "# Antigravity Review\n\nStatus: skipped\nReason: text-only changes",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.body)

    def test_finding_normalization(self) -> None:
        for literal in (
            "`AGY`",
            "`Severity: P1`・`Source severity: P0`",
            "`Source severity: unknown`・`Severity: P1`",
            "`must-fix-before-merge`",
            "`unknown`",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.body)

    def test_exit_code_to_failure_class_table(self) -> None:
        for exit_code, failure_class in FAILURE_CLASS_BY_EXIT.items():
            if exit_code == 1:
                continue
            with self.subTest(exit_code=exit_code):
                self.assertRegex(
                    self.body,
                    rf"(?m)^\|\s*{exit_code}\s*\|\s*{re.escape(failure_class)}\s*\|",
                )
        self.assertRegex(self.body, r"(?m)^\|\s*上記以外の非 0\s*\|\s*other\s*\|")
        self.assertIn(EXIT_PRECEDENCE, self.body)

    def test_body_avoids_the_gate_match_strings(self) -> None:
        for literal in GATE_MATCH_STRINGS:
            with self.subTest(literal=literal):
                self.assertNotIn(literal, self.text)


class WrapperScriptStaticTest(unittest.TestCase):
    """wrapper の名前・実行ビット・構文と、冒頭のコメントに書く契約。"""

    def setUp(self) -> None:
        self.text = read_text(WRAPPER)
        self.header = "\n".join(
            line for line in self.text.splitlines() if line.startswith("#")
        )

    def test_wrapper_is_executable(self) -> None:
        self.assertTrue(WRAPPER.is_file())
        self.assertTrue(os.access(WRAPPER, os.X_OK), f"{WRAPPER} に実行ビットが無い")

    def test_wrapper_name_and_text_avoid_the_gate_match_strings(self) -> None:
        for literal in GATE_MATCH_STRINGS:
            with self.subTest(literal=literal):
                self.assertNotIn(literal, WRAPPER_NAME)
                self.assertNotIn(literal, WRAPPER_LAUNCH_COMMAND)
                self.assertNotIn(literal, self.text)

    def test_bash_syntax(self) -> None:
        result = subprocess.run(
            [BASH, "-n", str(WRAPPER)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)

    def test_header_documents_the_contract(self) -> None:
        for literal in (
            "ANTIGRAVITY_REVIEW_MODEL",
            "^[A-Za-z0-9._-]+$",
            "LC_ALL=C",
            "TMPDIR",
            "/tmp",
            AGY_CWD_PREFIX,
            STATE_DIRECTORY_PREFIX,
            DIFF_FILE_NAME,
            "git symbolic-ref --short -q HEAD",
            f"gh pr view --json {PULL_REQUEST_FIELDS}",
            "git check-ref-format --branch",
            "git rev-parse --verify HEAD",
            "git merge-base --is-ancestor <baseRefOid> refs/remotes/origin/<baseRefName>",
            "git -c fetch.writeCommitGraph=false -c remote.origin.followRemoteHEAD=never fetch",
            "--no-tags --refmap= --no-write-fetch-head --no-prune --recurse-submodules=no",
            "--no-auto-maintenance origin +refs/heads/<baseRefName>:refs/remotes/origin/<baseRefName>",
            "git status --porcelain --untracked-files=all",
            "refs/remotes/origin/<baseRefName>",
            "git rev-parse --verify -q",
            "git status --porcelain",
            "git merge-base <head> <baseRefOid>",
            "git diff --quiet --no-ext-diff --no-textconv --ignore-submodules=none <merge-base> <head> --",
            "diff " + " ".join(DIFF_OPTIONS) + " <merge-base> <head> --",
            "--mode plan --output-format json",
            "--print-timeout 25m -p <prompt>",
            SETTINGS_TEMPLATE,
            "git status --porcelain=v1 -z --untracked-files=all",
            "GIT_INDEX_FILE",
            "GIT_OBJECT_DIRECTORY",
            "info/alternates",
            "GIT_OPTIONAL_LOCKS=0",
            "-c core.fsmonitor=false",
            "-c core.hooksPath=/dev/null",
            LOG_PREFIX,
            PENDING_RECORD,
            RESULT_FILE,
            "exit=<終了コード>",
            "running=<実行の識別子>",
            SKIPPED_OUTPUT,
            "stdout",
            "stderr",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.header)

    def test_header_spells_out_the_answer_format(self) -> None:
        for line in ANSWER_FORMAT_LINES:
            with self.subTest(line=line):
                self.assertIn(line, self.header)

    def test_header_exit_code_table(self) -> None:
        for exit_code, failure_class in FAILURE_CLASS_BY_EXIT.items():
            with self.subTest(exit_code=exit_code):
                self.assertRegex(
                    self.header,
                    rf"(?m)^#\s*\|\s*{exit_code}\s*\|\s*{re.escape(failure_class)}\s*\|",
                )
        self.assertIn(EXIT_PRECEDENCE, self.header)

    def test_wrapper_has_no_wording_from_other_plugins(self) -> None:
        lowered = self.text.lower().replace(FAILURE_CLASS_CONTAINING_A_WORD, "")
        for word in WORDS_ABSENT_FROM_WRAPPER:
            with self.subTest(word=word):
                self.assertNotIn(word, lowered)


if __name__ == "__main__":
    unittest.main()
