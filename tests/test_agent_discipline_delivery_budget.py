"""agent-discipline の hook が生成する additionalContext (配送) の予算と内容を検証する。

対象の配送経路は 4 つある: SessionStart (inject-always.sh の part 1 配送)、
UserPromptSubmit (inject-rules-part.sh の part 2/3 配送)、SubagentStart
(inject-subagent-rules.sh の配送)。各 hook を隔離した TMPDIR で実際に実行し、
次を検証する:

1. 4 経路すべての additionalContext が UTF-16 code unit で 8,000 以下
   (inject-always.sh の `-gt 8000` 縮退条件と整合する境界) に収まること。判定は
   単一の共有述語 within_size_budget を使い、4 経路すべてこの検査を無条件に実行する
2. 段階的縮退ガードを持つ part 1 配送では、配送メモ (delivery-note.md) 本文が
   payload に残存すること。inject-always.sh が明示的に許可する第一段縮退
   ((参照パス) 行のみを落とす) は許容しつつ、配送メモ本文の残存は無条件必須とする
   (「縮退後の payload がたまたま収まっただけ」の本文喪失・第二段以降の縮退を
   green にしない)
3. subagent 配送の additionalContext が、subagent-rules.md の配送本文 (先頭の
   ヘッダコメントを除いた本文) の全体を含むこと
4. UTF-8 以外の単一バイト locale (C / POSIX) で文字数をバイト数で数える場合、
   always-1.md の配送本文を固定の合成本文に置き換えた plugin の複製に対する part 1
   配送で二段縮退 ((参照パス) 行の除去 → 配送メモ全体の除去) が発動し、自己修復指示と
   ルール本文 (合成本文) だけが配送されること。
   locale を参照しない ``wc`` を PATH の先頭に置いた場合も同じ結果になること
5. run_hook の locale 既定値が、import 時に検出した UTF-8 locale へ関数定義時に
   束縛されていること。検出結果のグローバル (UTF8_LOCALE) を None に書き換えても、
   part 1 配送の出力が変わらず、予算・配送メモ本文の検査が実行されること
6. 予算の境界: ちょうど 8,000 units は受理し、8,001 units は拒否すること
   (実ファイルに依存しない synthetic な文字列で within_size_budget を検査する)
7. 配送メモ本文の残存の判定 (pre_degradation_missing_elements): (参照パス) 行の
   欠落は許容し、配送メモ本文の欠落と、期待する配送メモ本文が空の場合は fail に
   すること (synthetic な文字列で検査する)
"""

from __future__ import annotations

import functools
import inspect
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PROMPTS = REPO_ROOT / "plugins" / "agent-discipline" / "hooks" / "prompts"
SCRIPTS = REPO_ROOT / "plugins" / "agent-discipline" / "hooks" / "scripts"

SUBAGENT_MD = PROMPTS / "subagent-rules.md"
DELIVERY_NOTE_MD = PROMPTS / "delivery-note.md"

INJECT_ALWAYS_SH = SCRIPTS / "inject-always.sh"
INJECT_RULES_PART_SH = SCRIPTS / "inject-rules-part.sh"
INJECT_SUBAGENT_RULES_SH = SCRIPTS / "inject-subagent-rules.sh"

# inject-always.sh の段階的縮退 (8K 超過時) が最初に落とす要素の接頭辞。
# inject-always.sh はこの行のみを落とす第一段縮退を明示的に許可しているため、
# この行の欠落単独は fail 条件にしない (pre_degradation_missing_elements 参照)。
# 深い checkout パス等で正当に発動しうる縮退を誤検知しないための境界。
PATH_LINE_PREFIX = "(参照パス) "

SIZE_BUDGET_UNITS = 8000

# ルール本文の構造マーカー (`<!-- rule:` / `<!-- subagent-rule:`) の行頭一致。
# leading_html_comment が、ファイル冒頭のコメントを記述的なヘッダとして受理する
# かどうかの判定に使う (冒頭がこのマーカーそのものならヘッダとみなさない)。
STRUCTURAL_MARKER_PATTERN = re.compile(r"(?m)^<!-- (?:rule|subagent-rule):")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def utf16_length(text: str) -> int:
    """UTF-16 code unit 数を返す (配送予算の計測単位)。"""
    return len(text.encode("utf-16-le")) // 2


def within_size_budget(length: int) -> bool:
    """UTF-16 code unit 数が配送予算 (8,000 以下) に収まるかを判定する。

    判定は inject-always.sh の `-gt 8000` 縮退条件 (ちょうど 8,000 units は
    縮退させず受理する) と整合させる。配送経路検査 (SizeBudgetTests) とちょうど
    8,000 の境界 guard (BudgetBoundaryTests) の両方がこの共有述語を呼ぶ
    (ローカルに比較式を再実装しない)。
    """
    return length <= SIZE_BUDGET_UNITS


def leading_html_comment(text: str) -> str | None:
    """ファイル冒頭の HTML コメントブロック (`<!--` 〜 `-->`) を返す。無ければ None。

    冒頭コメントが構造マーカー (`<!-- rule:` / `<!-- subagent-rule:` 形式)
    そのものである場合は、記述的なヘッダではなくルール本文の構造マーカーと
    みなし、ヘッダとしては受理しない (None を返す)。delivery_note_payload_text
    が、delivery-note.md からヘッダを除いた配送メモ本文を求めるのに使う。
    """
    match = re.match(r"\A<!--.*?-->", text, re.DOTALL)
    if match is None:
        return None
    comment = match.group(0)
    if STRUCTURAL_MARKER_PATTERN.match(comment):
        return None
    return comment


