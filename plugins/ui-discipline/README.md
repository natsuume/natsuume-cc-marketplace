# ui-discipline プラグイン

UI (フロントエンド) 実装時の規律を配送するプラグインです。UI を持つプロジェクトでのみ enable して使います。

## バージョン

v0.7.0

## 概要

UI 実装では「共通化すべきか」「表示/非表示をどう決めるか」「レイアウトが崩れないか」といった判断が実装のたびに必要になり、その結論が実装ごとに異なると、重複 component の乱立や CLS (Cumulative Layout Shift)、a11y 欠落として表面化します。本プラグインはこれらの判断の拠り所を 10 のルールにまとめて配送し、実装ごとの結論を揃えます。UI 実装のたびに関わる 2 ルールは常時注入し、特定の作業で必要になる 8 ルールは ui-patterns skill で提供します。

配送は次の構成です:

| 層 | 配送経路 | 内容 |
|---|---|---|
| メインセッション | `SessionStart` (`inject-ui-rules.sh`) | `hooks/prompts/ui-rules.md` (2 ルールの本文と、残り 8 ルールの rule ID・要約) を `additionalContext` として注入 |
| subagent | `SubagentStart` (`inject-ui-rules-subagent.sh`) | 同一の `ui-rules.md` に `ui-rules-subagent-preamble.md` を連結して注入。UI を実装しない agent は除外する (Claude Code 2.0.43+) |
| ui-patterns Skill | `skills/ui-patterns/SKILL.md` | 8 ルールの本文 (意図・指示・境界) と、10 ルールのコード例・チェックリストを提供 |

常時注入層は 2 ルールの「意図・指示・境界」と、残り 8 ルールの rule ID・1 行の要約だけを伝えます。8 ルールの本文と、10 ルールのコード例・チェックリストは ui-patterns skill が提供するため、常時消費されるトークン量を抑えられます。prompt ファイル先頭の保守者向け HTML コメントは、注入時に除きます (`hooks/scripts/lib/prompt-body.sh`)。

## インストール

UI のある project でだけ有効にします。marketplace を追加し、UI のある project のディレクトリで project scope にインストールします。

```bash
claude plugin marketplace add natsuume/natsuume-cc-marketplace
claude plugin install ui-discipline@natsuume-plugins --scope project
```

project scope のインストールは、その project の `.claude/settings.json` の `enabledPlugins` に次の設定を書きます。手で書く場合も同じ形です。この設定をコミットすると、その project で作業する全員に有効になります。

```json
{
  "enabledPlugins": {
    "ui-discipline@natsuume-plugins": true
  }
}
```

user settings (`~/.claude/settings.json`) で有効にすると (`--scope` を省いた `claude plugin install` は user scope にインストールします)、UI の無い project を含むすべての project のセッションと subagent に UI 実装規律が注入されます。UI の無い project で注入を止めるには、user scope の有効化を外してください。

本プラグインは Claude Code 専用で、Codex marketplace では配布していません。

## 常時注入する 2 ルール

`hooks/prompts/ui-rules.md` が常時注入するルールの rule ID の一覧です。UI 実装のたびに関わるルールで、本文 (意図・指示・境界) を注入します (rule ID は `<!-- rule:<id> -->` コメントとしてファイル内に埋め込まれています)。

| rule ID | 説明 |
|---|---|
| `visibility-taxonomy` | 表示/非表示・disabled の決定表。状況ごとに表示したまま disabled / 常時有効 + エラー提示 / 非表示、を使い分ける |
| `layout-stability` | レイアウト安定 (CLS 対策)。寸法の事前予約とテキストの吸収でレイアウトジャンプを防ぐ |

## ui-patterns skill が提供する 8 ルール

`skills/ui-patterns/SKILL.md` が本文 (意図・指示・境界) とコード例を提供するルールの rule ID の一覧です。SKILL.md では各ルールの節の見出しに `rule:<id>` を書いています。`ui-rules.md` の末尾には、この 8 ルールの rule ID と 1 行の要約を並べ、該当する作業で ui-patterns skill を呼び出すよう書いています。

