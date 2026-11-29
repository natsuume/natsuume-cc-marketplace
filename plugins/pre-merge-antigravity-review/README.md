# pre-merge-antigravity-review

merge 前に、current branch の PR の merge-base から HEAD までの差分を Antigravity CLI (`agy`) で read-only でレビューするプラグインです。`antigravity-reviewer` subagent が wrapper script を通じて agy を 1 回起動し、agy の回答を parent-safe な report に正規化して親セッションへ返します。

## バージョン

v0.1.0

## インストール

```bash
claude plugin marketplace add natsuume/natsuume-cc-marketplace
claude plugin install pre-merge-antigravity-review@natsuume-plugins
```
