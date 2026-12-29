# natsuume's Claude Code Plugin Marketplace

natsuume が作成・公開している Claude Code プラグインのマーケットプレイスリポジトリです。

## インストール方法

まずこのマーケットプレイスを追加します（marketplace 名は `natsuume-plugins`）：

```bash
claude plugin marketplace add natsuume/natsuume-cc-marketplace
```

次に使いたいプラグインを `<plugin-name>@natsuume-plugins` の形式でインストールします：

```bash
claude plugin install git-guardrails@natsuume-plugins
```

> Claude Code セッション内からは `/plugin marketplace add natsuume/natsuume-cc-marketplace` → `/plugin install <plugin-name>@natsuume-plugins` でも同じ操作ができます。

## プラグイン一覧

| プラグイン | バージョン | 説明 |
|-----------|------------:|------|
| [git-guardrails](#git-guardrails) | 0.7.7 | GitHub Flow を構造強制するプラグイン。デフォルトブランチ (master/main) への直接書き込み経路 (commit / push / master/main を head とする PR 作成) を PreToolUse hook で deny し、変更を GitHub 上の PR merge 経由のみに限定する |
| [enforce-draft-pr](#enforce-draft-pr) | 1.0.0 | `--draft` の無い `gh pr create` を拒否し、`--draft` を付けて実行し直させる PreToolUse hook プラグイン (任意導入)。PR を常に draft として作成させ、レビューを経て ready 化する運用を支える |
| [auto-lint-check](#auto-lint-check) | 0.8.4 | 編集後の自動フォーマット適用、git commit 直前の staged ファイル lint、commit 直後の HEAD 再 lint を行うプラグイン。lint の ignore コメント挿入も編集時に禁止する |
| [pre-push-review](#pre-push-review) | 7.1.2 | `git push` 前に 2 つのレビュー (code review / security review) の完了を強制するプラグイン。レビュー済みマーカーと「commit 列 (HEAD / merge-base の OID) + ブランチ全差分」の同一性検証により、未レビューの commit が remote に到達するのを構造的にブロックする |
| [pre-push-codex-review](#pre-push-codex-review) | 4.1.1 | `git push` 前に codex review の完了を強制する gate。pre-push-review core と併用で 3 レビュー構成になる |
| [pre-merge-cross-review](#pre-merge-cross-review) | 4.1.1 | `gh pr merge` 前に codex review 完了 (PR 番号と head SHA を記録したローカル記録) を確認する軽量 merge gate。個人環境向けに「merge 前に 1 回だけ codex review」を成立させる |
| [update-default-branch](#update-default-branch) | 0.4.8 | PR マージ報告を契機にデフォルトブランチを最新化し、追跡先が消えたローカルブランチを片付けるプラグイン |
| [natsuume-statusline](#natsuume-statusline) | 0.11.8 | Claude Code の statusLine 表示 (パス / repo / branch / 変更量 / context 使用量 / レートリミット) を提供するプラグイン。`/natsuume-statusline:setup` で `~/.claude/settings.json` に登録する |
| [agent-discipline](#agent-discipline) | 7.1.0 | 作業規律を SessionStart / UserPromptSubmit / SubagentStart の hook で配送し、gh issue/pr body の未決定事項を PreToolUse で検知するプラグイン |
| [ui-discipline](#ui-discipline) | 0.7.0 | UI 実装の 2 規律を SessionStart / SubagentStart で常時注入し、残り 8 規律の本文と具体例を ui-patterns Skill が提供するプラグイン |
| [natsuume-writing](#natsuume-writing) | 0.14.0 | natsuume の文体規則でテックブログ・技術書・社内技術文書の執筆を支援し、文章作成一般のルールを成果物の日本語の文章すべてに適用するプラグイン |
| [cross-model-advisor](#cross-model-advisor) | 6.0.2 | Codex を advisor として相談し、Codex rescue / review / advisor を role 固有 runner subagent に閉じ込めて追跡喪失から復旧する。codex-advisor-runner が review cadence checkpoint の attestation footer を発行する (要 openai-codex plugin + Codex CLI) |
| [antigravity-advisor](#antigravity-advisor) | 0.3.1 | Antigravity CLI (agy) を read-only の advisor として相談する `/antigravity-advisor:consult` Skill、agy を git の work tree の外の空のディレクトリで 1 回起動して助言を返す runner subagent、相談の規律を main session と subagent に注入する hook、runner 以外からの wrapper の起動を止める hook を提供するプラグイン (要 agy CLI + jq) |
| [pre-merge-antigravity-review](#pre-merge-antigravity-review) | 1.0.1 | merge 前に current branch の PR の merge-base..HEAD の差分を Antigravity CLI (agy) で read-only でレビューする runner subagent と、レビューを終えていない PR の `gh pr merge` を止める merge gate を提供するプラグイン (要 agy CLI + jq + gh) |
| [rate-limit](#rate-limit) | 0.5.5 | Claude 自身がサブスクリプション usage limit (5h/週次の使用率と reset 時刻) を自律取得する `/rate-limit:status` Skill と、codex (OpenAI) の rate limit (週次枠使用率・reset 時刻) を取得する `/rate-limit:codex-status` Skill を提供するプラグイン。`/rate-limit:setup` で statusline キャッシュ連携を登録する |
| [antigravity-rate-limit](#antigravity-rate-limit) | 0.1.2 | Antigravity CLI (agy) の利用枠 (モデルのグループごとの週次枠・5 時間枠の残り割合と reset 時刻) を取得する `/antigravity-rate-limit:status` Skill を提供するプラグイン。`--max-used-percent <N>` で閾値判定する |
| [session-handoff](#session-handoff) | 2.0.0 | 自動圧縮の直前に handoff ドキュメントを作成させ、圧縮後の同じ会話に自動注入するプラグイン。設定により、context 使用率が閾値を超えたら作成を促し、次のセッション (`/clear`・起動直後) に注入する方式も選べる |
| [repo-analytics](#repo-analytics) | 0.2.10 | GitHub の issue/PR タイムラインから AI タスクのリードタイム (着手→PR ready) を分析し、生存バイアス・サイズ交絡を統制した推移レポート (Artifact + ターミナルサマリ) を生成するプラグイン |
| [enforce-japanese-response](#enforce-japanese-response) | 0.2.0 | settings の `language` が日本語のとき、turn 末尾の応答や tool 呼び出しの合間のメッセージが英語で書かれていたら検知し、日本語で書き直させるプラグイン |

---

## git-guardrails

GitHub Flow に準拠した Git ワークフローを **構造強制** するプラグインです。「デフォルトブランチ (master/main) への変更は GitHub 上の PR merge 経由のみで取り込む」という運用を、ローカル側の write 経路 (commit / push / PR head) を 3 つの PreToolUse フックで多層防御することで保証します。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `block-default-branch-commit` | PreToolUse (`Bash`) | カレントブランチが master/main のときに `git commit` を deny。working branch を切ってから commit する運用を強制 |
| `block-default-branch-push` | PreToolUse (`Bash`) | master/main を更新するすべての push 系を deny。引数省略形 (`git push` 単独 / `git push origin`) や refspec 形式 (`feat:master`) も網羅 |
| `block-default-branch-pr` | PreToolUse (`Bash`) | `gh pr create` で head が master/main になる PR の作成を deny。`--head` 明示時もカレントブランチ判定時も両方カバー |

#### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| rebase-workflow | `/rebase-workflow` | rebase を用いてリモートのデフォルトブランチの変更を作業ブランチに取り込む |

> draft PR の強制 (`--draft` の無い `gh pr create` の deny) は、責務分離のため [enforce-draft-pr](#enforce-draft-pr) プラグインが提供します。draft 強制を使いたい場合はそちらを別途インストールしてください。

### キーワード

`git` `workflow` `github-flow` `rebase` `default-branch-protection`

---

## enforce-draft-pr

`--draft` の無い `gh pr create` を拒否 (deny) し、`--draft` を付けて実行し直すよう案内する `PreToolUse` フックプラグインです。「PR は必ず draft で起こし、レビュー後に手動で ready 化する」運用を強制したい場合に使います。git-guardrails とは独立したプラグインで、利用は任意 (使いたくない場合はインストールしないだけ) です。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `enforce-draft-pr` | PreToolUse | `--draft` の無い `gh pr create` を deny し、`--draft` を付けた再実行を案内する |

### キーワード

`git` `pr` `draft` `github` `github-flow`

---

## auto-lint-check

ignore コメント挿入を編集時に禁止し、 `git commit` 直前に staged ファイルを lint し、 編集後に自動フォーマットを適用し、 commit 直後に HEAD を再 lint して non-blocking フィードバックを返すプラグインです。 モノレポ構成のサブディレクトリにある linter / formatter 設定 (`pyproject.toml [tool.ruff]` / `package.json` の `eslintConfig` / `prettier` 等) も自動的に検出します。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `block-ignore-lint-comment` | PreToolUse (Edit/Write/MultiEdit/apply_patch) | ESLint / Prettier / Ruff の suppress コメント (eslint-disable 系、 prettier-ignore 系、 noqa 系、 ruff: noqa 系) の新規挿入を deny する |
| `code-format` | PostToolUse (Edit/Write/MultiEdit/apply_patch) | 編集直後に `eslint --fix` / `prettier --write` / `ruff check --fix` / `ruff format` を実行する。apply_patch の複数 path も個別に処理する |
| `block-commit-lint` | PreToolUse (Bash) | `git commit` を検知し、 staged ファイルを `eslint` / `ruff check --stdin-filename` で lint。 違反があれば commit を deny する (repo override 失敗は fail-closed deny) |
| `post-commit-lint` | PostToolUse (Bash) | commit 直後に HEAD の変更ファイルを再 lint し、 残った警告を non-blocking で stderr に通知 (commit 自体は許容) |

### 対応 linter / formatter

- JavaScript / TypeScript: ESLint, Prettier
- Python: Ruff (`check --fix` および `format`)

### 設定検出

`pyproject.toml` の `[tool.ruff]` / `[tool.ruff.lint]`、 `package.json` の `eslintConfig` / `prettier`、 `eslint.config.{js,mjs,cjs,ts,mts,cts}`、 `prettier.config.{js,mjs,cjs,ts,mts,cts}`、 `.prettierrc.{json,json5,yaml,yml,ts}` 等を編集対象ファイルから直近祖先方向に探索して採用します。

### キーワード

`lint` `format` `eslint` `prettier` `ruff` `quality`

---

## pre-push-review

`git push` を実行する前に **2 subagent によるレビュー** (`pre-push-review:code-reviewer` = self-contained correctness バグ検出 + `pre-push-review:security-reviewer` = self-contained security review) を必ず実行させ、未レビューな commit が remote に到達するのを構造的にブロックするプラグインです。codex review (OpenAI クロスモデルレビュー) の gate は [pre-push-codex-review](#pre-push-codex-review) プラグインが独立して担当します。両プラグインを併用すると、Anthropic 系 (code-reviewer) と OpenAI 系 (codex review) の **独立した 2 つのバグレビュー** に security review を加えた 3 レビュー構成になり、脆弱性経路も同じ最終形を観点でレビューされます。

2 レビューはいずれも subagent 経由で実行されます。これにより:

- **context isolation**: reviewer は raw stdout / stderr、実行可能な command、具体的な再現手順を subagent context に留め、親 session には severity / location / impact / verification / fix direction / disposition を保持した parent-safe report だけを返します。追加検証が必要な場合は同じ subagent を resume し、raw detail を親へ流さず結果だけを再要約します。これは agent prompt と contract test で固定する **instruction contract** であり、report 本文を機械検査して情報流出を遮断する **hard security boundary** ではありません。
- **起動・marker 発行経路の単一化**: 2 軸とも `Agent` / `Task` tool で起動し、`auto-mark.sh` が SubagentStart の launch attestation (開始時 hash の one-shot 記録)、PostToolUse (`SubagentHandback`) で hand-back された parent-safe report の記録、SubagentStop での report・hash 束縛の検証を経て marker を発行します (background 起動でも auto mode の hand-back でも完了を捕捉)。
- **namespace prefix 必須の subagent 検知**: `auto-mark.sh` の matcher は subagent_type が `pre-push-review:code-reviewer` / `pre-push-review:security-reviewer` の完全一致 (**namespace prefix 必須**) のみを検知します (他 plugin の同名 subagent が push gate marker を誤って書く bypass 経路を構造排除)。
- **`/pre-push-review:review` slash command は 2 subagent 並列発出**: deny メッセージとともに案内され、Claude はコマンド本文に固定された 2 `Agent` / `Task` tool call を 1 つのアシスタントメッセージ内で並列発出するだけです。順序揺れや起動漏れによる無駄ループが構造的に排除されます。wall-clock は最遅レビュー 1 本の時間で完了します。

security-reviewer / code-reviewer subagent を **self-contained** に保つのは、標準 skill (`/security-review` / `/code-review`) の代わりに (1) confidence / severity 付きの parent-safe report 契約を reviewer 側に固定し、(2) SubagentStart / SubagentStop / SubagentHandback の lifecycle hook で reviewer の実行を marker として検知し、(3) `tools` から `Agent` を除外して reviewer を read-only に保つためです (nested subagent は既定で起動できますが本 reviewer は使いません)。各 subagent は自前の prompt で single-pass review します。修正により branch 全差分 + 未コミット差分が変わると必須マーカーが自動失効するため、Claude は再走させる以外に push を通す手段がありません (= ループが構造的に強制されます)。

Linked worktree では marker、launch attestation、tombstone を main `.git` 直下ではなく、`git rev-parse --absolute-git-dir` が返す worktree 専用 git-dir (`.git/worktrees/<name>/`) に保存します。push deny メッセージは実際の marker storage を表示するため、main `.git` に残る別 worktree の marker と取り違えずに状態を確認できます。

branch の変更がテキスト系文書 (拡張子が `md` / `markdown` / `rst` / `adoc` のファイル。agent や skill の定義・`CLAUDE.md` など、coding agent が指示として読み込む Markdown を除く) だけの push では、code review のマーカーを要求しません。security review のマーカーは、文書に書かれた秘匿情報を見るために引き続き要求します。判定できない場合は 2 つのマーカーを要求します。定義と判定の範囲は [plugin README](plugins/pre-push-review/README.md#テキスト系文書のみの変更) を参照してください。

### 設計上のメリット

- **commit 履歴の意味的解像度を保てる**: 初期実装 / code review 指摘修正 / security 指摘修正をそれぞれ独立 commit として記録できる (`git log` / `blame` / `bisect` の精度が上がる)。commit 単位でレビューを強制する方式では、これらすべてが 1 commit に圧縮される
- **WIP / checkpoint commit の自由度**: 中間 commit を自由に重ねられるため、長時間 uncommitted 状態による作業損失リスクが減る
- **Web UI / IDE 経由の PR 作成にも対応**: push 段階で gate するため、PR 作成手段 (`gh CLI` / Web UI / IDE / API) のいずれを使われても **precondition (remote branch の存在) を破壊** することで構造的に PR 成立を阻止できる
- **多 commit PR の review 回数削減**: PR 全差分に対して 1 周のループで済む (実測ベースで 40-48% の review 回数削減見込み。1-commit PR では同等)

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `block-pre-push` | PreToolUse (`Bash`) | `git push` を検知し、2 マーカーが commit 列 (HEAD / merge-base の OID) + branch 全差分 + 未コミット差分のハッシュと一致しない場合に deny を返す (変更がテキスト系文書だけの push では security review のマーカーだけを照合する)。deny メッセージは Claude Code の `/pre-push-review:review` を案内する。default branch (master/main) 上の push は git-guardrails に委譲して skip |
| `auto-mark` | SubagentStart / PostToolUse (`SubagentHandback`) / SubagentStop (reviewer matcher) | 2 reviewer subagent の開始時に launch attestation (開始時 hash の one-shot 記録) を書き、auto mode で report が `SubagentHandback` 経由で届く場合はその Status を handback record に記録し、完了時 (SubagentStop) に agent_type・attestation の一回限りの消費・parent-safe report (handback record、無ければ `last_assistant_message`) の単一 `Status: pass\|findings` 行・開始時 hash と現在 hash の一致をすべて検証して対応するマーカーへハッシュを書き込む (background 起動でも完了を捕捉し、resume 後の再 stop・レビュー開始後の差分変更は fail-closed に遮断) |

#### Agents

| Agent 名 | 説明 |
|---------|------|
| `code-reviewer` | `git push` 前のレビューループの code review (correctness バグ検出) ステップで起動する self-contained subagent。 logic errors / null/undefined / error handling / resource leaks / concurrency / API misuse / data corruption の各カテゴリを自前の prompt で single-pass review し、 markdown report を親 session に返す |
| `security-reviewer` | `git push` 前のレビューループの security review ステップで起動する self-contained subagent。 input validation / authn / crypto / injection / data exposure の各カテゴリを自前の prompt で single-pass review し、 markdown report を親 session に返す。 標準 `/security-review` skill を invoke しないのは、 (1) confidence / severity 付きの parent-safe report 契約を固定し、 (2) SubagentStart / SubagentStop / SubagentHandback の lifecycle hook で reviewer の実行を marker として検知し、 (3) `tools` から `Agent` を除外して reviewer を read-only に保つため |

### キーワード

`push` `review` `quality` `code-review` `security-review` `subagent` `branch-diff` `pr-diff` `parallel`

---

## pre-push-codex-review

`git push` を実行する前に **codex review** (OpenAI クロスモデルレビュー) の完了を必ず実行させ、未レビューな commit が remote に到達するのを構造的にブロックするプラグインです。単独 install で自立動作し、[pre-push-review](#pre-push-review) core (code review / security review の 2 レビュー gate) と併用すると code / codex / security の 3 レビュー構成になります。

修正や commit 列の変更 (add→revert / amend / rebase 含む) により「commit 列 (HEAD / merge-base の OID) + ブランチ全差分」のハッシュが変わると codex マーカーは自動失効し、Claude は `pre-push-codex-review:codex-reviewer` subagent を再走させる以外に push を通す手段がありません。

branch の変更がテキスト系文書だけの push は、[pre-push-review](#pre-push-review) と同じ判定でマーカーを要求せずに通し、codex review wrapper も codex review を実行しません (codex-reviewer は `Status: skipped` を返します)。定義と判定の範囲は [plugin README](plugins/pre-push-codex-review/README.md#テキスト系文書のみの変更) を参照してください。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `block-pre-push-codex` | PreToolUse (`Bash`) | `git push` を検知し、codex マーカーが commit 列 + branch 全差分 + 未コミット差分のハッシュと一致しない場合に deny を返す (変更がテキスト系文書だけの push は通す)。push 検出・複合コマンド解析・target 解決・dirty-tree gate・空 push 判定・default branch 上での skip (git-guardrails への委譲) は、単独 install でも自立動作できるよう pre-push-review core の `block-pre-push.sh` と同等の判定を独立に実装している |
| `block-bg-codex-wrapper` | PreToolUse (`Bash`) | codex review wrapper (`run-pre-push-codex-review.sh`) の起動を検証し、`agent_type` が `pre-push-codex-review:codex-reviewer` (namespace 付き完全一致) でなければ deny する。background 起動では subagent が wrapper の stdout / stderr を完全に観察できないため、foreground 起動を強制する |
| `auto-mark` | SubagentStart / PostToolUse (`SubagentHandback`) / SubagentStop (matcher: `^pre-push-codex-review:codex-reviewer$`) | `pre-push-codex-review:codex-reviewer` subagent の実行完了を検知し、開始時 hash の launch attestation・hand-back された report (auto mode) または `last_assistant_message` の Status・完了時の一致検証・wrapper が書いた pending attestation との一致をすべて満たした場合のみ codex マーカーを書く |
| `inject-review-cadence-rules` | SessionStart | review cadence 規律 (`hooks/prompts/review-cadence-rules.md`) を `additionalContext` として常時注入する |
| `manage-review-cadence` | PreToolUse (`Bash`) / SubagentStart / PostToolUse (`SubagentHandback`) / SubagentStop / PostToolUseFailure / Stop / SessionEnd | review cadence の state 管理と enforcement。`pre-push-codex-review:codex-reviewer` / `pre-merge-cross-review:codex-reviewer` の成功 review と `cross-model-advisor:codex-review-runner` の成功 review を session ごとに合算し、5 サイクル完了で次の review 起動 (PreToolUse) と main session の停止 (Stop) を block する。reset は `cross-model-advisor:codex-advisor-runner` の checkpoint 充足 attestation、または checkpoint 相談の起動失敗 (PostToolUseFailure、fail-open) で行う。詳細は [plugin README](plugins/pre-push-codex-review/README.md#review-cadence) を参照 |

#### Agents

| Agent 名 | 説明 |
|---------|------|
| `codex-reviewer` | codex review wrapper (`run-pre-push-codex-review.sh`) を foreground で 1 回起動し、wrapper の stdout / stderr を subagent context 内で評価して parent-safe markdown report に抽象化する最小 subagent。tools は `Bash, Read` に制限し (`Read` は background 移行後の回収専用)、model は `sonnet` に固定する |

### pre-push-review core との併用設計

単独 install でも自立動作するため、共通 gate ロジック (push 検出・target 解決・dirty-tree gate 等) は pre-push-review core と独立に実装しています。deny メッセージも自分が検証するマーカーのみに言及し、core の deny メッセージにも codex マーカーへの言及はありません。両 plugin を併用した場合、`git push` を含む Bash 呼び出しは両方の PreToolUse hook を通過し、どちらか一方でも deny を返せば push は成立しません。

`hooks/scripts/lib/cmd-parser.sh` / `target-resolver.sh` / `diff-hash.sh` / `text-paths.sh` は pre-push-review core が canonical で、本プラグインはその byte-identical なコピーを保持します。逆に `hooks/scripts/lib/codex-companion-resolver.sh` は本プラグインが canonical で、[cross-model-advisor](#cross-model-advisor) がそのコピーを保持し追従します。

### キーワード

`push` `review` `quality` `codex` `openai` `subagent` `branch-diff` `gate`

---

## pre-merge-cross-review

`gh pr merge` を実行する前に codex review (OpenAI クロスモデルレビュー) の完了を確認するプラグインです。codex-reviewer subagent はレビュー対象の PR 番号と head SHA をローカル記録として repo の git-dir 直下に保存し、merge gate はその記録が PR 番号と現在の head SHA の両方に一致する場合だけ merge を通します (記録が無い・一致しなければ deny)。GitHub には何も書かないため、別マシン・別 clone から merge する場合はそこで再レビューが必要です。SessionStart では、auto mode の classifier に subagent 起動を拒否されないよう「`gh pr merge` の前に cross review を起動する」規律を注入します。個人環境 (ChatGPT Plus の codex CLI) 向けに「push の都度ではなく merge 前に 1 回だけ codex review」を成立させます。push 毎の codex review を要求する [pre-push-codex-review](#pre-push-codex-review) との併用は前提としていません。

PR の変更がテキスト系文書だけの場合は、[pre-push-review](#pre-push-review) と同じ定義の判定 (`hooks/scripts/lib/text-paths.sh`。範囲は PR の base branch との merge-base から head まで) で、ローカル記録を要求せずに merge を通します。codex-reviewer の起動手順は変わらず、wrapper は codex review を実行せずに終わります (codex-reviewer は `Status: skipped` を返します)。判定できない場合は記録を照合します。

詳細な gate 手順・ローカル記録の仕様・テキスト系文書の定義・既知の制約は [plugins/pre-merge-cross-review/README.md](plugins/pre-merge-cross-review/README.md) を参照してください。

### キーワード

`merge` `review` `quality` `codex` `openai` `cross-review` `subagent` `pr-diff` `gate`

---

## update-default-branch

PR がマージされた旨の報告をユーザーから受けた際に、デフォルトブランチを最新化し、追跡先が消えたローカルブランチ (`[gone]`) を片付けるためのプラグインです。

### 機能

#### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| update-default-branch | `/update-default-branch` | デフォルトブランチを `git pull --ff-only` で最新化し、`git fetch --prune` でリモート追跡情報を整理した後、`[gone]` のローカルブランチを検出して確認なしに削除する (リモートが既に削除済みの branch なので安全) |

### キーワード

`git` `pull` `prune` `branch-cleanup` `merge`

---

## natsuume-statusline

Claude Code の `statusLine` 表示 (カレントパス / GitHub リポジトリ / ブランチ / 変更量 / context 使用量 / レートリミット) を提供するプラグインです。`/natsuume-statusline:setup` を実行すると、`~/.claude/settings.json` の `statusLine.command` がこのプラグインの statusline に切り替わります。plugin cache 配下から実行された場合は `~/.claude/natsuume-statusline-entrypoint.sh` という安定 wrapper を経由するため、`/plugin update` 後も再 setup なしで最新版に追従します ([Claude Code bug #52079](https://github.com/anthropics/claude-code/issues/52079) の回避)。現在の不具合: `statusLine.command` では `${CLAUDE_PLUGIN_ROOT}` が展開されない (upstream は not planned で close 済み、2026-09-27 確認)。撤去条件: Claude Code が `statusLine.command` で `${CLAUDE_PLUGIN_ROOT}` を展開するようになること。確認方法: `statusLine.command` に `${CLAUDE_PLUGIN_ROOT}` を含むコマンドを設定し、展開されるかを見る。

### 表示内容

- **1 行目**: パス、GitHub repo (所有 namespace は `repo` に短縮)、branch、staged/modified、未コミット件数 / `clean`
- **2 行目**: モデル名 + reasoning effort (`Fable 5 (high)` 形式。effort 非対応モデル・古い Claude Code では effort が stdin に来ないためモデル名のみ)、context 使用量 (`ctx: (45%) 75.1k/1M` の数値表示。使用率・使用/最大トークン数を併記、バー無し)、5h レートリミット (パーセンテージ・リセット残時間・プログレスバー、色は使用率で変化)。横幅に収まらない場合は ⓪ 使用率の四捨五入整数化 → ① ctx% 削除 → ② バー短縮 → ③ バー削除 の順で段階的に簡略化し、情報を保ったまま縮退
- **3 行目**: 7d レートリミット + モデル別週次枠 (`7d(Fable)` 等。stdin の公式経路 `rate_limits.model_scoped` があればそれを、無ければ OAuth usage API 由来のキャッシュを使用)。縮退の挙動は 2 行目と同じ

### 機能

#### Commands

| コマンド | 説明 |
|---------|------|
| `/natsuume-statusline:setup` | `settings.json` をバックアップし、安定 wrapper を設置したうえで `statusLine.command` をその wrapper (cache 配下実行時) または entrypoint に書き換える |

### キーワード

`statusline` `ui` `git` `ratelimit` `github`

---

## agent-discipline

Claude Code の振る舞い規律 (= agent としての discipline) を配送する system prompt plugin + gh issue/pr 物理層検知です。個人 marketplace の plugin 数肥大化を抑えるため、機能ごとに別 plugin に分けず 1 plugin 内に複数のルール群を集約しています。

常時適用ルールは 3 part (`always-{1,2,3}.md`) に分割して配送します。part 1/3 は `SessionStart` の `inject-always.sh` が、part 2/3・part 3/3 は `UserPromptSubmit` の `inject-rules-part.sh` が session 内で 1 回だけ配送します。各注入要素は 8,000 字以下に収め、以下のレイヤに対応します。

**検知層** は PreToolUse `type:agent` hook で、 `gh (issue|pr) (create|edit)` の body content をセクション 1.1 / 2.1 の禁止表現規範で semantic 検証します。 `--body inline` と `--body-file PATH` の両形式に対応します (`block-commit-lint` plugin が PR body に `--body-file` を強制している repo policy との整合上、 ファイル読み取りが必要なため `type: agent` を採用しています)。 `model` はメインセッションのモデルとは独立に、コストと応答時間を抑えるため明示的に `claude-sonnet-5-5` に pin し、 各 hook の `if: "Bash(gh <cmd>:*)"` filter (公式 plugin `claude-plugins-official/security-guidance` と同じ syntax) で 4 entries (`gh issue create` / `gh issue edit` / `gh pr create` / `gh pr edit`) に分割した hook config 段階の物理 prefilter と組み合わせています。 これにより、全 Bash に発火する agent hook では暗黙 default の model が利用できないときに全 Bash 呼び出しが PreToolUse error になる、という非対称 SPOF を構造的に排除しています。 非該当 Bash 呼び出し (= `ls` / `git status` / `rg` / `gh issue view` 等の大半) では agent subagent がそもそも起動しません。 誘導層 (additionalContext 注入) と検知層 (物理 intercept) で defense-in-depth を構成します。

セクション 1 / 2 は「思考は自由、 成果物への固定化は要承認」 の非対称ルールです。 Claude が設計レベルで複数案 (A 案 / B 案 / C 案) を検討した結果、 ユーザに `AskUserQuestion` で意思決定を委ねず自分で推奨を選んで issue body / PR 説明 / plan / commit に固定化してしまう failure mode を、 名指し禁止表現 (8 つの自己検知トリガー: 推奨マーキング / 独断の正当化 / 比較表で勝者決定 / 暗黙の決め打ち = 粒度差 / 「とりあえず」 系 / 暫定マーク残置 / ユーザ判断の先回り代弁 / 「選択点なし」 即断) + 起票直前 / pick up 時 self-check + 過去 session 独断の遡及検出で塞ぎます。 規律の checkpoint を「思考の中」 ではなく「成果物への書き出しの瞬間」 に置く非対称構造により、 検討段階での比較・推奨思考自体は禁止せず、 issue 駆動開発の前提「issue body = ユーザ承認済み契約書」 のみを守ります。 セクション 5 は `/goal` 等の並列 session フロー向けの claim comment の先着判定 + ラベル削除規律で、 誤着手 / ラベル誤削除への構造的対策です。 during 系は常時適用ルール (part 2/3) として配送するため `permission_mode` に依存せず、 default / acceptEdits などでも届きます。

### 配送されるレイヤ

| レイヤ | 配送経路 | inject / 発火条件 | 内容 |
|---|---|---|---|
| **before 系** | `SessionStart` (`inject-always.sh`、part 1/3: 設計 / 仕様の事前壁打ち) + `UserPromptSubmit` (`inject-rules-part.sh 2`、part 2/3: issue / PR 関連) | 常時 (part 2/3 は session 内初回のプロンプト処理時) | 設計 / 仕様の事前壁打ち + 「思考は自由、 成果物への固定化は要承認」 非対称ルール (1.1) + 自己検知トリガー 8 項目 / 名指し禁止表現、 issue 起票時の `AskUserQuestion` 詳細化 + 起票直前 / pick up 時 self-check + 過去 session 独断の遡及検出 + PR / plan / commit にも同規律を適用 (2.1 / 2.2)、 並列粒度 + sub-issue + `#N` 相互参照 |
| **during 系** | `UserPromptSubmit` (`inject-rules-part.sh 2`、part 2/3) | 常時 (`permission_mode` 非依存、session 内初回のプロンプト処理時) | 実装は自走、 設計 / 仕様の再確認では止まらない (= issue 起票時に決まっているはず)。 ただし issue 未明記の要件発見 / 大きな後戻り判断では止まる |
| **排他系** | `UserPromptSubmit` (`inject-rules-part.sh 3`、part 3/3) | 常時 (`permission_mode` 非依存、session 内初回のプロンプト処理時) | 連続 issue 解決フロー (例: `/goal`) や並列 session 下で同 issue への重複着手を防ぐ。 claim comment の先着判定 (GitHub が付与する `created_at` + 数値 comment id の辞書順) で確保を確定する。 issue 番号か branch 名を挙げた継続の指示 (ユーザのメッセージまたは handoff の文書) がある場合だけ、 claim を経ずに既存の作業 branch で再開する。 branch 名規約 `<prefix>/issue-<N>-<slug>`。 merge による issue close 後の完了時クリーンアップ (ラベル + claim comment の削除) は必須ではなく、行う場合は claim comment の `session=` 値が自分のセッション ID と一致する場合のみ (`session=` を持たない claim comment は自分のものと確認できないため他 session の claim として扱い、削除しない) |
| **検知系 (gh issue/pr body)** | `PreToolUse` (`hooks.json` 内に inline 定義の type:agent hook を 4 entries) | Bash ツール呼び出し時、 個別 hook の `if: "Bash(gh <cmd>:*)"` filter で `gh issue create` / `gh issue edit` / `gh pr create` / `gh pr edit` 該当時のみ agent subagent を起動 (= hook config 段階の物理 prefilter、 非該当 Bash には影響ゼロ) | 誘導層 (before 系 1.1 / 2.1) で禁止された推奨マーキング / 独断の正当化 / 比較表で勝者決定 / 暗黙の決め打ち = 粒度差 / 「とりあえず」 系 / 暫定マーク残置 / ユーザ判断の先回り代弁 / 受入基準への未承認選択埋め込み を、 `--body inline` / `--body-file PATH` の双方から抽出して semantic 判定 → 違反時 `{"ok": false}` で block。 model はメインセッションのモデルとは独立に、コストと応答時間を抑えるため `claude-sonnet-5-5` に pin (narrow scope と組合せて blast radius を narrow に保つ) |
| **作業手順系** | `UserPromptSubmit` (`inject-rules-part.sh 3`、part 3/3) | 常時 (session 内初回のプロンプト処理時) | ユーザへの質問は `AskUserQuestion` で行う、軽微な修正を除き spec-first 2 段階 (Phase A: テスト / 設計骨格 → Phase B: 実装本体) で進める |
| **subagent 向けルール** | `SubagentStart` (`inject-subagent-rules.sh`) | 全 subagent の起動時 | 報告の事実性 / 副作用操作の default-deny / エスカレーション定型 の 3 規律 |
| **暫定ルール** | `SessionStart` + `UserPromptSubmit` (`inject-temporary.sh`) | `hooks/prompts/temporary/*.md` が存在する間 (UserPromptSubmit では未配送分のみ) | Claude Code 側の不具合への一時的な規律。不具合の修正後に md を削除すると配送が止まる |
| **after 系** | `UserPromptSubmit` (`inject-auto.sh`) | `permission_mode == "auto"` 時のみ | 変更が一段落したら commit → push → PR 作成 → (4 条件 hard gate を満たしたら) マージまで自走 |

加えて、 auto mode セッションの `UserPromptSubmit` 初回発火時に cwd の未コミット変更を分類確認する独立 hook (`check-uncommitted-on-session-start.sh`) を併走させます。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `inject-always` | SessionStart | 常時適用ルールの part 1/3 ((1) 設計 / 仕様事前壁打ち + 「思考は自由、 成果物への固定化は要承認」 非対称ルール (1.1) と自己検知トリガー 8 項目 / 名指し禁止表現) を、配送メモと組み合わせて `additionalContext` として注入する。 UserPromptSubmit 側の配送済みマーカーをリセットし、 resume / clear / compact 後も全要素を再配送させる |
| `inject-rules-part` | UserPromptSubmit (`2` / `3` の 2 entries、 session 内 1 回) | 常時適用ルールの part 2/3 ((2) issue 詳細化と body 全埋め込み規約 + 起票直前 / pick up 時 self-check + 過去 session 独断の遡及検出 + PR / plan / commit へも同規律適用 (2.1 / 2.2)、 (3) issue 粒度と sub-issue + `#N` 関係性、 (4) 自律作業中の判断境界) と part 3/3 ((5) 連続 issue 解決時の claim comment の先着判定による排他制御、 (6) AskUserQuestion の必須化、 (7) spec-first 2 段階の開発手順) を個別要素として配送する |
| `inject-temporary` | SessionStart / UserPromptSubmit | `hooks/prompts/temporary/*.md` の暫定ルールを、 SessionStart では全件、 UserPromptSubmit では同 session の未配送分だけ配送する |
| `inject-subagent-rules` | SubagentStart | 全 subagent に `subagent-rules.md` (3 規律) を注入する |
| **(inline) type:agent hook × 4** | PreToolUse (matcher: Bash) | 4本の pinned agent hook が対象4 commandを独立 read-only process で評価し、違反時のみ deny する |
| `inject-auto` | UserPromptSubmit | `permission_mode == "auto"` 時だけ after 系を注入する |
| `check-uncommitted-on-session-start` | UserPromptSubmit (session 内初回のみ) | auto で未コミット変更を4分類する |

### キーワード

`system-prompt` `discipline` `auto` `issue-driven` `askuserquestion` `permission-mode` `hook` `guardrail`

---

## ui-discipline

UI (フロントエンド) 実装時の規律を配送するプラグインです。UI を持つプロジェクトでのみ enable して使います。共通化すべきか / 表示・非表示をどう決めるか / レイアウトが崩れないか、といった UI 実装で繰り返し発生する判断の拠り所を 10 のルールにまとめて配送し、判断の結果が実装ごとに異なることで起きる重複 component や CLS (Cumulative Layout Shift)、a11y 欠落を防ぎます。UI 実装のたびに関わる 2 ルールは常時注入し、特定の作業で必要になる 8 ルールは ui-patterns Skill で提供します。

常時注入層 (`SessionStart` / `SubagentStart`) が 2 ルールの本文と残り 8 ルールの要約を配送し、ui-patterns Skill が 8 ルールの本文と、10 ルールの具体的なコード例・チェックリストを提供する 2 層構成です。`hooks/prompts/ui-rules.md` と subagent 前置きを使います。UI 実装規律は UI を持つプロジェクトでのみ意味を持つため agent-discipline には統合せず、plugin の enable 単位をそのまま適用範囲の単位としています。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `inject-ui-rules` | SessionStart | 2 ルールの本文と残り 8 ルールの要約を `additionalContext` として常時注入する |
| `inject-ui-rules-subagent` | SubagentStart | 前置き注記 + 共通 prompt を連結して注入する |

#### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| ui-patterns | `/ui-patterns` | 8 ルールの本文 (意図・指示・境界) と、10 ルールの具体的なコード例・チェックリストを提供する |

### キーワード

`ui` `frontend` `accessibility` `design-tokens` `layout-shift` `component` `system-prompt` `hook` `skill`

---

## natsuume-writing

テックブログ・技術書・社内技術文書の執筆を支援し、文章作成一般のルールを提供するプラグインです。成果物として書く日本語の文章すべて (チャットでの応答を除く) に適用する文章作成一般のルールを `rules/general-writing.md` に、natsuume の過去執筆物から抽象化した技術文書の執筆ルール (文体コア + 書籍・ブログ・社内技術文書の媒体プロファイル) を `rules/writing-rules.md` に配置します。2 層の要点をまとめた `rules/core-summary.md` を SessionStart で常時注入します。詳細ルールは共有 Skills が同じルールファイルから読みます。

現時点では rules 配置 + SessionStart コア注入 hook + review の記録と push gate の hook + outline skill (章立ての壁打ち + インファイルスケルトン書き込み) + draft skill (スケルトンからのたたき台一括生成 + 未検証事項の TODO 明示) + review skill (文体・構成・技術的/事実の正確さ・表記の 4 観点レビュー。技術文書以外の文章も対象) を提供します。文書ファイルと PR・issue の本文の地の文を書いた・書き換えたときは、完了とする前に review を 1 回実行し、指摘を反映するよう文章作成一般のルールで定めています。branch で追加・変更したテキスト系文書に review の記録が無いと、push gate が `git push` を止めます (記録の付き方と照合の規則は plugin README を参照)。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `inject-core` | SessionStart | `rules/core-summary.md` と `rules/` の絶対パス (`(参照パス)` 行) を `additionalContext` として常時注入する |
| `record-review` | PostToolUse (`Skill`) / UserPromptExpansion | `/natsuume-writing:review` を起動したとき、引数に書かれた既存の文書ファイルのうち作業ディレクトリの work tree の中にあるものの path を、その work tree の git-dir に branch ごとに記録する |
| `block-unreviewed-doc-push` | PreToolUse (`Bash`) | `git push` のとき、branch で追加・変更したテキスト系文書のうち review の記録が無いものがあれば deny し、`/natsuume-writing:review <path...>` を案内する |

#### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| outline | `/natsuume-writing:outline` | 壁打ちで技術記事・技術書の章立て・セクション構成を決め、記事ファイルにインファイルスケルトン (見出し + HTML コメント) を書き込む |
| draft | `/natsuume-writing:draft` | スケルトン付き記事ファイルから、執筆ルールに準拠したたたき台を一括生成する。未検証事項は TODO コメントで明示する |
| review | `/natsuume-writing:review` | 原稿・文書を文体・構成・技術的/事実の正確さ・表記の 4 観点で読み取り専用レビューし、severity 付きの指摘一覧を提示する。技術文書以外の文章は文章作成一般のルールで判定する |

### キーワード

`writing` `tech-blog` `technical-writing` `style-guide` `system-prompt` `hook` `skill`

---

## cross-model-advisor

Anthropic の [Advisor tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/advisor-tool) パターン (実行役のモデルが戦略的な岐路で別の高知能モデルに相談し、plan / course-correction の助言を受け取って続行する構成) を Claude Code に移植し、OpenAI Codex を助言役として利用するプラグインです。本家は Anthropic API のサーバーサイド機能で advisor が Claude モデル限定のため、hook + skill + wrapper script として再構成しています。

相談は Codex (別系統モデルの独立視点) に渡します。Codex は read-only sandbox で、リポジトリを自分で読んで裏取りしたうえで助言を返します (ファイル変更は行いません)。Codex の reasoning effort は `xhigh` 固定です。助言と手元の証拠が衝突したときは、衝突を明示した再相談 (reconcile call) で解消する規律を含みます。設計/仕様の決定はユーザ専権のままで、助言は AskUserQuestion の代替にしません。advisor 相談自体をコード差分の finding 取得へ転用せず、一般の `/codex:review` は review runner、push gate は [pre-push-codex-review](#pre-push-codex-review) が担当します。

Codex review の review cadence (`pre-push-codex-review:codex-reviewer` / `pre-merge-cross-review:codex-reviewer` の成功 review と `cross-model-advisor:codex-review-runner` の成功 review を session ごとに合算し、5 サイクル完了後に main session の Stop と次の review 起動を block する enforcement) は [pre-push-codex-review](#pre-push-codex-review) plugin が担います。cross-model-advisor は checkpoint の実行主体として `cross-model-advisor:codex-advisor-runner` を提供し、元の Goal / 制約、直近 5 サイクルの review 履歴、現在の方針を材料に根本方針・問題設定・設計境界・検証戦略を問い直す助言を返して `Codex-Advisor-Review-Cadence` attestation を発行します。通常の advisor 相談ではカウンターを解除しません。

rescue / review / advisor は `cross-model-advisor:codex-rescue-runner` / `codex-review-runner` / `codex-advisor-runner` の role 固有 runner subagent に閉じ込めます。main session や通常 subagent から companion / wrapper を直接実行すると PreToolUse hook が deny し、Stop hook が対応 runner への reroute、稼働中 runner の completion notification 待ち、1 回だけの retry を要求します。起動 mode は Claude Code が決めるため Agent call では指定せず、runner の report は completion notification (SubagentHandback / SubagentStop) 経由で後続ターンに届きます。

runner は Codex 起動前の companion job 集合を保持します。rescue / advisor は detached task の job ID を追跡し、review は Bash の tracking を失った場合に起動前後の job 集合差分から review job を一意に特定します。いずれも `status` / `result` で terminal output を回収するため、Claude 側の実行追跡が失われても companion の永続 state から復旧できます。候補が 0 件または複数件なら別 job を推測しません。

通常 subagent が相談を必要とする場合、wrapper を直接実行せず self-contained な request を親へ返します。親が advisor runner を起動できるのは、委任指示が cross-model-advisor の使用を明示的に許可した場合だけです (相談は課金・利用枠の消費を伴う呼び出しのため)。

相談規律に加えて rescue の thread 選択規律 (`rule:rescue-thread`) も注入します。`cross-model-advisor:codex-rescue-runner` に rescue を依頼する際、`--resume` / `--fresh` を Claude が自律決定して常に request に含め、thread 選択の質問で自走を止めません (`--resume` は「直前の rescue と同一論点の続き + 対象がセッション内最新の再開可能 task と確実に分かる場合」のみ、それ以外・迷ったら `--fresh`。ユーザのフラグ明示指定が最優先)。runner が request の thread flag に従って Codex task を継続または新規に開始する挙動を前提とします。

Claude Code からの利用には [公式 codex plugin](https://github.com/openai/codex-plugin-cc) (`claude plugin install codex@openai-codex`) と Codex CLI + 認証が必要です。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `inject-advisor-rules` | SessionStart | メインセッション向けの相談・rescue thread・role 固有 runner 規律を `additionalContext` として常時注入する |
| `inject-advisor-rules-subagent` | SubagentStart | 通常 subagent 向けの許可境界と、直接 wrapper ではなく相談 request を親へ返す規律を注入する |
| `manage-codex-runners` | SessionStart (`startup` / `clear`) / SessionEnd / PreToolUse (`Bash`) / PermissionDenied (`Agent` / `Task`) / SubagentStart / PostToolUse (`SubagentHandback`) / SubagentStop / Stop | 直接実行 gate、UID + session-scoped state、bounded retry、stale cleanup を管理する。auto mode で `SubagentHandback` 経由で届く runner report は PostToolUse で footer / attestation を解析して state に記録し、SubagentStop がそれを採用する。PermissionDenied は classifier に拒否された runner 起動を state へ反映し、Stop が同じ起動を要求し続ける loop を残さない。Stop は `background_tasks` と state を突き合わせ、稼働中の runner には completion notification を待つよう通知し、追跡を失った runner だけを block 対象にする。codex-advisor-runner の SubagentStop は review cadence attestation footer 行の欠落も retry 対象にする (cadence の計数・enforcement 自体は [pre-push-codex-review](#pre-push-codex-review) が担う) |

#### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| consult | Claude: `/cross-model-advisor:consult` | self-contained な相談プロンプトを組み立て、`cross-model-advisor:codex-advisor-runner` を起動して助言を回収する |

### キーワード

`codex` `advisor` `second-opinion` `system-prompt` `hook` `skill` `openai`

---

## antigravity-advisor

Antigravity CLI (`agy`) を read-only の助言役 (advisor) として相談するプラグインです。`/antigravity-advisor:consult` Skill が self-contained な相談 request (目的、制約・受入基準、現在の方針、集めた証拠、具体的な問い、期待する回答形式) を組み立て、`antigravity-advisor:antigravity-advisor-runner` subagent (`model: "sonnet"`) を起動します。runner は request を session scratchpad のファイルに書き、wrapper script を foreground で 1 回実行して、助言の本文を report として親セッションへ返します。

wrapper は agy を `--output-format json` で起動し、応答の JSON の `status`・`denied_actions`・`response` を検査します。model は agy の既定を使い、環境変数 `ANTIGRAVITY_ADVISOR_MODEL` が設定されているときだけ `--model` に渡します。read-only は 2 段で守ります。agy はリポジトリの中で起動するとそのリポジトリの `.agents/` の hook・MCP・rules を読み込むため、wrapper は git の work tree の外の空のディレクトリを agy の cwd にし、リポジトリのファイルを絶対パスで読ませます。あわせて `--settings` でセッション限定の権限設定を渡し、ファイルの書き込み・shell の実行・MCP・URL の取得を権限のレベルで拒否します。加えて、cwd が git の work tree 内なら、wrapper が agy の実行前後の `.git` の設定・hook・info、HEAD・ref、working tree の内容を比較し、変化していれば失敗にします。`--mode plan` は権限の境界ではありません。agy の読み取りはローカルのどのファイルにも及び、global の `~/.gemini/config` の設定は効きます。

いつ相談するかは、SessionStart hook がメインセッションに注入する規律で指示します。相談を検討する岐路は、実質的な作業の前・完了を宣言する前・行き詰まったとき・方針転換を検討するときの 4 つです。規律に従った相談はユーザーへの確認なしに起き、request の本文と agy が読んだファイルの内容が model の提供元に送られます。subagent には SubagentStart hook が簡約した規律を注入します。subagent は、委任指示が antigravity-advisor の使用を明示的に許可した場合だけ、相談 request を組み立てて親へ返します。agy・wrapper・runner は自分では起動しません。

助言はフラットに扱い、採否と理由を明示します。コード差分の finding を得る用途には使わず、設計・仕様の決定はユーザーの専権事項のままです。相談に失敗した場合は相談なしで作業を続け、理由を作業報告に含めます。wrapper の終了コードの契約と read-only の保証の範囲は [plugins/antigravity-advisor/README.md](plugins/antigravity-advisor/README.md) を参照してください。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `inject-antigravity-rules` | SessionStart | メインセッション向けの相談のタイミング・助言の扱い・境界・runner の起動の規律を `additionalContext` として注入する |
| `inject-antigravity-rules-subagent` | SubagentStart | 全 subagent に、使用許可の条件と、相談 request を親へ返す規律を注入する |
| `block-bg-antigravity-advisor-wrapper` | PreToolUse (`Bash`) | `antigravity-advisor-runner` 以外からの wrapper の起動と、background・pipeline での起動を deny する |

#### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| consult | `/antigravity-advisor:consult` | self-contained な相談 request を組み立て、`antigravity-advisor:antigravity-advisor-runner` を起動して助言を受け取る |

#### Agents

| Agent 名 | 説明 |
|---------|------|
| `antigravity-advisor-runner` | 相談 request を session scratchpad のファイルに書き、`scripts/run-antigravity-advisor.sh` を foreground で 1 回実行して、成功時は助言の本文を、失敗時は終了コードと失敗の分類を report として返す。tools は `Bash, Write, Read`、model は `sonnet` に固定する |

### 依存

Antigravity CLI (`agy`) とログイン、`jq` (必須)、`git` (working tree の変化の検知に使う)

### キーワード

`antigravity` `agy` `advisor` `second-opinion` `hook` `skill` `gemini`

---

## pre-merge-antigravity-review

merge 前に、current branch の PR の差分を Antigravity CLI (`agy`) で read-only でレビューするプラグインです。親セッションは `pre-merge-antigravity-review:antigravity-reviewer` subagent (`model: "sonnet"`) を固定の起動 prompt で起動します。runner は wrapper script を foreground で 1 回実行し、agy の回答を parent-safe な report (`Status: pass` / `findings` / `skipped` / `execution-failed`) に正規化して親セッションへ返します。

レビューを終えると、PR 番号と head SHA をローカル記録として repo の git-dir 直下に保存します。merge gate は、その記録が PR 番号と現在の head SHA の両方に一致する場合だけ `gh pr merge` を通します。[pre-merge-cross-review](#pre-merge-cross-review) と同時に入れた場合、2 つの gate は独立に判定するため、merge には両方のレビューが必要です。PR の変更がテキスト系文書だけの場合は、pre-merge-cross-review と同じ文書の定義でレビューを省き、記録も求めません。agy が使えない間は merge が止まったままになります。

wrapper は gh で current branch の PR を解決し、PR の base commit と HEAD の merge-base から HEAD までの差分をファイルに書いて agy に読ませます。PR の base commit がローカルの `refs/remotes/origin/<base>` に含まれないときは、base branch を 1 度だけ fetch して判定し直します。ローカルの HEAD が PR の head と違う場合、working tree に未コミットの変更か未追跡のファイルがある場合、差分が空の場合はレビューしません。agy は git の work tree の外のディレクトリで起動し、`--settings` でセッション限定の権限設定を渡して、ファイルの書き込み・shell の実行・MCP・URL の取得と `$HOME` の下の認証情報の置き場所の読み取りを拒否します。あわせて、agy の実行前後の `.git` の設定・hook・info、HEAD の branch とその commit、working tree の内容を比べ、変化していれば失敗にします。model は agy の既定を使い、環境変数 `ANTIGRAVITY_REVIEW_MODEL` が設定されているときだけ `--model` に渡します。

merge gate の手順、記録の仕様、wrapper の終了コードの契約、read-only の保証の範囲は [plugins/pre-merge-antigravity-review/README.md](plugins/pre-merge-antigravity-review/README.md) を参照してください。

### 機能

#### Hooks

| フック名 | イベント | 説明 |
|---------|---------|------|
| `inject-merge-order-rules` | SessionStart | `gh pr merge` を試す前に antigravity-reviewer を起動する手順を `additionalContext` として注入する |
| `block-pre-merge` | PreToolUse (`Bash`) | 現在の head SHA のレビューの記録が無い `gh pr merge` を deny する。判定できない場合も deny する |
| `block-bg-antigravity-wrapper` | PreToolUse (`Bash`) | antigravity-reviewer 以外からの wrapper の起動と、background・pipeline での起動を deny する |
| `auto-mark` | SubagentStart / PostToolUse (`SubagentHandback`) / SubagentStop / PostToolUseFailure | report の Status と HEAD を検証し、wrapper が書いた仮の記録を正式な記録に昇格する |

#### Agents

| Agent 名 | 説明 |
|---------|------|
| `antigravity-reviewer` | `scripts/run-pre-merge-antigravity-review.sh` を foreground で 1 回実行し、成功時は agy の回答を正規化した finding の一覧を、失敗時は終了コードと失敗の分類を report として返す。tools は `Bash, Read`、model は `sonnet` に固定する |

### 依存

Antigravity CLI (`agy`) とログイン、`jq`、認証済みの `gh`、`git` 2.31 以降 (いずれも必須)

### キーワード

`antigravity` `agy` `review` `pre-merge` `gate` `hook` `gemini`

---

## rate-limit

Claude (エージェント自身) が、セッション内でサブスクリプションの usage limit (5 時間セッション枠・週次枠の使用率と reset 時刻) をユーザ操作なしで取得できる `/rate-limit:status` Skill を提供します。加えて、codex (OpenAI) の rate limit (週次枠使用率・reset 時刻・plan 種別) を `codex app-server` RPC 経由で取得する `/rate-limit:codex-status` Skill も提供します。

取得経路は①→②の順でフォールバックします。① は Claude Code の statusLine に渡される公式データ (`rate_limits` フィールド) を wrapper がキャッシュに保存したもので、60 秒以内ならこちらを優先します。② は `GET https://api.anthropic.com/api/oauth/usage` (OAuth token 認証) を都度呼び出す経路で、① が古い・存在しない場合のみ使われます。② は **非公式・undocumented** な API で、関連 issue (anthropics/claude-code#31021, #31637) は Anthropic 自身により invalid / not planned としてクローズされており、予告なく動作しなくなる可能性があります。

`/rate-limit:setup` を実行すると、statusline の出力を横取りしてキャッシュへ書き出す安定 launcher (`~/.claude/rate-limit-statusline-launcher.sh`) を設置し、既存の `statusLine.command` (natsuume-statusline 等) をこの launcher で包みます (既存 statusline の表示は変化しません)。**setup は必須ではなく**、未 setup でも経路② 単独で `/rate-limit:status` は動作します。

経路② は `~/.claude/.credentials.json` (macOS では Keychain) の OAuth access token を読み取りますが、送信先は `https://api.anthropic.com` のみに固定しており、token をログ・stderr・プロセス一覧・一時ファイルに露出させない実装です。macOS の Keychain 分岐は開発環境 (Linux/WSL2) では実機未検証です。

### 機能

#### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| status | `/rate-limit:status` | `scripts/fetch-rate-limit.sh` を実行し、5h/週次の使用率と reset 時刻を報告する |
| codex-status | `/rate-limit:codex-status` | `scripts/codex-rate-limit.sh` を実行し、codex app-server RPC で codex の rate limit (週次枠使用率・reset 時刻・plan 種別) を報告する。`--max-used-percent <N>` で閾値判定 (exit 0/1/2) |

#### Commands

| コマンド | 説明 |
|---------|------|
| `/rate-limit:setup` | statusline キャッシュ連携 (安定 launcher) を `~/.claude/settings.json` に登録する |

### 依存

`jq` (必須)、`curl` と `claude` CLI (経路② のみ)、`codex` CLI (`/rate-limit:codex-status` のみ)

### キーワード

`rate-limit` `usage-limit` `statusline` `oauth` `skill` `codex`

---

## antigravity-rate-limit

Antigravity CLI (`agy`) の利用枠 (モデルのグループごとの週次枠・5 時間枠の残り割合と reset 時刻) を取得する `/antigravity-rate-limit:status` Skill を提供するプラグインです。`agy -p "/usage" --output-format json --print-timeout 60s` を 1 回実行し、応答を検証・正規化した JSON を返します。print mode の `/usage` は agy 同梱の changelog に記載された機能で、agent turn を始めず quota を消費しません (agy 1.1.11 以上)。`--max-used-percent <N>` を付けると、使用率が N% を超えた枠の有無を exit code (0 = 超過なし / 1 = 取得失敗 / 2 = 超過) で返します。

枠はモデル単位ではなくグループ単位です。agy は実行のたびにログの作成・期限切れの OAuth token の refresh・auto-update の起動を行います (agy 自身の挙動)。`GEMINI_API_KEY` で接続している agy では取得できません。macOS では実測していません。

### 機能

#### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| status | `/antigravity-rate-limit:status` | `scripts/antigravity-rate-limit.sh` を実行し、グループごと・窓ごとの残り割合と reset 時刻を報告する。`--max-used-percent <N>` で閾値判定 (exit 0/1/2) |

### 依存

`agy` 1.1.11 以上 (ログイン済み)、`jq` (必須)

### キーワード

`antigravity` `agy` `rate-limit` `usage-limit` `quota` `skill`

---

## session-handoff

会話の圧縮や `/clear` を挟んでも作業を引き継げるように、作業中の Claude に handoff ドキュメントを書かせ、圧縮後の会話や次のセッションに自動で注入するプラグインです。handoff を作成するタイミングは `handoff_timing` で選びます。

- `pre-compact` (既定): 自動圧縮を最大 3 回延期して handoff を書かせ、圧縮後の同じ会話に注入します。context の残量が少ないとき、放置中の圧縮、手動の `/compact`、subagent の圧縮は延期しません。auto compact が有効で、Claude Code が v2.1.345 以降であることが前提です。
- `threshold`: context 使用率が閾値 (既定 75%) を超えたら、handoff の作成と `/clear` の案内を 1 セッション 1 回促します。

どちらの方式でも、作成から 24 時間以内の未消費の handoff は、`/clear` 後または起動直後のセッションに **at-most-once** で注入されます (30 日を超えたファイルは削除します)。

`threshold` で使う検知 hook の context 使用率は自プラグインでは取得できず、natsuume-statusline (v0.6.0+) が書き出すキャッシュ (`${TMPDIR:-/tmp}/natsuume-context-cache-<uid>/<session_id>.json`) に依存します。natsuume-statusline を使わない場合は、`/session-handoff:setup` で cache 専用の安定 launcher を登録できます。setup skill は既存の statusline 設定を分類し (natsuume-statusline 導入済み / 自 launcher 導入済み / 他 statusline / 未設定)、他の statusline を包む前には 1 段の連鎖検査 (自 launcher への平文参照、または `INNER_COMMAND_B64` 等の既知形式 base64 代入行を decode した中身への参照を検出) を行って二重ラップ・循環を防ぎます。連鎖検査をすり抜けた循環構成に対しては、launcher 自身が実行時の env 再帰ガードで無限再帰を切断します (rate-limit と同型の launcher パターン)。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `gate-precompact-handoff` | PreCompact (`auto`) | handoff が未作成なら自動圧縮を延期する (pre-compact 方式) |
| `request-precompact-handoff` | PostToolUse / PostToolUseFailure (`*`) | 圧縮が延期された後、handoff の作成を指示する (pre-compact 方式) |
| `inject-compact-handoff` | SessionStart (`compact`) | 圧縮後の同じ session に handoff を注入する (pre-compact 方式) |
| `forget-window-size` | PostModelSwitch (`*`) / SessionStart (`resume`) | model の切り替え時と session の再開時に、記録済みの window の大きさを消す (pre-compact 方式) |
| `detect-context-threshold` | PostToolUse / PostToolUseFailure (`*`) | threshold 方式で、context 使用率が閾値を超えたことを検知し、handoff 作成指示を注入する (1 セッション 1 回) |
| `inject-pending-handoff` | SessionStart (`clear\|startup`) | 直近の pending を自動注入する (at-most-once) |

#### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| setup | `/session-handoff:setup` | context 使用率キャッシュの producer (natsuume-statusline または安定 launcher) を構成する |

### 設定

| 項目 | 意味 | 既定値 |
|---|---|---|
| `handoff_timing` | handoff を作成するタイミング (`pre-compact` または `threshold`) | `pre-compact` |
| `threshold` | `threshold` 方式で handoff 作成を促す context 使用率 (%)。1〜99 の数値 (小数可) | `75` |

`/config` パネル、または `~/.claude/settings.json` の `pluginConfigs["session-handoff@natsuume-plugins"].options` で変更します (project の settings.json では設定できません)。

### スコープ外

Stop hook による handoff 作成の強制、threshold 方式での transcript のパースによる使用率算出と同一セッション内の再警告は行いません。

### キーワード

`session-handoff` `context-window` `handoff` `auto-compact` `session-start` `statusline` `cache` `hook` `skill`

---

## repo-analytics

GitHub の issue/PR タイムラインから AI タスクのリードタイム (着手→PR ready) を分析するプラグインです。`gh` CLI で取得した issue/PR のラベル・コメント・close/reopen イベントから着手時刻・PR ready 時刻・merge 時刻を推定し、まだ着手中・未マージのタスクを打ち切り (censoring) として扱う、PR サイズ (追加+削除行数) を帯分けして交絡を統制する、といった処理を経て、週次推移・区間統計・イベント年表を含む Artifact レポートとターミナルサマリを生成します。

Skill `leadtime` は `/repo-analytics:leadtime` で呼び出します。対象は省略時カレントの git リポジトリ、ディレクトリパス指定で配下リポジトリの再帰探索、`owner/repo` のカンマ区切りリストのいずれかを受け付け、`since=YYYY-MM-DD` で集計開始日を絞り込めます。副作用は `gh` CLI の read-only query のみで、中間ファイルはプロジェクト内に作成せずセッションの scratchpad にのみ保存します。

### 機能

#### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| leadtime | `/repo-analytics:leadtime` | GitHub issue/PR のタイムラインを収集し、生存バイアス・サイズ交絡を統制したリードタイム推移レポート (Artifact) とターミナルサマリを生成する |

### キーワード

`analytics` `leadtime` `github` `metrics` `report`

---

## enforce-japanese-response

settings の `language` が日本語なのに Claude のメッセージが英語で書かれた場合に、それを検知して Claude に日本語で書き直させるプラグインです。turn 末尾の応答は Stop hook で、tool 呼び出しの合間に表示されるメッセージは MessageDisplay hook と PostToolBatch hook の組で検知します。コード・インライン code・URL を除いた本文で英字が 40 字以上あり、ひらがな・カタカナ・漢字の割合が 5% 未満のメッセージを英語と判定します。ユーザが英語での出力を明示的に求めていた場合は書き直さないよう指示します (turn 末尾の応答では、その旨を日本語 1 文で添えるよう指示します)。subagent のメッセージは対象外です。

判定基準・block しない条件・目標言語の決め方・状態ディレクトリー・既知の制約は [plugins/enforce-japanese-response/README.md](plugins/enforce-japanese-response/README.md) を参照してください。

### 機能

#### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `enforce-japanese-response` | Stop | 直前の応答 (`last_assistant_message`) が英語なら `decision: block` を返し、日本語での書き直しを指示する |
| `record-english-message` | MessageDisplay | 表示されたメッセージが英語なら、書き直し指示待ちの印を状態ディレクトリーに残す (表示は変えない) |
| `request-japanese-rewrite` | PostToolBatch | 書き直し指示待ちの印があれば、`additionalContext` で直前のメッセージの日本語での書き直しを指示する |

### キーワード

`language` `japanese` `response` `stop` `hook`

---

## Contributing

このリポジトリは Claude Code 単一の plugin marketplace です。共有 metadata の定義元は `.claude-plugin/marketplace.json` と各 `plugins/<plugin>/.claude-plugin/plugin.json` で、plugin 一覧・version は両ファイルと本 README の一覧テーブル、各 `plugins/<plugin>/README.md` の `## バージョン` の 4 箇所で常に一致させます。

```bash
python3 scripts/check_plugin_versions.py <base_revision>
python3 -m unittest discover -s tests -p 'test_*.py'
```

`check_plugin_versions.py` は CI (PR / master push) で、変更 plugin の version bump 漏れ、4 箇所の表示不一致、marketplace と `plugins/` ディレクトリの集合不一致を検査します。plugin 配下 (hooks / commands / agents / skills / scripts / lib 等、および `README.md`) を変更したら version を bump してください (bump 幅は `.claude/CLAUDE.md` の semver 規約に従います)。`master` への merge が marketplace の配布更新になるため、write 権限を持つ release bot は使用しません。