| rule ID | 説明 |
|---|---|
| `component-layers` | 層別の共通化基準。design token / primitive / pattern shell は共通化必須、domain component は rule of three |
| `composition` | 共通 component の実装様式。composition (children / slots) を既定とし、variant は enum prop までに留める |
| `component-search` | 実装前の既存探索。新規 component を作る前に既存 component インベントリを探索し重複作成を防ぐ |
| `design-tokens` | token 経由のスタイル指定。色・余白・タイポグラフィ等をハードコードせず theme / design token 経由で指定する |
| `a11y-basics` | アクセシビリティ基本則。キーボード操作完結・focus trap・コントラスト確保・色のみに頼らない状態表現 |
| `async-states` | 非同期状態の網羅。データ取得を伴う UI は loading / empty / error の 3 状態を必ず設計する |
| `robustness` | フォントサイズ・ビューポート頑健性。rem 基準・固定高さ回避・100vh 決め打ち回避でブラウザ拡大や画面分割に耐える |
| `visual-direction` | 視覚方向の明示的選択。オープンエンドな視覚デザインでは実装前に 3〜4 案を提案してユーザの選択を得る。選ばれた 1 方向のみを実装し、既存デザインシステムや theme があればそれに従う |

## 機能一覧

### Hooks

| Hook 名 | イベント | 説明 |
|---|---|---|
| `inject-ui-rules` | SessionStart | `hooks/prompts/ui-rules.md` の本文 (先頭の保守者向けコメントを除く) を `additionalContext` として常時注入する。モデル判定・permission_mode 判定等の条件分岐は持たない |
| `inject-ui-rules-subagent` | SubagentStart | 同一の `ui-rules.md` に subagent 向け前置き注記 (`ui-rules-subagent-preamble.md`) を連結して subagent 起動時に注入する。hook 入力の `agent_type` が除外リストにある場合は注入しない。注記中の ui-patterns SKILL.md への参照は注入時に絶対パスへ解決する。Claude Code 2.0.43 以降で有効 |

### Skills

| スキル名 | コマンド | 説明 |
|---|---|---|
| `ui-patterns` | `/ui-patterns` | 8 ルールの本文 (意図・指示・境界) と、10 ルールの具体的なコード例・チェックリスト集を提供する。共通 component の新設・API 設計、スタイル値の指定、新規の視覚デザイン、UI component / 画面 / ダイアログ・フォーム・一覧の実装や修正時にトリガーされる |

## 設計上の選択

### なぜ agent-discipline に統合せず独立 plugin としたか

UI 実装規律は UI を持つプロジェクトでのみ意味を持ち、バックエンドや CLI 中心のプロジェクトでは不要です。agent-discipline のような「全プロジェクト共通で有用な規律」とは適用範囲の性質が異なるため統合せず、plugin の enable/disable 単位をそのまま適用範囲の単位とする独立 plugin としています。

### なぜ 2 ルールだけを常時注入するか

visibility-taxonomy・layout-stability の 2 ルールは、UI 実装のたびに関わるため常時注入します。残りの 8 ルールは ui-patterns skill に置いています。これらは、共通 component の新設時やダイアログの実装時など特定の作業でだけ必要になるか、現行モデル・frontend-design plugin・公式ガイドが既に扱っている内容です。

### なぜモデル別 prompt 分岐を持たないか

モデルに依らない 1 prompt を使います。ui-discipline の 10 ルールはコンポーネント層別の共通化基準や表示/非表示の決定表など、モデルに依存しない UI 実装上の判断基準そのものです。

### なぜ SubagentStart でも注入するか

UI の実装は、メインセッションだけでなく subagent が行うこともあります。SessionStart の注入はメインセッションにしか届かないため、SubagentStart でも同じ規律を注入し、UI を実装する subagent に規律が届くようにします。メインセッションが委任指示に規律を書き写さなくても、subagent は規律を受け取ります。

