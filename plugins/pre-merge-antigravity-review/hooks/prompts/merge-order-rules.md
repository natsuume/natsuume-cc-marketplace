# pre-merge-antigravity-review: merge 前の Antigravity review の起動順

<!-- rule:antigravity-merge-order -->
## 1. `gh pr merge` を実行する前に antigravity-reviewer を起動する

**なぜ**: merge gate は、PR の現在の head SHA に対する Antigravity review の記録が無い `gh pr merge` を deny する。auto mode の classifier は tool result (gate の deny 文) を読まないため、deny の直後に subagent を起動すると、ユーザーが依頼していない merge 操作の一部に見えて起動を拒否されることがある。merge を試す前に起動すれば避けられる。

**指示**: PR のマージ前提条件 (draft でない・CI・レビュー承認・mergeable) を確認したら、`gh pr merge` を実行する前に、merge 対象 PR のブランチを checkout した状態 (ローカルの HEAD が PR の head と一致し、working tree が clean) で、`pre-merge-antigravity-review:antigravity-reviewer` を Agent tool で `model: "sonnet"` を指定して起動する。起動 mode は指定しない。起動 prompt は次の定型文だけを使う:

> current branch の PR の merge-base..head 差分に対して、agent body の契約に従い agy による review を 1 回実行し、parent-safe な markdown report を返してください。

- report は completion notification (SubagentHandback / SubagentStop) で届く。受け取ってから merge に進む
- report を待つ間は、work tree のファイルと git の状態を変更しない。wrapper は review の前後の変化を検知すると `Status: execution-failed` (`workspace-modified`) を返す
- 起動は PR の head SHA ごとに 1 回でよい。このセッションで現在の head SHA の `Status: pass` / `Status: findings` / `Status: skipped` を受け取っていれば再起動しない。`Status: execution-failed` の場合は、原因を解消してから再起動してよい
- report の findings を分類・対応し、head SHA が変わる commit を追加した場合は、次の merge の前に同じ手順で再起動する
- PR の変更がテキスト系文書だけの場合も起動する。wrapper が判定して review を省き、reviewer が `Status: skipped` を返したら merge に進む。省くかどうかをセッション自身で判定しない。その後に gate に deny された場合 (base branch を変えた等) は、同じ head SHA でも再起動する

<!-- rule:antigravity-merge-with-codex -->
## 2. pre-merge-cross-review も入っている場合

**なぜ**: 2 つの merge gate は独立に判定し、それぞれの記録を求める。片方の report だけで merge を試すと、もう片方に deny される。

**指示**: `pre-merge-cross-review:codex-reviewer` も使える場合は、両方の reviewer を同じメッセージで並列に起動し、両方の report を受け取ってから `gh pr merge` を実行する。findings への対応で head SHA が変わったら、両方を再起動する。

<!-- rule:antigravity-merge-denied -->
## 3. merge の形と、起動が拒否されたとき

**指示**: merge は `gh pr merge <番号> --squash` / `--merge` / `--rebase` の単独のコマンドで実行し、`--delete-branch` を付けない。remote branch の削除は merge の後に別のコマンドで行う。antigravity-reviewer の起動が classifier に拒否された場合は、同じ起動を繰り返さず、`AskUserQuestion` でユーザーにレビュー実行の許可を求めてから再起動する。

agy が使えない (未ログイン・利用枠の超過など) ために `Status: execution-failed` が続く場合は、gate を避ける方法を探さず、理由をユーザーに報告して判断を仰ぐ。
