"""agent-discipline: 全モデル共通の規律配送 (常時適用ルール 3 part) の契約テスト。

agent-discipline はメインセッションのモデルを判定せず、全モデルへ同じ規律を配送する。

- ファイル構成 (``FileLayoutTest`` / ``HooksJsonTest`` / ``RemovedNameReferenceTest``):
  常時適用ルールは always-{1,2,3}.md の 1 版である。モデル別の版・
  自己ゲート前置き・モデル判定スクリプト・サブエージェントの Fable 実行経路の判定スクリプトは
  存在せず、hooks.json は ``PostModelSwitch`` を登録しない。``UserPromptSubmit`` は ``USER_PROMPT_SUBMIT_COMMANDS`` の順に command hook を
  実行する。hooks.json の ``description`` は現行のファイル名だけを書き、モデル判定の仕組みに
  言及しない。リポジトリのファイル (git の追跡対象と、.gitignore に該当しない未追跡ファイル。
  本ファイルを除く) に、存在しないファイルの名前 (``REMOVED_NAME_FRAGMENTS``) への参照が無く、
  agent-discipline のファイルには ``PostModelSwitch`` への参照も無い。
- inject-always.sh (``InjectAlwaysTest``、SessionStart): stdin の ``.model`` と
  ``transcript_path`` を読まず、出力はモデルに依らず同一である。state file
  (``model-<sid>``) と pending マーカー (``pending-model-<sid>``) を作成も削除もしない。
  session_id が非空なら UserPromptSubmit 側の配送済みマーカー (``delivered-rules-2-<sid>`` /
  ``delivered-rules-3-<sid>``) を削除する。
  additionalContext は ``SELF_HEAL`` + 空行 + delivery-note.md + 改行 + ``(参照パス) <prompts
  dir>`` + 空行 + always-1.md である (prompt ファイルは先頭の保守者向け HTML コメントを除いた
  本文。以下同じ)。jq 不在・hook_event_name が空・always-1.md が読めない (空を含む) 場合は
  出力なしで exit 0 になる。
- inject-rules-part.sh <N> (``InjectRulesPartTest``、UserPromptSubmit): N が 2 / 3 のとき
  だけ動く。マーカー ``delivered-rules-<N>-<sid>`` が無ければ always-<N>.md の本文を配送して
  マーカーを書き、マーカーがあれば出力しない。state file / pending マーカーは出力に
  影響しない。入力が不正・always-<N>.md が読めない場合は出力もマーカーも無い。
- 2 スクリプトの出力 JSON は ``{"hookSpecificOutput": {"hookEventName": <入力の
  hook_event_name>, "additionalContext": ...}}`` だけを持つ。
- プロンプト本文 (``PromptBodyContractTest``): 配送するプロンプトは ``sonnet`` / ``haiku`` を
  含まない。always-<N>.md の見出し・always-3.md が思考量を文章で指示しないこと (思考を
  増やす語 ``ALWAYS_THINKING_FORBIDDEN`` と、思考量に言及する文 ``ALWAYS_THINKING_SENTENCE``
  を持たない)・rule ID 集合を固定する。
- lint (``LintContractTest``): lint-prompt-sync.sh が現行ファイルを対象にする。
  lint-payload-size.sh の CASE_TABLE は state / pending を用意するケースと存在しない
  スクリプトのケースを持たず、配送スクリプトごとに初回配送とマーカー存在時の無出力を
  実測する。CI workflow の paths が
  現行ファイルを 1 回ずつ持つ。lint-prompt-sync.sh の実行結果は
  tests/test_agent_discipline_step0_guard.py が検査する。
- version (``VersionConsistencyTest``): plugin.json / marketplace.json / リポジトリ直下
  README の plugin 一覧 / plugin README の ``## バージョン`` 節が ``PLUGIN_VERSION`` で一致する。

hook を実行するテストは tempfile で作った一時ディレクトリを ``TMPDIR`` / ``HOME`` /
``XDG_CACHE_HOME`` / ``XDG_STATE_HOME`` として env で渡し、親プロセスの env を継承しない。
実環境の ``${XDG_STATE_HOME:-$HOME/.local/state}/agent-discipline`` には触れない。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "plugins" / "agent-discipline"
PROMPTS_DIR = PLUGIN_DIR / "hooks" / "prompts"
SCRIPTS_DIR = PLUGIN_DIR / "hooks" / "scripts"
HOOKS_JSON = PLUGIN_DIR / "hooks" / "hooks.json"
LINT_PROMPT_SYNC_SH = PLUGIN_DIR / "scripts" / "lint-prompt-sync.sh"
LINT_PAYLOAD_SIZE_SH = PLUGIN_DIR / "scripts" / "lint-payload-size.sh"
WORKFLOW_YML = ROOT / ".github" / "workflows" / "agent-discipline-prompt-lint.yml"
PLUGIN_JSON = PLUGIN_DIR / ".claude-plugin" / "plugin.json"
MARKETPLACE_JSON = ROOT / ".claude-plugin" / "marketplace.json"
REPO_README = ROOT / "README.md"
PLUGIN_README = PLUGIN_DIR / "README.md"

PLUGIN_NAME = "agent-discipline"
PLUGIN_VERSION = "7.1.0"

INJECT_ALWAYS = "inject-always.sh"
INJECT_RULES_PART = "inject-rules-part.sh"

# 配送するプロンプトファイル。
ALWAYS_PARTS = ("always-1.md", "always-2.md", "always-3.md")
PRESENT_PROMPTS = (
    *ALWAYS_PARTS,
    "subagent-rules.md",
    "delivery-note.md",
    "auto-mode.md",
    "uncommitted-check.md",
)
PRESENT_SCRIPTS = (
    "check-uncommitted-on-session-start.sh",
    INJECT_ALWAYS,
    "inject-auto.sh",
    INJECT_RULES_PART,
    "inject-subagent-rules.sh",
    "inject-temporary.sh",
    "lib/permission-mode.sh",
)

# 存在してはならないファイル (モデル別の版・自己ゲート前置き・モデル判定スクリプト・
# サブエージェントの Fable 実行経路の判定スクリプト)。
ABSENT_PROMPTS = (
    "always-sonnet-1.md",
    "always-sonnet-2.md",
    "always-sonnet-3.md",
    "discipline-opus.md",
    "discipline-sonnet.md",
    "discipline-preamble-self-gate.md",
    "preamble-self-gate.md",
    "part-self-gate.md",
)
ABSENT_SCRIPTS = (
    "resolve-model-on-prompt.sh",
    "update-model-on-switch.sh",
    "block-fable-subagent.sh",
)

# リポジトリ内のどのファイルも参照してはならない名前 (部分文字列で照合する)。
REMOVED_NAME_FRAGMENTS = (
    "always-sonnet-",
    "discipline-sonnet",
    "discipline-opus",
    "discipline-preamble-self-gate",
    "preamble-self-gate",
    "part-self-gate",
    "resolve-model-on-prompt",
    "update-model-on-switch",
)

# agent-discipline だけが参照してはならない名前。event 自体は Claude Code に存在し、他の plugin は
# 使ってよい。
AGENT_DISCIPLINE_REMOVED_NAME_FRAGMENTS = ("PostModelSwitch",)

PLUGIN_ROOT_PLACEHOLDER = "${CLAUDE_PLUGIN_ROOT}"


def script_command(basename: str) -> str:
    return f"{PLUGIN_ROOT_PLACEHOLDER}/hooks/scripts/{basename}"


# UserPromptSubmit の command hook (command, args) の実行順。
USER_PROMPT_SUBMIT_COMMANDS = (
    (script_command("inject-temporary.sh"), []),
    (script_command(INJECT_RULES_PART), ["2"]),
    (script_command(INJECT_RULES_PART), ["3"]),
    (script_command("inject-auto.sh"), []),
    (script_command("check-uncommitted-on-session-start.sh"), []),
)

# hooks.json の description が名指しする現行のファイル名と、書いてはならない語。
DESCRIPTION_REQUIRED_NAMES = ALWAYS_PARTS
DESCRIPTION_FORBIDDEN_PHRASES = (
    "判定不能",
    "one-shot 補正",
    "(Opus 系)",
    "それ以外のモデル",
    "session model state",
)

# inject-always.sh が additionalContext の先頭に置く自己修復指示。
SELF_HEAL = (
    "(自己修復) このメッセージが persisted-output として退避されている場合は、"
    "スタブに記載されたパスの退避ファイルを Read で全文読了してから作業を開始すること。"
)
PATH_LINE_PREFIX = "(参照パス) "

STATE_DIR_PARTS = ("agent-discipline", "state")
SESSION_ID = "unified-discipline-session"

OPUS_MODEL = "claude-opus-5-5"
SONNET_MODEL = "claude-sonnet-5-5"
FABLE_MODEL = "claude-fable-5-1"

# stdin の .model の値の組 (UNSET は .model キー自体を書かない)。
UNSET = object()
STDIN_MODEL_VARIANTS = (
    ("opus", OPUS_MODEL),
    ("sonnet", SONNET_MODEL),
    ("fable", FABLE_MODEL),
    ("empty", ""),
    ("absent", UNSET),
)

# state file / pending マーカーの組 (出力に影響しないことを検査する)。
STATE_VARIANTS = (
    ("state-opus", OPUS_MODEL, False),
    ("state-sonnet", SONNET_MODEL, False),
    ("state-fable", FABLE_MODEL, False),
    ("pending", None, True),
    ("pending-with-state-opus", OPUS_MODEL, True),
)

# 配送プロンプトに含めない語 (大文字小文字を無視して照合する)。
MODEL_NAMES_ABSENT_FROM_PROMPTS = ("sonnet", "haiku")
PROMPTS_WITHOUT_MODEL_NAMES = (
    *ALWAYS_PARTS,
    "subagent-rules.md",
    "delivery-note.md",
    "auto-mode.md",
)

ALWAYS_THINKING_SENTENCE = "本文書の規律は、単純な作業での思考量を増やす理由にはならない。"
ALWAYS_THINKING_FORBIDDEN = "考え抜く"

RULE_ID_PATTERN = re.compile(r"<!--\s*rule:([a-zA-Z0-9_-]+)\s*-->")

# CI workflow の paths に 1 回ずつ置く現行ファイル。
WORKFLOW_REQUIRED_PATHS = tuple(
    f"plugins/agent-discipline/hooks/prompts/{name}" for name in ALWAYS_PARTS
)

# jq 不在を再現する PATH に置く外部コマンド (jq 以外)。
NON_JQ_COMMANDS = (
    "cat",
    "dirname",
    "tr",
    "rm",
    "mkdir",
    "mv",
    "wc",
    "head",
    "tail",
    "grep",
    "sed",
    "printf",
    "ls",
)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


LEADING_COMMENT_PATTERN = re.compile(r"<!--.*?-->", re.DOTALL)
LEADING_BLANK_LINES_PATTERN = re.compile(r"\A(?:[ \t]*\n)+")
LEADING_RULE_MARKER_PATTERN = re.compile(r"<!--\s*(?:subagent-)?rule:[A-Za-z0-9_-]+\s*-->")


def body_without_leading_comment(text: str) -> str:
    """prompt ファイルの内容から、hook が配送する本文を求める。

    ファイルが ``<!--`` で始まり ``-->`` で閉じる場合は、その先頭コメント (保守者向けメモ) と
    直後に続く空行を除く。先頭がコメントでない・閉じていない場合は内容をそのまま使う。hook は
    ``$(...)`` で読むため末尾の改行を落とす。先頭のコメントが rule マーカーの場合は除かない。
    """
    match = LEADING_COMMENT_PATTERN.match(text)
    if match is None or LEADING_RULE_MARKER_PATTERN.fullmatch(match.group(0)):
        return text.rstrip("\n")
    rest = LEADING_BLANK_LINES_PATTERN.sub("", text[match.end() :], count=1)
    return rest.rstrip("\n")


def read_prompt(name: str) -> str:
    """prompt ファイルを hook が配送する形 (先頭コメントを除いた本文) で読む。"""
    return body_without_leading_comment(read(PROMPTS_DIR / name))


def delivered_part(part: str) -> str:
    """inject-rules-part.sh <part> が配送する本文 (part 3 は claim 用のスクリプトのパスを埋め込む)。"""
    body = read_prompt(f"always-{part}.md")
    if part != "3":
        return body
    script = PROMPTS_DIR.parent.parent / "skills" / "issue-start" / "scripts" / "claim-issue.sh"
    return body.replace("{{CLAIM_ISSUE_SCRIPT_PATH}}", str(script))


def rule_ids(text: str) -> list[str]:
    return RULE_ID_PATTERN.findall(text)


def detect_utf8_locale() -> str | None:
    """`locale -a` から UTF-8 系 locale を 1 つ選ぶ (見つからなければ None)。

    inject-always.sh は locale に従う bash の ``${#変数}`` で文字数を数えるため、UTF-8 locale でないと日本語を
    バイト数で数えて 8K ガードが働く。組み立て順を検査するテストだけがこの値を使う。
    """
    try:
        result = subprocess.run(
            ["locale", "-a"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    candidates = []
    for name in (line.strip() for line in result.stdout.splitlines()):
        normalized = name.lower().replace("-", "")
        if "utf8" not in normalized:
            continue
        if normalized.startswith("c."):
            candidates.append((0, name))
        elif normalized.startswith("en_us."):
            candidates.append((1, name))
        else:
            candidates.append((2, name))
    return min(candidates)[1] if candidates else None


UTF8_LOCALE = detect_utf8_locale()


def isolated_env(temp: Path, *, locale: str | None = None) -> dict[str, str]:
    """親プロセスの env を継承せず、PATH と隔離ディレクトリだけを渡す env を作る。"""
    home = temp / "home"
    tmpdir = temp / "tmp"
    cache_home = temp / "cache"
    state_home = temp / "state"
    for directory in (home, tmpdir, cache_home, state_home):
        directory.mkdir(exist_ok=True)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "TMPDIR": str(tmpdir),
        "XDG_CACHE_HOME": str(cache_home),
        "XDG_STATE_HOME": str(state_home),
    }
    if locale is not None:
        env["LC_ALL"] = locale
        env["LANG"] = locale
    return env


def path_without_jq(temp: Path) -> str:
    """jq 以外の外部コマンドだけを symlink したディレクトリを PATH として返す。"""
    shims = temp / "no-jq-bin"
    shims.mkdir(exist_ok=True)
    for name in NON_JQ_COMMANDS:
        found = shutil.which(name)
        if found is not None and not (shims / name).exists():
            (shims / name).symlink_to(found)
    return str(shims)


def state_dir_of(env: dict[str, str]) -> Path:
    return Path(env["XDG_STATE_HOME"]).joinpath(*STATE_DIR_PARTS)


def prepare_state(
    env: dict[str, str],
    *,
    model: str | None = None,
    pending: bool = False,
    files: dict[str, str] | None = None,
) -> Path:
    """隔離した TMPDIR 配下に state file / pending マーカー / 任意のマーカーを置く。"""
    state_dir = state_dir_of(env)
    state_dir.mkdir(parents=True, exist_ok=True)
    if model is not None:
        (state_dir / f"model-{SESSION_ID}").write_text(model, encoding="utf-8")
    if pending:
        (state_dir / f"pending-model-{SESSION_ID}").write_text("", encoding="utf-8")
    for name, content in (files or {}).items():
        (state_dir / name).write_text(content, encoding="utf-8")
    return state_dir


def snapshot(directory: Path) -> dict[str, str]:
    """ディレクトリ直下のファイル名と内容の対応 (ディレクトリが無ければ空)。"""
    if not directory.is_dir():
        return {}
    return {
        entry.name: entry.read_text(encoding="utf-8")
        for entry in sorted(directory.iterdir())
        if entry.is_file()
    }


def copy_plugin(temp: Path) -> Path:
    """plugin の hooks/ を一時ディレクトリへ複製し、複製した plugin root を返す。"""
    plugin_root = temp / "plugin" / PLUGIN_NAME
    shutil.copytree(PLUGIN_DIR / "hooks", plugin_root / "hooks")
    return plugin_root


def run_hook(
    script: Path, env: dict[str, str], stdin: str, *args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/bash", str(script), *args],
        cwd=ROOT,
        env=env,
        input=stdin,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=10,
        check=False,
    )


def payload(event: str, session_id: str = SESSION_ID, **extra: object) -> str:
    body: dict[str, object] = {"hook_event_name": event, "session_id": session_id}
    body.update(extra)
    return json.dumps(body, ensure_ascii=False)


class HookTestCase(unittest.TestCase):
    """hook の実行結果を読むための共通 assertion。"""

    def context_of(self, result: subprocess.CompletedProcess[str], event: str) -> str:
        """出力 JSON の形を検査し、additionalContext を返す。"""
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(result.stdout.strip(), f"出力が無い (stderr: {result.stderr})")
        output = json.loads(result.stdout)
        self.assertEqual({"hookSpecificOutput"}, set(output))
        hook_output = output["hookSpecificOutput"]
        self.assertEqual({"hookEventName", "additionalContext"}, set(hook_output))
        self.assertEqual(event, hook_output["hookEventName"])
        self.assertIsInstance(hook_output["additionalContext"], str)
        return hook_output["additionalContext"]

    def assert_silent(self, result: subprocess.CompletedProcess[str], label: str) -> None:
        self.assertEqual(0, result.returncode, f"{label}: {result.stderr}")
        self.assertEqual("", result.stdout, f"{label}: 出力がある")


class FileLayoutTest(unittest.TestCase):
    """配送するプロンプトとスクリプトの構成。"""

    def test_current_prompts_exist(self) -> None:
        for name in PRESENT_PROMPTS:
            with self.subTest(prompt=name):
                self.assertTrue((PROMPTS_DIR / name).is_file(), name)

    def test_removed_prompts_do_not_exist(self) -> None:
        for name in ABSENT_PROMPTS:
            with self.subTest(prompt=name):
                self.assertFalse((PROMPTS_DIR / name).exists(), name)

    def test_current_scripts_exist(self) -> None:
        for name in PRESENT_SCRIPTS:
            with self.subTest(script=name):
                self.assertTrue((SCRIPTS_DIR / name).is_file(), name)

    def test_removed_scripts_do_not_exist(self) -> None:
        for name in ABSENT_SCRIPTS:
            with self.subTest(script=name):
                self.assertFalse((SCRIPTS_DIR / name).exists(), name)


class HooksJsonTest(unittest.TestCase):
    """hooks.json の event 登録と description。"""

    def setUp(self) -> None:
        self.manifest = json.loads(read(HOOKS_JSON))

    def test_post_model_switch_is_not_registered(self) -> None:
        self.assertNotIn("PostModelSwitch", self.manifest["hooks"])

    def test_user_prompt_submit_runs_the_commands_in_order(self) -> None:
        actual = [
            (hook.get("command"), hook.get("args"))
            for group in self.manifest["hooks"]["UserPromptSubmit"]
            for hook in group["hooks"]
        ]
        self.assertEqual(list(USER_PROMPT_SUBMIT_COMMANDS), actual)

    def test_description_names_the_current_files(self) -> None:
        description = self.manifest["description"]
        missing = [name for name in DESCRIPTION_REQUIRED_NAMES if name not in description]
        self.assertEqual([], missing, f"description に無いファイル名: {missing}")

    def test_description_does_not_describe_model_resolution(self) -> None:
        description = self.manifest["description"]
        present = [
            phrase
            for phrase in (
                *DESCRIPTION_FORBIDDEN_PHRASES,
                *REMOVED_NAME_FRAGMENTS,
                *AGENT_DISCIPLINE_REMOVED_NAME_FRAGMENTS,
            )
            if phrase in description
        ]
        self.assertEqual([], present, f"description に残る語: {present}")


class RemovedNameReferenceTest(unittest.TestCase):
    """リポジトリのファイルに、存在しないファイルの名前への参照が無い。agent-discipline の
    ファイルには、撤去した hook event の名前への参照も無い。

    本ファイルは存在しないことの期待値としてそれらの名前を持つため走査から除く。
    """

    def test_repository_has_no_reference_to_removed_names(self) -> None:
        listed = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            stdout=subprocess.PIPE,
            check=True,
        ).stdout.decode("utf-8").split("\0")
        this_file = Path(__file__).resolve()
        offenders = []
        for relative in sorted(set(filter(None, listed))):
            path = ROOT / relative
            if path.resolve() == this_file or path.is_symlink() or not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            fragments = REMOVED_NAME_FRAGMENTS
            if relative.startswith("plugins/agent-discipline/"):
                fragments += AGENT_DISCIPLINE_REMOVED_NAME_FRAGMENTS
            for fragment in fragments:
                if fragment in text:
                    offenders.append(f"{relative}: {fragment}")
        self.assertEqual([], offenders, "\n".join(offenders))


@unittest.skipUnless(shutil.which("jq"), "hook integration requires jq")
class InjectAlwaysTest(HookTestCase):
    """inject-always.sh (SessionStart) はモデル判定をせず part 1/3 を配送する。"""

    SCRIPT = SCRIPTS_DIR / INJECT_ALWAYS

    def run_always(
        self,
        stdin: str,
        *,
        model: str | None = None,
        pending: bool = False,
        files: dict[str, str] | None = None,
        locale: str | None = UTF8_LOCALE,
        script: Path | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
        """hook を 1 回実行し、(結果, 実行後の state dir の内容) を返す。"""
        with tempfile.TemporaryDirectory() as temporary:
            env = isolated_env(Path(temporary), locale=locale)
            if model is not None or pending or files:
                prepare_state(env, model=model, pending=pending, files=files)
            result = run_hook(script or self.SCRIPT, env, stdin)
            return result, snapshot(state_dir_of(env))

    def session_start(self, **extra: object) -> str:
        return payload("SessionStart", **extra)

    def baseline_context(self) -> str:
        result, _ = self.run_always(self.session_start())
        context = self.context_of(result, "SessionStart")
        self.assertIn(read_prompt("always-1.md"), context)
        return context

    def test_output_does_not_depend_on_stdin_model(self) -> None:
        baseline = self.baseline_context()
        for label, model in STDIN_MODEL_VARIANTS:
            with self.subTest(model=label):
                extra = {} if model is UNSET else {"model": model}
                result, _ = self.run_always(self.session_start(**extra))
                self.assertEqual(baseline, self.context_of(result, "SessionStart"))

    def test_output_does_not_depend_on_transcript(self) -> None:
        """transcript_path を読まない (最後の assistant 行のモデルに依らない)。"""
        baseline = self.baseline_context()
        with tempfile.TemporaryDirectory() as temporary:
            transcript = Path(temporary) / "transcript.jsonl"
            lines = [
                {"type": "user", "message": {"content": "hello"}},
                {"type": "assistant", "isSidechain": False, "message": {"model": SONNET_MODEL}},
            ]
            transcript.write_text(
                "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8"
            )
            result, _ = self.run_always(self.session_start(transcript_path=str(transcript)))
        self.assertEqual(baseline, self.context_of(result, "SessionStart"))

    def test_output_does_not_depend_on_state_or_pending_files(self) -> None:
        baseline = self.baseline_context()
        for label, model, pending in STATE_VARIANTS:
            with self.subTest(state=label):
                result, _ = self.run_always(self.session_start(), model=model, pending=pending)
                self.assertEqual(baseline, self.context_of(result, "SessionStart"))

    def test_state_and_pending_files_are_not_created(self) -> None:
        for label, model in STDIN_MODEL_VARIANTS:
            with self.subTest(model=label):
                extra = {} if model is UNSET else {"model": model}
                result, state = self.run_always(self.session_start(**extra))
                self.context_of(result, "SessionStart")
                self.assertNotIn(f"model-{SESSION_ID}", state)
                self.assertNotIn(f"pending-model-{SESSION_ID}", state)

    def test_existing_state_and_pending_files_are_left_untouched(self) -> None:
        result, state = self.run_always(
            self.session_start(model=OPUS_MODEL), model=SONNET_MODEL, pending=True
        )
        self.context_of(result, "SessionStart")
        self.assertEqual(SONNET_MODEL, state.get(f"model-{SESSION_ID}"))
        self.assertEqual("", state.get(f"pending-model-{SESSION_ID}"))

    def test_delivered_markers_are_removed(self) -> None:
        markers = {
            f"delivered-rules-2-{SESSION_ID}": "",
            f"delivered-rules-3-{SESSION_ID}": "",
        }
        result, state = self.run_always(self.session_start(), files=markers)
        self.context_of(result, "SessionStart")
        self.assertEqual([], sorted(set(markers) & set(state)))

    def test_empty_session_id_still_delivers_part_one(self) -> None:
        baseline = self.baseline_context()
        result, _ = self.run_always(payload("SessionStart", session_id=""))
        self.assertEqual(baseline, self.context_of(result, "SessionStart"))

    @unittest.skipIf(UTF8_LOCALE is None, "UTF-8 locale が無いと 8K ガードが働くため組み立てを比較できない")
    def test_additional_context_is_self_heal_note_path_and_part_one(self) -> None:
        expected = (
            f"{SELF_HEAL}\n\n{read_prompt('delivery-note.md')}\n"
            f"{PATH_LINE_PREFIX}{PROMPTS_DIR}\n\n{read_prompt('always-1.md')}"
        )
        result, _ = self.run_always(self.session_start(model=OPUS_MODEL))
        self.assertEqual(expected, self.context_of(result, "SessionStart"))

    def test_hook_event_name_is_echoed(self) -> None:
        result, _ = self.run_always(payload("UserPromptSubmit"))
        self.context_of(result, "UserPromptSubmit")

    def test_fail_open_without_output(self) -> None:
        with self.subTest(case="jq 不在"):
            with tempfile.TemporaryDirectory() as temporary:
                env = isolated_env(Path(temporary))
                env["PATH"] = path_without_jq(Path(temporary))
                result = run_hook(self.SCRIPT, env, self.session_start())
            self.assert_silent(result, "jq 不在")
        with self.subTest(case="hook_event_name が空"):
            result, _ = self.run_always(payload(""))
            self.assert_silent(result, "hook_event_name が空")
        for label, prepare in (
            ("always-1.md が空", lambda path: path.write_text("", encoding="utf-8")),
            ("always-1.md が無い", lambda path: path.unlink()),
        ):
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory() as temporary:
                    plugin_root = copy_plugin(Path(temporary))
                    prepare(plugin_root / "hooks" / "prompts" / "always-1.md")
                    result, _ = self.run_always(
                        self.session_start(),
                        script=plugin_root / "hooks" / "scripts" / INJECT_ALWAYS,
                    )
                self.assert_silent(result, label)


@unittest.skipUnless(shutil.which("jq"), "hook integration requires jq")
class InjectRulesPartTest(HookTestCase):
    """inject-rules-part.sh <N> (UserPromptSubmit) は always-<N>.md を at-most-once で配送する。"""

    SCRIPT = SCRIPTS_DIR / INJECT_RULES_PART
    PARTS = ("2", "3")

    def run_part(
        self,
        stdin: str,
        *args: str,
        model: str | None = None,
        pending: bool = False,
        files: dict[str, str] | None = None,
        without_jq: bool = False,
        script: Path | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
        with tempfile.TemporaryDirectory() as temporary:
            env = isolated_env(Path(temporary))
            if without_jq:
                env["PATH"] = path_without_jq(Path(temporary))
            if model is not None or pending or files:
                prepare_state(env, model=model, pending=pending, files=files)
            result = run_hook(script or self.SCRIPT, env, stdin, *args)
            return result, snapshot(state_dir_of(env))

    @staticmethod
    def marker(part: str) -> str:
        return f"delivered-rules-{part}-{SESSION_ID}"

    def test_first_delivery_is_the_part_body_and_writes_the_marker(self) -> None:
        for part in self.PARTS:
            with self.subTest(part=part):
                result, state = self.run_part(payload("UserPromptSubmit"), part)
                context = self.context_of(result, "UserPromptSubmit")
                self.assertEqual(delivered_part(part), context)
                self.assertEqual([self.marker(part)], sorted(state))

    def test_output_does_not_depend_on_state_or_pending_files(self) -> None:
        for part in self.PARTS:
            expected = delivered_part(part)
            for label, model, pending in STATE_VARIANTS:
                with self.subTest(part=part, state=label):
                    result, state = self.run_part(
                        payload("UserPromptSubmit"), part, model=model, pending=pending
                    )
                    self.assertEqual(expected, self.context_of(result, "UserPromptSubmit"))
                    self.assertIn(self.marker(part), state)

    def test_existing_marker_suppresses_output(self) -> None:
        for part in self.PARTS:
            with self.subTest(part=part):
                result, _ = self.run_part(
                    payload("UserPromptSubmit"), part, files={self.marker(part): ""}
                )
                self.assert_silent(result, f"part {part}")

    def test_invalid_part_argument_produces_no_output(self) -> None:
        for label, args in (
            ("欠落", ()),
            ("1", ("1",)),
            ("4", ("4",)),
            ("空", ("",)),
            ("非数値", ("two",)),
        ):
            with self.subTest(argument=label):
                result, state = self.run_part(payload("UserPromptSubmit"), *args)
                self.assert_silent(result, label)
                self.assertEqual({}, state)

    def test_invalid_input_produces_no_output_and_no_marker(self) -> None:
        cases = (
            ("jq 不在", payload("UserPromptSubmit"), True),
            ("不正 JSON", '{"hook_event_name": "UserPromptSubmit",', False),
            ("hook_event_name が空", payload(""), False),
            ("session_id が空", payload("UserPromptSubmit", session_id=""), False),
        )
        for part in self.PARTS:
            for label, stdin, without_jq in cases:
                with self.subTest(part=part, case=label):
                    result, state = self.run_part(stdin, part, without_jq=without_jq)
                    self.assert_silent(result, label)
                    self.assertEqual({}, state)

    def test_unreadable_part_produces_no_output_and_no_marker(self) -> None:
        for part in self.PARTS:
            for label, prepare in (
                ("空", lambda path: path.write_text("", encoding="utf-8")),
                ("無い", lambda path: path.unlink()),
            ):
                with self.subTest(part=part, case=label):
                    with tempfile.TemporaryDirectory() as temporary:
                        plugin_root = copy_plugin(Path(temporary))
                        prepare(plugin_root / "hooks" / "prompts" / f"always-{part}.md")
                        result, state = self.run_part(
                            payload("UserPromptSubmit"),
                            part,
                            script=plugin_root / "hooks" / "scripts" / INJECT_RULES_PART,
                        )
                    self.assert_silent(result, label)
                    self.assertNotIn(self.marker(part), state)


class PromptBodyContractTest(unittest.TestCase):
    """配送するプロンプト本文の契約。"""

    def test_prompts_do_not_name_sonnet_or_haiku(self) -> None:
        present = [
            f"{name}: {word}"
            for name in PROMPTS_WITHOUT_MODEL_NAMES
            for word in MODEL_NAMES_ABSENT_FROM_PROMPTS
            if word in read(PROMPTS_DIR / name).lower()
        ]
        self.assertEqual([], present)

    def test_always_part_headings(self) -> None:
        for index, name in enumerate(ALWAYS_PARTS, start=1):
            with self.subTest(prompt=name):
                self.assertIn(
                    f"# agent-discipline: 常時適用ルール — part {index}/3",
                    read(PROMPTS_DIR / name).splitlines(),
                )

    def test_always_part_three_does_not_direct_thinking_amount(self) -> None:
        """always-3.md は思考量を文章で指示しない (思考量は effort で制御する)。

        行の折り返しで分断された出現も検出するため、空白を除去して照合する。
        """
        text = "".join(read(PROMPTS_DIR / "always-3.md").split())
        self.assertNotIn(ALWAYS_THINKING_FORBIDDEN, text)
        self.assertNotIn("".join(ALWAYS_THINKING_SENTENCE.split()), text)

    def test_always_rule_id_union_matches_the_lint_expectation(self) -> None:
        match = re.search(
            r'^EXPECTED_ALWAYS_RULE_IDS="([^"]*)"', read(LINT_PROMPT_SYNC_SH), re.MULTILINE
        )
        self.assertIsNotNone(match, "lint-prompt-sync.sh に EXPECTED_ALWAYS_RULE_IDS が無い")
        assert match is not None
        expected = sorted(match.group(1).split())
        actual = sorted(
            rule_id for name in ALWAYS_PARTS for rule_id in rule_ids(read(PROMPTS_DIR / name))
        )
        self.assertEqual(expected, actual)


class LintContractTest(unittest.TestCase):
    """lint スクリプトと CI workflow の対象。"""

    def test_lint_prompt_sync_targets_the_current_files(self) -> None:
        text = read(LINT_PROMPT_SYNC_SH)
        missing = [path for path in WORKFLOW_REQUIRED_PATHS if path not in text]
        self.assertEqual([], missing)

    def case_table(self) -> list[list[str]]:
        """lint-payload-size.sh の CASE_TABLE を行ごとの列 (id|script|arg|setup|expect|input) で返す。"""
        text = read(LINT_PAYLOAD_SIZE_SH)
        start = text.index("CASE_TABLE=$(cat <<EOF")
        end = text.index("\nEOF\n", start)
        return [
            line.split("|", 5)
            for line in text[start:end].splitlines()[1:]
            if line.strip()
        ]

    def test_payload_size_cases_do_not_set_up_model_state(self) -> None:
        offenders = [
            row[0]
            for row in self.case_table()
            for token in row[3].split()
            if token.startswith("state=") or token == "pending"
        ]
        self.assertEqual([], offenders)

    def test_payload_size_cases_measure_first_and_repeated_delivery(self) -> None:
        rows = self.case_table()
        for script, arg in (
            (INJECT_RULES_PART, "2"),
            (INJECT_RULES_PART, "3"),
        ):
            with self.subTest(script=script, arg=arg):
                targets = [row for row in rows if row[1] == script and row[2] == arg]
                self.assertTrue(
                    any(row[3] == "-" and row[4] == "output" for row in targets),
                    f"{script} {arg}: 初回配送のケースが無い",
                )
                self.assertTrue(
                    any(row[3] != "-" and row[4] == "none" for row in targets),
                    f"{script} {arg}: マーカー存在時の無出力のケースが無い",
                )
        for script in (
            INJECT_ALWAYS,
            "inject-temporary.sh",
            "inject-auto.sh",
            "inject-subagent-rules.sh",
        ):
            with self.subTest(script=script):
                self.assertTrue(any(row[1] == script for row in rows), script)

    def test_workflow_paths_list_the_current_files_once_per_trigger(self) -> None:
        text = read(WORKFLOW_YML)
        pull_request_start = text.index("\n  pull_request:")
        push_start = text.index("\n  push:")
        permissions_start = text.index("\npermissions:")
        blocks = {
            "pull_request": text[pull_request_start:push_start],
            "push": text[push_start:permissions_start],
        }
        for trigger, block in blocks.items():
            for path in WORKFLOW_REQUIRED_PATHS:
                with self.subTest(trigger=trigger, path=path):
                    self.assertEqual(1, block.count(f'"{path}"'))


class VersionConsistencyTest(unittest.TestCase):
    """version が 4 箇所で ``PLUGIN_VERSION`` に一致する。"""

    def test_plugin_json(self) -> None:
        manifest = json.loads(read(PLUGIN_JSON))
        self.assertEqual(PLUGIN_NAME, manifest["name"])
        self.assertEqual(PLUGIN_VERSION, manifest["version"])

    def test_marketplace_entry(self) -> None:
        entries = [
            entry
            for entry in json.loads(read(MARKETPLACE_JSON))["plugins"]
            if entry["name"] == PLUGIN_NAME
        ]
        self.assertEqual(1, len(entries))
        self.assertEqual(PLUGIN_VERSION, entries[0]["version"])

    def test_repository_readme_table(self) -> None:
        self.assertIn(f"[{PLUGIN_NAME}](#{PLUGIN_NAME}) | {PLUGIN_VERSION} |", read(REPO_README))

    def test_plugin_readme_version_section(self) -> None:
        lines = read(PLUGIN_README).splitlines()
        self.assertIn("## バージョン", lines)
        following = [
            line.strip() for line in lines[lines.index("## バージョン") + 1 :] if line.strip()
        ]
        self.assertTrue(following, "## バージョン の後に本文が無い")
        self.assertEqual(f"v{PLUGIN_VERSION}", following[0])


if __name__ == "__main__":
    unittest.main()