### なぜ一部の agent を SubagentStart の注入から除外するか

UI 実装規律は UI を実装する agent にだけ意味があります。レビュー・外部モデルの実行・読み取り専用の調査・設定変更を担う agent は UI を実装しないため、注入しても規律は使われず、context を消費するだけです。`inject-ui-rules-subagent.sh` は、hook 入力の `agent_type` が次の除外リストと完全一致 (大文字・小文字を区別する) するとき、何も出力せずに終了します。

| agent_type | 定義元 |
|---|---|
| `pre-push-review:code-reviewer` | pre-push-review plugin |
| `pre-push-review:security-reviewer` | pre-push-review plugin |
| `pre-push-codex-review:codex-reviewer` | pre-push-codex-review plugin |
| `pre-merge-cross-review:codex-reviewer` | pre-merge-cross-review plugin |
| `cross-model-advisor:codex-advisor-runner` | cross-model-advisor plugin |
| `cross-model-advisor:codex-rescue-runner` | cross-model-advisor plugin |
| `cross-model-advisor:codex-review-runner` | cross-model-advisor plugin |
| `antigravity-advisor:antigravity-advisor-runner` | antigravity-advisor plugin |
| `pre-merge-antigravity-review:antigravity-reviewer` | pre-merge-antigravity-review plugin |
| `Explore` | Claude Code 組み込み |
| `claude-code-guide` | Claude Code 組み込み |
| `statusline-setup` | Claude Code 組み込み |

除外リストは `inject-ui-rules-subagent.sh` の `is_excluded_agent_type` の 1 箇所で定義しています。除外リストに無い agent (general-purpose、Plan、他の plugin の agent など) には注入します。`agent_type` が無い・空の入力と、JSON として読めない入力では、除外を判定できないため注入します。

### なぜ subagent 専用テンプレートを複製しないか

ui-discipline の 10 ルールはモデル・実行主体に依存しない判断基準であり、subagent との差分は rule:visual-direction のエスカレーション化だけです。全文コピーによる silent drift を避けるため、単一ソース (`ui-rules.md`) + 前置き注記 (`ui-rules-subagent-preamble.md`) の連結方式を採っています。

前置き注記・本体・ui-patterns SKILL.md のいずれかが欠けた場合は全体を注入しません。前置き注記を欠いたまま注入すると、subagent が ui-patterns skill の rule:visual-direction を読んだときに、実行できない「ユーザの選択を得る」指示が読み替えなしに残るためです (部分注入の禁止)。

### なぜ inject script が fail-open か

`inject-ui-rules.sh` / `inject-ui-rules-subagent.sh` は、prompt ファイルが読めない場合に何も出力せず exit 0 で終了します。規律の注入は agent の自発的な遵守を促す誘導層であり、強制力を持つ deny 系の hook とは性質が異なります。誘導層の欠落によってセッション自体を壊す価値はないため、fail-open を採用しています。

## ディレクトリ構成

```
ui-discipline/
├── .claude-plugin/
│   └── plugin.json
├── hooks/
│   ├── hooks.json
│   ├── prompts/
│   │   ├── ui-rules.md
│   │   └── ui-rules-subagent-preamble.md
│   └── scripts/
│       ├── inject-ui-rules.sh
│       ├── inject-ui-rules-subagent.sh
│       └── lib/
│           └── prompt-body.sh
├── skills/
│   └── ui-patterns/
│       └── SKILL.md
└── README.md
```

## 必要な実行環境

- POSIX `sh`
- `jq`

## 関連プラグイン

- [agent-discipline](../agent-discipline/) — Claude Code の振る舞い規律を全プロジェクト共通で配送する system prompt plugin。ui-discipline は UI プロジェクト限定の規律のみを別 plugin として分離配送する

## 関連情報

- [Claude Code Hooks ドキュメント](https://code.claude.com/docs/en/hooks)
- [Claude Code Skills ドキュメント](https://code.claude.com/docs/en/skills)
