# session-handoff プラグイン

会話の圧縮や `/clear` を挟んでも作業を引き継げるように、作業中の Claude に handoff ドキュメントを
書かせ、圧縮後の会話や次のセッションに自動で注入します。

## バージョン

v2.0.0

## 機能概要

handoff を作成するタイミングは、設定項目 `handoff_timing` で 2 つの方式から選びます。

| `handoff_timing` | 作成のきっかけ | 引き継ぎ先 | 前提 |
|---|---|---|---|
| `pre-compact` (既定) | 自動圧縮の直前 | 圧縮後の同じ会話 | auto compact が有効で、Claude Code が v2.1.345 以降であること |
| `threshold` | context 使用率が閾値 (既定 75%) を超えたとき | `/clear` 後または新しく起動したセッション | context 使用率キャッシュが書き出されていること ([後述](#producer-依存-context-使用率キャッシュ)) |

本プラグインの読み込みには Claude Code v2.1.271 以降が必要です。

auto compact を無効にしている場合、`pre-compact` では handoff が作成されません。`threshold` を
選んでください。

どちらの方式でも、作成から 24 時間以内の未消費の handoff は、`/clear` 後または新しく起動した
セッションに注入されます。

## hook の動作と境界

### pre-compact 方式の hook

PreCompact hook は圧縮を止められますが、会話中の Claude に指示を渡せません。そのため、次の hook が session ごとの
状態を共有し、順に動作します。

1. **延期 (`gate-precompact-handoff.sh`, PreCompact `auto`)**: handoff が未作成なら自動圧縮を延期する。
   会話は圧縮されないまま続く
2. **指示 (`request-precompact-handoff.sh`, PostToolUse / PostToolUseFailure `*`)**: 圧縮が延期された
   後の最初のツール実行で、handoff の作成を指示する
3. **通過**: 次に自動圧縮が起動したとき、handoff が書かれていれば延期しない
4. **注入 (`inject-compact-handoff.sh`, SessionStart `compact`)**: 同じ session の handoff を圧縮後の
   会話に注入し、ファイルを `consumed-` に改名する。最終更新から 24 時間を過ぎた handoff は注入しない。
   次の圧縮では新しい handoff を書かせる

次の場合は圧縮を延期しません。

- **1 回の圧縮につき既に 3 回延期した**: Claude が指示に従わない場合に、延期を繰り返さないため。
  このとき handoff は注入されない
- **context の残量が 25,000 トークン未満、または見積もれない**: 圧縮を遅らせて上限に達すると、
  リクエスト自体が失敗するため。window の大きさは PostToolUse の入力 (Claude Code v2.1.345 以降) から、
  使用量は transcript の末尾にある直近の応答の usage と、その後のツール結果や添付の量から求める。
  model を切り替えた後と session を再開した後は、次のツール実行で window の大きさが分かるまで見積もれない
- **transcript が 5 分を超えて更新されていない**: 放置中の会話の圧縮 (idle compaction) では Claude が
  動いておらず、延期しても handoff が書かれないため
- **手動の `/compact`、subagent の圧縮、git リポジトリ外のセッション**

最初に延期してから圧縮されないまま 30 分を過ぎた場合は、次の自動圧縮の前に handoff を書き直させ、
延期の回数も数え直します。

handoff の保存先は `<git-dir>/session-handoff/` です。`.git/` 配下は Claude Code の保護対象の
ため、`default` / `acceptEdits` の permission mode では書き込みに許可の確認が出て、`dontAsk` では拒否
されます。`auto` では classifier が許可するかどうかを決めます。書き込めなかった場合は、3 回延期した
後に handoff なしで圧縮されます。

auto-compact window を model の上限と同じ大きさ (1M の model で 1M) にすると、圧縮が起動した時点の
残量は約 33,000 トークンしかなく、handoff を書く前に残量の下限を下回って圧縮されることがあります。
`/autocompact` で window を上限より小さくすると、この状況を避けられます。

要約を裏で先に作る機能 (`precomputeCompactionEnabled`) が働いたときに PreCompact hook がいつ
発火するかは、未検証です。

### 検知 hook (PostToolUse / PostToolUseFailure, matcher `*`)

`handoff_timing` が `threshold` のときだけ動作します。

- **成功したツール実行も失敗したツール実行も検知対象**: ツールが 0 で終了した実行は
  PostToolUse、非 0 で終了した実行は PostToolUseFailure に配信される。どちらでも context
  使用率は増えているため両方の event を配送し、判定は event に依らず同じにする
  (`tool_response` は参照しない)。出力の `hookSpecificOutput.hookEventName` は入力の
  `hook_event_name` をそのまま返す
- 対象は cwd が git リポジトリのセッションのみ (非 git プロジェクトでは検知しない)
- context 使用率は natsuume-statusline (後述) が書き出すキャッシュファイルから読む
- **古いキャッシュでは検知しない**: キャッシュの `updated_at` (欠落時はファイル mtime) が
  600 秒より古い場合、producer 停止中とみなして検知しない (statusline が構成解除された後に
  残った古い値での誤通知・検知抑止を防ぐ)
- **1 セッション 1 回**: 一度通知したセッションでは再通知しない (marker による排他)
- **marker の意味は「通知を発行済み」であり「handoff が保存済み」ではない**: 通知後に
  Claude が実際に handoff ファイルを書く前にセッションが終了しても、次回以降のそのセッションで
  再通知はされない (割り切り。marker はあくまで「注入した」ことの記録であり、Claude が実際に
  指示に従ったかどうかまでは追跡しない)
- marker の claim は `mkdir` による atomic 操作で行うため、並列なツール実行があっても通知は
  1 回しか発行されない

### 注入 hook (SessionStart, matcher `clear|startup`)

- `clear` / `startup` で既存 pending 全般を対象にする
- pre-compact 方式で圧縮を待っている session の handoff は、書かれてから 5 分間は対象にしない
  (別の session が先に受け取ることを防ぐ)。handoff を書いた session 自身を、圧縮される前にこの
  5 分以内で `/clear` した場合も注入されない
- 走査対象は `<git-dir>/session-handoff/` 配下の `pending-*.md` (mtime 24 時間以内のもの)。
  30 日を超えたファイルは best-effort で削除する
- **at-most-once**: 複数セッションが同時に起動しても、rename (`pending-` → `consumed-`)
  の atomic 性により同じ handoff が 2 重に注入されることはない。ただし、claim (rename) の
  直後・出力の直前にプロセスが異常終了した場合、その handoff は「消費済み」のまま失われる
  (再送しない割り切り)
- **staleness**: 24 時間を超えた pending は注入しない (作成から時間が経ちすぎた handoff を
  無条件に新セッションへ流し込まない)。24 時間以内に複数の pending がある場合、最新の 1 件のみを
  本文注入し、残りはパスの列挙に留める
- **注入文字数の上限**: 注入する文 (前置き文 + handoff 本文 + 残り pending の列挙) が 8,000
  code point を超える場合は本文を注入せず、consumed 側 (`consumed-*.md`) の絶対パスを Read で
  全文読了するよう指示する定型文に置き換える (残り pending の列挙は維持する)。このとき handoff
  ファイルは consumed 側に残る。Claude Code が additionalContext を 10,000 文字で打ち切るため、
  余裕を持たせた上限にしている

## producer 依存 (context 使用率キャッシュ)

この節と次の setup Skill は、`handoff_timing` を `threshold` にする場合だけ必要です。

検知 hook が読む context 使用率は、自プラグインでは取得できません。以下のいずれかで
`${TMPDIR:-/tmp}/natsuume-context-cache-<uid>/<session_id>.json` にキャッシュが書き出されている
ことが前提です。

- **natsuume-statusline (v0.6.0+)** を `statusLine.command` に登録している (通常の利用経路)
- 上記を使わない場合は、本プラグインの `/session-handoff:setup` で cache 専用の
  安定 launcher を登録する (下記)

キャッシュが無い/古い間、検知 hook は無音でスキップします (エラーにはなりません)。

## setup Skill

`/session-handoff:setup` は、context 使用率キャッシュの producer を用意するための任意の
セットアップです。現在の `~/.claude/settings.json` の `statusLine.command` を分類し、以下の
いずれかを行います。

- natsuume-statusline (0.6.0+) が既に構成済み、または cache が既に稼働中と判断できる場合は
  何もしない (構成済みとして報告する)
- 他の statusline が設定済みの場合は、既存の表示を変えずに包む安定 launcher
  (`~/.claude/session-handoff-statusline-launcher.sh`) を設置する。設置前に承認を得る
- statusline が未設定の場合は、natsuume-statusline の導入または表示無しの
  cache-only launcher 登録のいずれかを選ばせる

### 連鎖検査

他の statusline を包む前に、**1 段の連鎖検査**を行います。既存の statusline が指すスクリプト
ファイルの中に、(a) 自 launcher ファイル名への平文参照、または (b) 既知形式の base64 代入行
(例: `rate-limit` の `INNER_COMMAND_B64=...`) を decode した中身への参照、のいずれかが見つかった
場合は「既にラップ済み」と判断して再ラップせず、連鎖の存在を報告するに留めます。代入行はあるが
decode に失敗し、かつ自 launcher が既に存在する場合は、循環リスクありとして変更せず曖昧な連鎖を
報告します。

### 実行時の再帰ガード

連鎖検査は setup 時点の静的な検査であり、検査をすり抜けた循環構成 (例えば手動編集や他 plugin の
将来変更) が万一残っていた場合の安全網として、launcher は実行時にも固有名の環境変数
(`NATSUUME_SESSION_HANDOFF_LAUNCHER_ACTIVE`) で自己再帰を検知します。既に設定済みなら何も出力
せず正常終了するため、無限再帰・ハングにはなりません (ただし循環構成が残っている間、表示は
空になります)。

### launcher の設計

- settings.json には plugin cache の version 固有パスを直接焼き込みません。安定パス
  (`~/.claude/session-handoff-statusline-launcher.sh`) を生成して登録し、launcher が実行時に
  plugin cache から session-handoff 最新版の `scripts/context-cache-dump.sh` を解決します
  (`/plugin update` 後も再 setup 不要)
- 元の statusline command は base64 で launcher 内に損失なく埋め込みます (single quote・改行を
  含むコマンドでも壊れません)
- dump の解決・書き込みに失敗しても、元の statusline への委譲は継続します (fail-open)

## 設定

plugin の設定項目 (`userConfig`) で変更します。

| 項目 | 意味 | 既定値 |
|---|---|---|
| `handoff_timing` | handoff を作成するタイミング。`pre-compact` または `threshold`。それ以外の値は既定値として扱う | `pre-compact` |
| `threshold` | `handoff_timing` が `threshold` のとき、handoff 作成を促す context 使用率 (%)。1〜99 の数値 (小数可)。範囲外・非数値の場合は既定値を使う | `75` |

`/config` パネルの「handoff を作成するタイミング」「handoff 作成を促す context 使用率 (%)」の行から変更できます。
値は `~/.claude/settings.json` の `pluginConfigs` に保存されるため、次のように直接書いても設定できます。

```json
{
  "pluginConfigs": {
    "session-handoff@natsuume-plugins": {
      "options": {
        "handoff_timing": "threshold",
        "threshold": 80
      }
    }
  }
}
```

Claude Code は `pluginConfigs` を user settings (`~/.claude/settings.json`) と managed settings からだけ
読みます。project の `.claude/settings.json` や `.claude/settings.local.json` に書いた値は使われません。

## 検証テスト

repository root で次を実行します。

```bash
python3 -m unittest tests.test_session_handoff_precompact tests.test_session_handoff_producer tests.test_session_handoff_consumer
bash -n plugins/session-handoff/hooks/scripts/*.sh plugins/session-handoff/hooks/scripts/lib/*.sh plugins/session-handoff/scripts/*.sh
jq empty plugins/session-handoff/hooks/hooks.json
```

テストは、pre-compact 方式で圧縮を止める条件と止めない条件、作成の指示が 1 回だけ出ること、圧縮後の
注入と消費、閾値検知の境界、`clear` / `startup` の at-most-once 消費を検証します。

## スコープ外

- **Stop hook による handoff 作成の強制**: どちらの方式でも、handoff を書くまでターンの終了を
  止めることはしません
- **threshold 方式での transcript からの使用率算出**: 閾値の判定に使う context 使用率は、キャッシュ経由
  だけで取得します
- **threshold 方式での同一セッション内の再警告**: 1 セッション 1 回の通知のみで、閾値を超え続けても再通知は
  行いません

## インストール

```bash
claude plugin marketplace add natsuume/natsuume-cc-marketplace
claude plugin install session-handoff@natsuume-plugins
```

`handoff_timing` を `threshold` にして使う場合に、context 使用率キャッシュの producer が未構成なら、
続けて setup skill を実行してください。

```
/session-handoff:setup
```

本プラグインは Claude Code 専用で、Codex marketplace では配布していません。

## 機能一覧

### Hooks

| Hook 名 | イベント | 説明 |
|---------|---------|------|
| `gate-precompact-handoff` | PreCompact (`auto`) | handoff が未作成なら自動圧縮を延期する (pre-compact 方式) |
| `request-precompact-handoff` | PostToolUse / PostToolUseFailure (`*`) | 圧縮が延期された後、handoff の作成を指示する (pre-compact 方式) |
| `inject-compact-handoff` | SessionStart (`compact`) | 圧縮後の同じ session に handoff を注入する (pre-compact 方式) |
| `forget-window-size` | PostModelSwitch (`*`) / SessionStart (`resume`) | model の切り替え時と session の再開時に、記録済みの window の大きさを消す (pre-compact 方式) |
| `detect-context-threshold` | PostToolUse / PostToolUseFailure (`*`) | threshold 方式で、context 使用率が閾値を超えたことを検知し、handoff 作成指示を注入する (1 セッション 1 回) |
| `inject-pending-handoff` | SessionStart (`clear\|startup`) | 直近 24 時間以内の未消費 handoff を自動注入する (at-most-once) |

### Skills

| スキル名 | コマンド | 説明 |
|---------|---------|------|
| setup | `/session-handoff:setup` | threshold 方式で使う context cache producer を構成する |

### スクリプト

| ファイル | 用途 |
|---------|------|
| `scripts/setup-wrapper.sh` | setup skill から呼ばれる設置スクリプト本体 (inspect / install-wrap / install-cache-only / regenerate-launcher) |
| `scripts/context-cache-dump.sh` | natsuume-statusline の `statusline/context-cache-dump.sh` の同梱コピー (`dump_context_cache` 関数)。launcher の dump 処理から解決・source される |

## 関連情報

- [natsuume-statusline プラグイン](../natsuume-statusline/README.md) — context 使用率キャッシュの標準 producer
- [rate-limit プラグイン](../rate-limit/README.md) — 同種の launcher パターン (`INNER_COMMAND_B64`) を採用する姉妹プラグイン

## キーワード

`session-handoff` `context-window` `handoff` `auto-compact` `session-start` `statusline` `cache` `hook` `skill`