def _utf8_locale_priority(name: str) -> int | None:
    """name が UTF-8 系 locale 名なら優先順 (0 が最優先) を、そうでなければ
    None を返す。大文字小文字・ハイフン有無の表記ゆらぎを無視して "utf8" を
    含むかどうかで判定する。優先順は C.UTF-8 系 (0) → en_US.UTF-8 系 (1) →
    その他の UTF-8 系 (2) の順。
    """
    normalized = name.lower().replace("-", "")
    if "utf8" not in normalized:
        return None
    if normalized.startswith("c."):
        return 0
    if normalized.startswith("en_us."):
        return 1
    return 2


def detect_utf8_locale() -> str | None:
    """`locale -a` の出力から利用可能な UTF-8 系 locale を優先順
    (C.UTF-8 系 → en_US.UTF-8 系 → その他の UTF-8 系、_utf8_locale_priority
    参照) で 1 つ選んで返す。無ければ None を返す。

    戻り値は run_hook が hook subprocess の env (LC_ALL/LANG) に渡す
    best-effort な補助にのみ使う。この関数が None を返しても、あるいは
    subprocess 呼び出し自体が失敗しても、いずれの検査の実行可否・合否判定
    にも影響しない (検査は常に無条件で実行する)。
    """
    try:
        result = subprocess.run(
            ["locale", "-a"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    available = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    candidates = [
        (priority, name)
        for name in available
        for priority in (_utf8_locale_priority(name),)
        if priority is not None
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


# `locale -a` はモジュール読み込み時に 1 回だけ実行する (hook 起動のたびに
# 実行するとオーバーヘッドが積み重なるため)。この値は run_hook が subprocess
# env を設定する best-effort な補助にのみ使い、どの検査も gate しない。
UTF8_LOCALE = detect_utf8_locale()

# import 時点の probe 結果の不変 snapshot。run_hook の locale 既定値が定義時
# 束縛であることの契約検査 (RunnerLocaleDefaultBindingTests) の期待値にのみ
# 使う。UTF8_LOCALE と異なり、テストからの一時的な書き換え対象にしない。
UTF8_LOCALE_AT_IMPORT = UTF8_LOCALE


def detect_non_utf8_locale() -> str | None:
    """`locale -a` の出力から制御用の単一バイト locale を優先順 (C → POSIX)
    で 1 つ選んで返す。確認できなければ None を返す。

    locale fallback 経路の実走検証 (LocaleFallbackDeliveryTests) が、テスト
    プロセスの ambient (os.environ) の LC_ALL/LANG へ一時設定する制御用
    locale の選定にのみ使う。
    契約: 候補は C と POSIX のみに限定する。任意の「非 UTF-8 系」まで許容
    すると、マルチバイト非 UTF-8 locale (EUC-JP 等) が選ばれた場合に
    hook の文字数の計上 (bash の ``${#変数}``) がバイト基準になる保証が無く、縮退発動の前提が崩れて
    製品欠陥なしの red を作るため。C / POSIX は文字 = 1 バイトが保証される。
    `locale -a` の実行失敗・タイムアウト・非ゼロ終了・候補ゼロはすべて
    None を返し、呼び出し側が理由付きの明示 skip に変換する (silent green に
    しない)。ホスト locale の環境生成による代替は行わない (検証はホストに
    実在する locale のみで行う)。
    """
    try:
        result = subprocess.run(
            ["locale", "-a"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    available = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if "C" in available:
        return "C"
    if "POSIX" in available:
        return "POSIX"
    return None


def run_hook(
    script: Path,
    payload: dict[str, str],
    tmp_dir: str,
    args: list[str] | None = None,
    locale: str | None = UTF8_LOCALE,
) -> str:
    """hook script を隔離 TMPDIR / XDG_STATE_HOME で実行し、additionalContext を返す。

    実環境の ``${XDG_STATE_HOME:-$HOME/.local/state}/agent-discipline`` を汚さないよう、
    呼び出し側が用意した一時ディレクトリを TMPDIR と XDG_STATE_HOME として渡す。locale が
    None の場合は LC_ALL/LANG を設定せず、呼び出し元プロセスの ambient を
    subprocess へ継承させる (locale 未指定 fallback。この経路の実走検証は
    LocaleFallbackDeliveryTests が ambient を制御して行う)。locale が
    利用可能であれば LC_ALL/LANG に固定する (detect_utf8_locale 参照) が、
    これは hook script 内部 (文字数の計上等) の locale 依存動作を安定させる
    best-effort な補助にすぎず、この Python プロセス自身の subprocess 出力
    デコードは encoding="utf-8" を明示し、親プロセスの locale 設定に依存
    させない。既定値 (locale=UTF8_LOCALE) は関数定義時点の検出済み値に
    束縛されるため、呼び出し側が明示的に locale 引数を渡さない限り、この後
    グローバル UTF8_LOCALE が (テスト等で) 書き換えられても影響を受けない
    (env pin の決定性を、locale probe 結果の後からの変更から切り離すため)。
    """
    env = os.environ.copy()
    env["TMPDIR"] = tmp_dir
    env["XDG_STATE_HOME"] = tmp_dir
    if locale is not None:
        env["LC_ALL"] = locale
        env["LANG"] = locale
    result = subprocess.run(
        ["/bin/bash", str(script), *(args or [])],
        cwd=REPO_ROOT,
        env=env,
        input=json.dumps(payload, ensure_ascii=False),
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=10,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"{script.name} 異常終了 (code={result.returncode}): {result.stderr}"
        )
    if not result.stdout.strip():
        raise AssertionError(
            f"{script.name} が additionalContext を出力しなかった (stderr: {result.stderr})"
        )
    data = json.loads(result.stdout)
    return data["hookSpecificOutput"]["additionalContext"]


def delivery_part1(
    tmp_dir: str,
    locale: str | None = UTF8_LOCALE,
    script: Path = INJECT_ALWAYS_SH,
) -> str:
    """SessionStart (inject-always.sh) が配送する additionalContext (自己修復指示 +
    delivery-note + (参照パス) 行 + always-1.md)。配送内容はモデルに依らない。

    locale は run_hook へそのまま渡す (既定は定義時点で束縛された検出済み
    UTF-8 locale。locale fallback 検証だけが None を明示指定し、run_hook に
    LC_ALL/LANG を設定させず、テストが制御した ambient を継承させる)。script は
    既定でリポジトリの inject-always.sh を使い、locale fallback 検証だけが
    合成本文に置き換えた複製の inject-always.sh を渡す
    (copy_hooks_with_synthetic_always_1 参照)。
    """
    payload = {"session_id": "size-budget-part-1", "hook_event_name": "SessionStart"}
    return run_hook(script, payload, tmp_dir, locale=locale)


# locale fallback 検証で、複製した always-1.md の配送本文と置き換える固定の合成本文。
# 日本語 3,000 字 (UTF-8 で 9,000 バイト) で、これだけでバイト数は 8,000 を超える。
# 自己修復指示・配送メモ・参照パスの行を足しても、文字数は 8,000 を大きく下回る。
# 長い 1 行にせず 1 行 1 文にする (awk の実装による行長の制限を受けないため)。
SYNTHETIC_ALWAYS_1_SENTENCE = "これは縮退の検査のための合成本文である。"
SYNTHETIC_ALWAYS_1_BODY = "\n".join([SYNTHETIC_ALWAYS_1_SENTENCE] * 150)


def copy_hooks_with_synthetic_always_1(directory: str) -> Path:
    """plugin の ``hooks/`` を directory へ複製し、複製した always-1.md の配送本文を
    SYNTHETIC_ALWAYS_1_BODY に置き換えて、複製の ``hooks/`` のパスを返す。

    inject-always.sh は自身の場所を基準に ``lib/prompt-body.sh`` と ``../prompts/``
    の always-1.md・delivery-note.md を読むため、``hooks/`` を丸ごと複製する。
    always-1.md の先頭のヘッダコメントは残し、その後の本文だけを置き換える。
    """
    hooks = Path(directory) / "hooks"
    shutil.copytree(SCRIPTS.parent, hooks)
    always_1 = hooks / "prompts" / "always-1.md"
    header = leading_html_comment(read(always_1))
    prefix = f"{header}\n\n" if header else ""
    always_1.write_text(f"{prefix}{SYNTHETIC_ALWAYS_1_BODY}\n", encoding="utf-8")
    return hooks


# inject-always.sh の自己修復指示の代入 (`SELF_HEAL='...'` の 1 行)。
SELF_HEAL_ASSIGNMENT = re.compile(r"^SELF_HEAL='([^']*)'$", re.MULTILINE)


def self_heal_text() -> str:
    """inject-always.sh の SELF_HEAL の値を返す (代入が見つからなければ空文字)。

    UTF-8 locale が無いホストで、組み立てる payload の文字数を見積もるのに使う。
    """
    match = SELF_HEAL_ASSIGNMENT.search(read(INJECT_ALWAYS_SH))
    return match.group(1) if match else ""


def body_without_leading_comment(text: str) -> str:
    """prompt ファイルの内容から、hook が配送する本文を求める。

    ファイルが ``<!--`` で始まり ``-->`` で閉じる場合は、その先頭コメント (保守者向け
    ヘッダ) と直後に続く空行を除く。先頭がコメントでない・閉じていない場合は内容を
    そのまま使う。先頭のコメントが rule マーカーの場合も除かない。hook は ``$(...)`` で
    読むため末尾の改行を落とす。
    """
    match = re.match(r"<!--.*?-->", text, re.DOTALL)
    if match is None or re.fullmatch(
        r"<!--\s*(?:subagent-)?rule:[A-Za-z0-9_-]+\s*-->", match.group(0)
    ):
        return text.rstrip("\n")
    rest = re.sub(r"\A(?:[ \t]*\n)+", "", text[match.end():], count=1)
    return rest.rstrip("\n")


def payload_content_missing(context: str, source_md: Path) -> list[str]:
    """context (hook が生成した additionalContext) に、source_md の配送本文
    (先頭のヘッダコメントを除いた本文。body_without_leading_comment 参照) の
    全体が実際に含まれているかを検査する。

    サイズ (UTF-16 code unit 数) のみの検査、あるいは先頭見出し行 1 行のみの
    照合では、見出しだけ含んで本文の大半を欠落させた payload や、別要素が同じ
    見出しを引用しているだけの payload でも green になってしまう。各 hook は
    対応する md ファイルから先頭のヘッダコメントと直後の空行を除いた本文を
    そのまま埋め込み、それ以外の空白・改行を変形しないため、正規化なしの
    単純な substring 包含で判定できる。
    """
    body = body_without_leading_comment(read(source_md))
    if body not in context:
        return [
            f"{source_md.name} の配送本文 (先頭のヘッダコメントを除く) の全体が"
            " payload に含まれない"
        ]
    return []


def delivery_note_payload_text() -> str:
    """delivery-note.md 本文からヘッダコメントを除いた配送ペイロード部分を返す。

    inject-always.sh の NOTE 変数 (`read_agent_discipline_prompt` で
    delivery-note.md のヘッダコメントを除いて読んだ本文) がそのまま
    additionalContext に埋め込まれるため、ヘッダコメント除去後のペイロード
    文字列が context に残存していれば、この要素が縮退で落とされていないと
    確認できる。
    """
    text = read(DELIVERY_NOTE_MD)
    header = leading_html_comment(text)
    payload = text[len(header):] if header else text
    return payload.strip()


def pre_degradation_missing_elements(context: str, note_payload: str) -> list[str]:
    """inject-always.sh の段階的縮退のうち、配送メモ (delivery-note.md) 本文の
    残存 (無条件必須) を context から確認する。

    inject-always.sh は 8K 超過時にまず (参照パス) 行のみを落とす第一段縮退を
    明示的に許可しているため、この行単独の欠落は fail 条件にしない (深い
    checkout パス等での正当な縮退を誤検知しないため)。一方、配送メモ本文は
    段階的縮退ガードを持つ経路 (delivery_part1) のサイズ測定が
    「縮退後 payload がたまたま予算内に収まっただけ」の場合にも
    green になりうる盲点を塞ぐ、本文喪失・第二段以降の縮退に対する唯一の
    防衛線であるため、無条件必須とする。note_payload は呼び出し側が
    delivery_note_payload_text() 等で用意した配送メモ本文の期待値を渡す
    (この関数自体はファイル I/O を行わない)。
    """
    missing = []
    if not note_payload:
        # note_payload が空 (ヘッダのみ・空白のみのメモから抽出された場合等)
        # だと比較対象が空文字列になり `in` 判定が常に真になって検査が
        # skip されてしまう (副作用として常に成功扱いになる)。空・空白のみの
        # note_payload はそれ自体を「メモ本文の欠落」として fail-closed に扱う。
        missing.append("delivery-note.md から配送メモ本文を抽出できない (空・ヘッダのみの疑い)")
    elif note_payload not in context:
        missing.append("delivery-note.md の配送メモ本文が無い (縮退の疑い)")
    return missing


# 段階的縮退ガードを持つ経路 (inject-always.sh のみ。inject-rules-part.sh /
# inject-subagent-rules.sh は縮退ガードを持たない)。
PART1_DELIVERY_LABEL = "part 1 配送 (inject-always.sh)"
PRE_DEGRADATION_DELIVERY_BUILDERS = {
    PART1_DELIVERY_LABEL: delivery_part1,
}


def delivery_rules_part(part: str, tmp_dir: str) -> str:
    """UserPromptSubmit (inject-rules-part.sh <part>) が配送する always-<part>.md。"""
    payload = {
        "session_id": f"size-budget-part-{part}",
        "hook_event_name": "UserPromptSubmit",
    }
    return run_hook(INJECT_RULES_PART_SH, payload, tmp_dir, args=[part])


def delivery_subagent(tmp_dir: str) -> str:
    """SubagentStart (inject-subagent-rules.sh) が配送する subagent-rules.md の本文。"""
    return run_hook(INJECT_SUBAGENT_RULES_SH, {}, tmp_dir)


@unittest.skipUnless(shutil.which("jq"), "hook integration requires jq")
class SizeBudgetTests(unittest.TestCase):
    """各配送経路が実際に生成する additionalContext が配送予算 (8,000 UTF-16
    units 以下) に収まること。

    DELIVERY_BUILDERS のキーが計測対象の配送経路の一覧そのものである
    (part 1/2/3 配送・subagent-rules 配送の計 4 経路)。判定は共有述語
    within_size_budget を使い、4 経路すべて無条件に実行する (locale 検出の成否に
    よらず skip しない)。

    段階的縮退ガードを持つ part 1 配送 (PRE_DEGRADATION_DELIVERY_BUILDERS) はさらに、
    配送メモ (delivery-note.md) 本文が payload に残存していることをサイズ予算検査の
    合否判定に無条件で組み込む (pre_degradation_missing_elements 参照)。
    inject-always.sh が明示的に許可する第一段縮退 ((参照パス) 行のみを落とす)
    は許容し、この行単独の欠落は fail 条件にしない。UTF8_LOCALE (detect_utf8_
    locale が best-effort に検出する UTF-8 系 locale) は run_hook が hook
    subprocess の env を設定する補助にのみ使い、いずれの検査も gate しない。
    """

    DELIVERY_BUILDERS = {
        PART1_DELIVERY_LABEL: delivery_part1,
        "part 2 配送 (inject-rules-part.sh 2)": (
            lambda tmp_dir: delivery_rules_part("2", tmp_dir)
        ),
        "part 3 配送 (inject-rules-part.sh 3)": (
            lambda tmp_dir: delivery_rules_part("3", tmp_dir)
        ),
        "subagent-rules 配送 (inject-subagent-rules.sh)": delivery_subagent,
    }

    def test_all_delivery_paths_within_budget(self) -> None:
        """各配送経路の additionalContext が配送予算 (SIZE_BUDGET_UNITS) 以下に
        収まること。段階的縮退ガード付きの part 1 配送は配送メモ本文の残存も合否
        判定に組み込む (クラス docstring 参照)。4 経路すべて無条件に実行する。
        """
        note_payload = delivery_note_payload_text()
        violations = []
        for label, builder in self.DELIVERY_BUILDERS.items():
            with tempfile.TemporaryDirectory() as tmp_dir:
                context = builder(tmp_dir)
            length = utf16_length(context)
            if not within_size_budget(length):
                violations.append(f"{label}: 予算超過 ({length} units)")
            if label in PRE_DEGRADATION_DELIVERY_BUILDERS:
                missing = pre_degradation_missing_elements(context, note_payload)
                if missing:
                    violations.append(f"{label}: 配送メモ本文の証拠が無い {missing}")
        self.assertEqual(
            [],
            violations,
            f"配送予算 ({SIZE_BUDGET_UNITS} UTF-16 units 以下) を超過、または"
            f"配送メモ本文の証拠を確認できない経路: {violations}",
        )

    def test_subagent_delivery_includes_source_file_content(self) -> None:
        """SubagentStart の配送 (inject-subagent-rules.sh) の additionalContext に
        subagent-rules.md の配送本文の全体が含まれること (payload_content_missing 参照)。

        サイズ検査 (test_all_delivery_paths_within_budget) はサイズのみを見るため、
        hook が本文を欠落させた (それでいて長さだけは偶然予算内に収まる) 出力でも
        green になる。part 1/2/3 配送の本文は
        tests/test_agent_discipline_unified_discipline.py が完全一致で検査する。
        """
        with tempfile.TemporaryDirectory() as tmp_dir:
            context = delivery_subagent(tmp_dir)
        self.assertEqual([], payload_content_missing(context, SUBAGENT_MD))

    def test_pre_degradation_check_runs_unconditionally_without_utf8_locale(
        self,
    ) -> None:
        """UTF8_LOCALE が None (locale probe 失敗) をシミュレートしても、part 1 配送
        経路の hook 出力が実検出済み locale で pin した場合と同一であり、
        予算・配送メモ本文の各検査が skip されず実行されること。

        run_hook の locale 引数は既定で (関数定義時点で束縛されるため、この後
        グローバル UTF8_LOCALE を書き換えても) 検出済みの値を使い続ける。この
        独立性により、hook subprocess の起動 env はこのシミュレーション中も
        実検出済み locale で決定的に pin されたままになり、検査結果が test
        実行環境の ambient locale (既定 locale) に左右されない。
        """
        with tempfile.TemporaryDirectory() as tmp_dir_pinned:
            pinned_context = delivery_part1(tmp_dir_pinned)

        global UTF8_LOCALE
        original = UTF8_LOCALE
        UTF8_LOCALE = None
        try:
            with tempfile.TemporaryDirectory() as tmp_dir_simulated:
                simulated_context = delivery_part1(tmp_dir_simulated)
        finally:
            UTF8_LOCALE = original

        self.assertEqual(
            pinned_context,
            simulated_context,
            "UTF8_LOCALE=None のシミュレーション下で hook の出力が変化した"
            " (env pin がグローバルの書き換えに追従してしまっている疑い)",
        )
        length = utf16_length(simulated_context)
        self.assertTrue(within_size_budget(length), f"予算超過 ({length} units)")
        missing = pre_degradation_missing_elements(
            simulated_context, delivery_note_payload_text()
        )
        self.assertEqual([], missing, f"配送メモ本文の証拠が無い: {missing}")


class RunnerLocaleDefaultBindingTests(unittest.TestCase):
    """run_hook の locale 既定値が import 時の probe 結果へ定義時束縛されて
    いることの独立契約検査。

    配送出力の比較では束縛方式を検証しない — UTF-8 系 ambient のホストでは
    束縛方式に依らず出力が一致しうるため、比較は判別力を持たない。既定値
    そのものを、import 時に保存した不変 snapshot (UTF8_LOCALE_AT_IMPORT) と
    突き合わせる。probe の再実行もしない (再実行は一時的な失敗という別の
    不確実性を期待値に持ち込むため)。
    """

    def test_run_hook_locale_default_is_bound_at_definition_time(self) -> None:
        runner_default = inspect.signature(run_hook).parameters["locale"].default
        self.assertEqual(
            UTF8_LOCALE_AT_IMPORT,
            runner_default,
            "run_hook の locale 既定値が import 時の検出値と一致しない"
            " (定義時束縛の後退の疑い)",
        )


# locale を参照せず入力を常に UTF-8 として数える ``wc`` の fake の本体 (Python)。
# ``-m`` には UTF-8 の code point 数、``-c`` にはバイト数を返し、それ以外の引数は
# exit 2 にする。
LOCALE_IGNORING_WC_PROGRAM = """\
import sys
data = sys.stdin.buffer.read()
option = sys.argv[1] if len(sys.argv) > 1 else ""
if option == "-m":
    print(len(data.decode("utf-8", errors="replace")))
elif option == "-c":
    print(len(data))
else:
    sys.exit(2)
"""


def write_locale_ignoring_wc(directory: str) -> Path:
    """locale を参照しない ``wc`` の fake を directory に実行可能ファイルとして作る。

    ``wc -m`` の locale の扱いは実装によって異なり、C / POSIX locale でも
    バイト数ではなく UTF-8 の code point 数を返す実装 (uutils coreutils の一部の版
    など) がある。directory を PATH の先頭に置くと、hook が外部の ``wc`` で文字数を
    数えた場合にこの fake が使われる。fake は sh から現在の Python
    インタプリタを呼ぶ (shebang のパス長の制限を受けないため)。
    """
    script = Path(directory) / "wc"
    script.write_text(
        "#!/bin/sh\n"
        f'exec {shlex.quote(sys.executable)} -I -c'
        f' {shlex.quote(LOCALE_IGNORING_WC_PROGRAM)} "$@"\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


@unittest.skipUnless(shutil.which("jq"), "hook integration requires jq")
class LocaleFallbackDeliveryTests(unittest.TestCase):
    """UTF-8 locale が env に固定されない hook 起動経路 (locale fallback) の実走検証。

    SizeBudgetTests は hook subprocess の LC_ALL/LANG を検出済み UTF-8 locale に
    固定して起動するため、「非 UTF-8 locale では inject-always.sh の文字数の計上
    (bash の ``${#変数}``) がバイト計上になり縮退が発動する」経路を実走しない。
    本クラスはその経路を、ambient locale に依存せず決定的に実走させる:

    - 制御用 locale: detect_non_utf8_locale が `locale -a` から選ぶ単一バイト
      locale (C / POSIX) を、テストが os.environ の LC_ALL/LANG へ一時設定し
      (元々キーが無かった状態も含めて try/finally で完全復元)、builder には
      locale=None を渡す。run_hook 自身は locale を上書きせず、テストが制御
      した ambient を hook subprocess が env の copy 経由で継承する (= locale
      未指定 fallback 分岐の実走)。ambient は区間内でテストが明示制御する
      ため、テスト実行環境の既定 locale には依存しない
    - 対象経路: 段階的縮退ガードを持つ inject-always.sh の part 1 配送のみ。他の
      経路はサイズ計測を持たず locale で挙動が変わらないため対象外
    - 合成本文に置き換えた複製: inject-always.sh は自身の場所を基準に
      ``lib/prompt-body.sh`` と ``../prompts/`` の always-1.md・delivery-note.md を
      読む。そこで plugin の ``hooks/`` を一時ディレクトリへ複製し
      (copy_hooks_with_synthetic_always_1)、複製した always-1.md の配送本文
      (先頭のヘッダコメントの外) を固定の合成本文 (SYNTHETIC_ALWAYS_1_BODY) に
      置き換えて、複製した inject-always.sh を実行する。リポジトリのファイルは変えない
    - 期待挙動: 非 UTF-8 locale では hook が日本語 payload をバイト数
      (UTF-8 で 1 文字 3 バイト前後) で計上する。合成本文だけで 8,000 バイトを
      超えるため、二段縮退 ((参照パス) 行の除去 → 配送メモ全体の除去) が
      発動して ESSENTIAL (自己修復指示 + CORE) だけが配送される。CORE は
      合成本文 (複製した always-1.md の、先頭のヘッダコメントを除いた本文) で
      ある。検査は文言の逐語固定ではなく縮退機構の意味的検証とする:
      (a) hook が正常終了し additionalContext を持つ有効な JSON を返す
      (b) 配送メモ (delivery-note.md) 本文が payload に存在しない
      (c) (参照パス) 行が payload に存在しない
      (d) CORE (合成本文) が payload に残存する (ESSENTIAL 不落)
      (e) payload が自己修復指示 (「(自己修復)」) で始まる
    - 外部コマンドの実装差への非依存: locale を参照せず code point 数を返す
      ``wc`` の fake (write_locale_ignoring_wc) を PATH の先頭に置いた状態でも
      (a)〜(e) が成り立つことを検査する。hook の計上が外部の ``wc`` の実装
      (GNU / BSD / uutils coreutils) に左右されないことを、uutils coreutils の
      無い環境でも確かめるため
    - 合成本文を使う理由: 実際の always-1.md の大きさに依らず、組み立てた payload
      全体 (自己修復指示・配送メモ・参照パスの行・合成本文) が、バイト数では
      8,000 を超え、文字数では 8,000 以下に収まる入力が要るため。文字数でも
      8,000 を超えると、文字数で計上する hook でも縮退が起き、バイト計上の検査と
      して区別できなくなる。この 2 つの前提は、各テストが単一バイト locale で
      hook を実行する前に、UTF-8 locale で同じ複製が組み立てる payload を測って
      確かめる (_synthetic_hooks_copy)。UTF-8 locale が確認できない場合 (UTF8_LOCALE
      が None) は、測る代わりに Python で見積もる: 合成本文のバイト数が 8,000 を
      超えることと、自己修復指示 (inject-always.sh の SELF_HEAL の代入から読む)・
      配送メモ・複製先のパスから組み立てた参照パスの行・合成本文の文字数の和が
      8,000 以下であることを確かめる
    - skip 境界: 制御用の単一バイト locale (C / POSIX) がホストで確認できない
      場合 (detect_non_utf8_locale が None) のみ、理由付きの明示 skip とする。
      UTF-8 locale が確認できない場合は skip せず、前提を見積もりで確かめて
      (a)〜(e) を実行する。
      locale 由来の skip 条件はこれ以外に設けない (クラスに付く jq 可用性の
      skip guard は hook 統合テスト共通の環境前提であり、本契約の対象外として
      維持する)
    - 他の検査からの独立: ambient の変更は builder 1 回の実行区間に限定して
      完全復元するため、UTF-8 固定で実行される SizeBudgetTests の予算・内容・
      配送メモ本文の検査 (定義時束縛の locale 固定・無条件実行) の合否に影響
      しない
    """

    def _deliver_under_non_utf8_locale(
        self, builder, path_prefix: str | None = None
    ) -> str:
        """制御用単一バイト locale を ambient に一時設定し、locale=None で
        builder を実行して additionalContext を返す。

        run_hook 自身は locale を上書きせず、テストが制御した ambient
        LC_ALL/LANG を hook subprocess が継承する (locale 未指定 fallback
        分岐の実走)。path_prefix を渡すと、同じ区間だけ ambient の PATH の
        先頭にそのディレクトリを加える (外部コマンドを fake に差し替えるため)。
        detect_non_utf8_locale が None の場合は理由付きで skipTest する。
        locale の検出と skip 判定は環境変更より前に行い、環境変更は builder
        1 回の実行区間に限定し、元々キーが無かった状態も含めて完全復元する。
        """
        locale = detect_non_utf8_locale()
        if locale is None:
            self.skipTest(
                "制御用の単一バイト locale (C / POSIX) がホストで確認できないため skip"
            )
        keys = ("LC_ALL", "LANG", "PATH")
        saved = {key: os.environ[key] for key in keys if key in os.environ}
        with tempfile.TemporaryDirectory() as tmp_dir:
            try:
                os.environ["LC_ALL"] = locale
                os.environ["LANG"] = locale
                if path_prefix is not None:
                    # PATH が未設定なら既定の検索 path を続け、jq 等を見つけられるようにする。
                    os.environ["PATH"] = os.pathsep.join(
                        [path_prefix, saved.get("PATH", os.defpath)]
                    )
                return builder(tmp_dir, None)
            finally:
                for key in keys:
                    if key in saved:
                        os.environ[key] = saved[key]
                    else:
                        os.environ.pop(key, None)

    def _assert_fake_wc_takes_precedence(self, fake_bin: str) -> None:
        """fake_bin を PATH の先頭に置いた bash で ``wc -m`` を実行すると、C
        locale でも fake が code point 数を返すことを確かめる。

        fake が PATH で優先されない環境では、hook が外部の ``wc`` に依存して
        いても縮退の検査が green になりうるため、前提として検査する。
        """
        env = os.environ.copy()
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        env["PATH"] = os.pathsep.join([fake_bin, env.get("PATH", os.defpath)])
        # 非 ASCII の文字列は argv ではなく stdin に UTF-8 で渡す (argv の encode は親の
        # Python の locale に左右されるため)。
        result = subprocess.run(
            ["/bin/bash", "-c", "wc -m"],
            input="日本語",
            env=env,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(
            "3",
            result.stdout.strip(),
            "PATH の先頭に置いた fake の wc が使われていない"
            f" (stdout: {result.stdout!r}, stderr: {result.stderr!r})",
        )

    def _synthetic_hooks_copy(self, directory: str) -> Path:
        """always-1.md の配送本文を合成本文に置き換えた ``hooks/`` の複製を directory に
        作り、そのパスを返す。

        返す前に、組み立てる payload のバイト数が 8,000 を超え、文字数が 8,000 以下で
        あることを確かめる。UTF-8 locale が確認できれば測り
        (_assert_synthetic_payload_measured)、確認できなければ Python で見積もる
        (_assert_synthetic_payload_estimated)。
        """
        hooks = copy_hooks_with_synthetic_always_1(directory)
        if UTF8_LOCALE is None:
            self._assert_synthetic_payload_estimated(hooks)
        else:
            self._assert_synthetic_payload_measured(hooks)
        return hooks

    def _assert_synthetic_payload_estimated(self, hooks: Path) -> None:
        """UTF-8 locale が無い場合に、組み立てる payload の大きさを Python で見積もる。

        hook は自己修復指示・配送メモ・参照パスの行・合成本文を改行でつないで組み立てる。
        自己修復指示は inject-always.sh の SELF_HEAL の代入から読み、参照パスの行は
        複製先の prompts ディレクトリのパスから組み立てる。
        """
        self_heal = self_heal_text()
        self.assertTrue(self_heal, "inject-always.sh から SELF_HEAL の値を読み取れない")
        path_line = f"{PATH_LINE_PREFIX}{hooks / 'prompts'}"
        note = delivery_note_payload_text()
        estimated = "\n".join((self_heal, note, path_line, SYNTHETIC_ALWAYS_1_BODY))
        self.assertGreater(
            len(SYNTHETIC_ALWAYS_1_BODY.encode("utf-8")),
            SIZE_BUDGET_UNITS,
            "合成本文がバイト数で 8,000 を超えない (縮退が発動する前提が成り立たない)",
        )
        self.assertLessEqual(
            len(estimated),
            SIZE_BUDGET_UNITS,
            "見積もった payload が文字数でも 8,000 を超える (文字数で計上しても縮退が"
            "起き、バイト計上の検査として区別できない)",
        )

    def _assert_synthetic_payload_measured(self, hooks: Path) -> None:
        """同じ複製の inject-always.sh を UTF-8 locale (文字数で計上) で実行し、
        組み立てた payload を測る。

        文字数で計上すると縮退しないため、この配送は自己修復指示・配送メモ・参照パスの
        行・合成本文を含む payload 全体になる。
        """
        script = hooks / "scripts" / INJECT_ALWAYS_SH.name
        with tempfile.TemporaryDirectory() as tmp_dir:
            full = delivery_part1(tmp_dir, UTF8_LOCALE, script=script)
        self.assertEqual(
            [],
            pre_degradation_missing_elements(full, delivery_note_payload_text()),
            "UTF-8 locale の配送に配送メモ本文が無い (payload 全体を測れていない)",
        )
        self.assertIn(
            PATH_LINE_PREFIX,
            full,
            "UTF-8 locale の配送に (参照パス) 行が無い (payload 全体を測れていない)",
        )
        self.assertGreater(
            len(full.encode("utf-8")),
            SIZE_BUDGET_UNITS,
            "組み立てた payload がバイト数で 8,000 を超えない (縮退が発動する前提が成り立たない)",
        )
        self.assertLessEqual(
            len(full),
            SIZE_BUDGET_UNITS,
            "組み立てた payload が文字数でも 8,000 を超える (文字数で計上しても縮退が起き、"
            "バイト計上の検査として区別できない)",
        )

    def _assert_degraded_to_essential(self, context: str, always_1: Path) -> None:
        """context がバイト計上の二段縮退後の ESSENTIAL のみであること (b)〜(e)。

        (a) は run_hook 内の検証 (正常終了・additionalContext 存在) が担う。
        always_1 は hook が読んだ (合成本文に置き換えた複製の) always-1.md で、
        (d) に使う。
        """
        note_payload = delivery_note_payload_text()
        self.assertTrue(
            note_payload, "delivery-note.md から配送メモ本文を抽出できない (空・ヘッダのみの疑い)"
        )
        self.assertNotIn(
            note_payload,
            context,
            "配送メモ本文が縮退後も payload に残存している"
            " (バイト計上での二段縮退が発動していない疑い)",
        )
        self.assertNotIn(
            PATH_LINE_PREFIX,
            context,
            "(参照パス) 行が縮退後も payload に残存している (第一段縮退が発動していない疑い)",
        )
        self.assertEqual(
            [],
            payload_content_missing(context, always_1),
            "ルール md の配送本文が縮退で欠落している (ESSENTIAL が不落単位になっていない疑い)",
        )
        self.assertTrue(
            context.startswith("(自己修復)"),
            "payload が自己修復指示で始まっていない",
        )

    def test_part1_delivery_degrades_to_essential_under_non_utf8_locale(
        self,
    ) -> None:
        """合成本文に置き換えた複製に対する part 1 配送がバイト計上の縮退で
        ESSENTIAL のみになること (a)〜(e)。"""
        with tempfile.TemporaryDirectory() as copy_dir:
            hooks = self._synthetic_hooks_copy(copy_dir)
            builder = functools.partial(
                delivery_part1, script=hooks / "scripts" / INJECT_ALWAYS_SH.name
            )
            context = self._deliver_under_non_utf8_locale(builder)
            always_1 = hooks / "prompts" / "always-1.md"
            self._assert_degraded_to_essential(context, always_1)

    def test_part1_delivery_degrades_even_if_wc_ignores_the_locale(self) -> None:
        """locale を参照しない ``wc`` が PATH の先頭にあっても、合成本文に置き換えた
        複製に対する part 1 配送がバイト計上の縮退で ESSENTIAL のみになること
        (a)〜(e)。"""
        with tempfile.TemporaryDirectory() as copy_dir:
            hooks = self._synthetic_hooks_copy(copy_dir)
            builder = functools.partial(
                delivery_part1, script=hooks / "scripts" / INJECT_ALWAYS_SH.name
            )
            with tempfile.TemporaryDirectory() as fake_bin:
                write_locale_ignoring_wc(fake_bin)
                self._assert_fake_wc_takes_precedence(fake_bin)
                context = self._deliver_under_non_utf8_locale(
                    builder, path_prefix=fake_bin
                )
            always_1 = hooks / "prompts" / "always-1.md"
            self._assert_degraded_to_essential(context, always_1)


class BudgetBoundaryTests(unittest.TestCase):
    """配送予算の境界判定 (within_size_budget) を、実ファイルに依存しない
    synthetic な文字列で固定する。"""

    def test_budget_boundary_accepts_8000_and_rejects_8001(self) -> None:
        """ちょうど 8,000 UTF-16 units の文字列は共有述語 within_size_budget が
        受理し (inject-always.sh の `-gt 8000` 縮退条件と整合)、8,001 units は
        拒否すること。
        """
        at_budget = "あ" * SIZE_BUDGET_UNITS
        over_budget = "あ" * (SIZE_BUDGET_UNITS + 1)
        self.assertEqual(SIZE_BUDGET_UNITS, utf16_length(at_budget))
        self.assertEqual(SIZE_BUDGET_UNITS + 1, utf16_length(over_budget))
        self.assertTrue(within_size_budget(utf16_length(at_budget)))
        self.assertFalse(within_size_budget(utf16_length(over_budget)))


class PreDegradationCheckTests(unittest.TestCase):
    """配送メモ本文の残存の判定 (pre_degradation_missing_elements) を、実ファイルに
    依存しない synthetic な文字列で固定する。"""

    def test_pre_degradation_check_tolerates_path_line_removal(self) -> None:
        """(参照パス) 行が欠落した payload であっても、配送メモ本文さえ残って
        いれば pre_degradation_missing_elements は fail させないこと
        (inject-always.sh が明示的に許可する第一段縮退への追従)。
        """
        note_payload = "synthetic delivery note body。"
        context_without_path_line = f"body text without a path line\n\n{note_payload}\n"
        self.assertNotIn(PATH_LINE_PREFIX, context_without_path_line)
        self.assertEqual(
            [],
            pre_degradation_missing_elements(context_without_path_line, note_payload),
        )

    def test_pre_degradation_check_fails_when_note_body_missing(self) -> None:
        """配送メモ本文が欠落した payload は、(参照パス) 行の有無に関わらず
        pre_degradation_missing_elements を fail させること (本文喪失・
        第二段以降の縮退を検出する)。
        """
        note_payload = "synthetic delivery note body。"
        context_without_note = f"{PATH_LINE_PREFIX}/some/path\n\nunrelated body text\n"
        self.assertNotEqual(
            [], pre_degradation_missing_elements(context_without_note, note_payload)
        )

    def test_pre_degradation_check_fails_closed_on_empty_note_payload(self) -> None:
        """note_payload 自体が空文字列 (delivery-note.md がヘッダのみ等で本文
        を抽出できない場合) は、`in` 判定が常に真になり検査が事実上無効化
        されないよう、それ自体を本文欠落として fail-closed に扱うこと。
        """
        context = f"{PATH_LINE_PREFIX}/some/path\n\nany body text\n"
        self.assertNotEqual([], pre_degradation_missing_elements(context, ""))


if __name__ == "__main__":
    unittest.main()
