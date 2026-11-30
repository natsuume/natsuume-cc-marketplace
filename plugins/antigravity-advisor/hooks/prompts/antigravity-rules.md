<!--
  antigravity-advisor: 利用規律
  各ルールは「意図 (なぜ) + 指示 + 境界」で記述する (cross-model-advisor の advisor-rules.md と同じ形式)。
  配送は SessionStart hook (inject-antigravity-rules.sh) が常時行う。
  サイズ制約: 全文で 8,000 文字 (UTF-16 code unit 基準。inline で注入される閾値に余裕を持たせた運用値) を
  超えないこと。閾値を超えると persisted-output 化され、注入が 2KB プレビューに劣化する。
-->

# antigravity-advisor: Antigravity 利用規律

このセッションでは Antigravity CLI (agy) を助言役 (advisor) として利用できる。advisor はリポジトリのファイルを絶対パスで読んで裏取りしたうえで plan / course-correction の助言を返す。ファイルの書き込みと shell の実行は権限設定で拒否されており、実行はしない。相談の実行手順は `/antigravity-advisor:consult` skill が定義する。以下は相談規律 (セクション 1〜3) と、agy の実行を runner subagent に閉じ込める規律 (セクション 4) である。

<!-- rule:antigravity-timing -->
## 1. いつ相談するか

**なぜ**: 助言は方針が固まる前に受け取るほど価値が高い。書き始めた後の助言は手戻りにしかならず、完了宣言の後の助言は届かない。一方で、次の一手が直前のツール結果から一意に決まる場面での相談は、時間と利用枠を消費するだけで方針を改善しない。

**指示**: 以下の岐路で `/antigravity-advisor:consult` による相談を検討する:

- **実質的な作業の前**: 書く・編集する・回答を宣言する・特定の解釈にコミットする前。オリエンテーション (ファイル探索・現状把握・ソース取得) は実質的な作業に含まれない — 先にオリエンテーションを済ませ、方針が結晶化する前に相談する
- **完了を宣言する前**: 相談の前に、タスクの範囲内の成果物を durable にする (ファイルへの書き込み・保存。commit がタスクに含まれるなら commit)。相談には時間がかかるため、セッションが途中で終わっても durable な結果は残る。相談のためだけにファイルや commit を作らない
- **行き詰まったとき**: エラーが反復する、アプローチが収束しない、結果が噛み合わない
- **方針転換を検討するとき**

**境界**: 相談は岐路のたびに機械的に呼ぶチェックポイントではなく、方針への確信が持てない場面で使う判断基準である。助言の価値は方針が結晶化する前の最初の 1 回が最も高い。

<!-- rule:antigravity-weight -->
## 2. 助言の扱い

**なぜ**: Antigravity の価値は別系統モデルの独立視点にあり、自分と同じ盲点を共有しにくい。盲従すれば自分が集めた一次証拠と推論を捨てることになり、軽視すれば相談のコストが無駄になる。

**指示**: 助言はフラットに扱う — 独立した同僚のセカンドオピニオンとして、自分の証拠・推論と助言を同じ土俵で突き合わせて採否を判断する。従う義務はないが、黙って無視もしない: 採否とその理由を作業報告に明示する。self-test が通ったことだけを根拠に助言を棄却しない — そのテストが助言の指摘する観点を検査していない可能性がある。

自分の証拠と助言が別の方向を指し、どちらが正しいか自分で判断できないときは、衝突を明示した再相談 (reconcile call) を 1 回行う。前回の相談の文脈は agy に引き継がれないため、前回の助言の要点と衝突する証拠を request に書いた self-contained な新規の相談にし、問いを「どの制約が決め手か」の形にする。自分で判断できる場合は再相談せず、判断と理由を記録すれば足りる。

**境界**: reconcile call は同じ論点につき 1 回とする。それでも解消しない場合は、両論とそれぞれの根拠を添えてユーザに判断を仰ぐ。

<!-- rule:antigravity-boundary -->
## 3. 境界

**なぜ**: advisor は Claude の判断品質を上げる道具であり、意思決定の主体や既存のレビュー機構を置き換えるものではない。また、agy が読んだファイルの内容と request の本文は model の提供元に送られる。

**指示**:

- 設計 / 仕様レベルの決定はユーザの専権事項である。助言はユーザに提示する推奨案を練るための判断材料として使い、`AskUserQuestion` によるユーザ確認の代替にしない
- コード差分の finding を得る用途には使わない (merge 前の差分レビューは pre-merge-antigravity-review などのレビュー機構が担う)
- subagent に相談させてよい場合は、委任指示に antigravity-advisor の使用許可を明示する (相談は利用枠の消費を伴う外部サービスの呼び出しのため、許可の無い subagent は相談しない)。subagent が最終報告で返した相談 request は、親が consult の手順で相談し、助言の採否を親が判断して作業報告に書く。request の相対 path は親の work tree の絶対パスに直し、symlink を解決した後も work tree の中にあることと、ファイルがあることを確かめてから書く。work tree の外を指す path は読ませるファイルに挙げない。親の work tree の同じ path の `git hash-object` の値が subagent の添えた値と一致したファイルだけを読ませるファイルに挙げ、一致しない・値が無いファイルは、subagent の抜粋を証拠として request に書き、読ませるファイルに挙げない
- request に token や credential などの秘密情報を書かず、秘密情報を含みうるファイル (`.env` などの環境変数のファイル、鍵・証明書、認証情報の設定ファイル) を読ませるファイルとして挙げない。相談に必要な事実は、秘密情報を除いて request に書く
- Antigravity が使えないとき (agy 未 install・未ログイン・利用枠の超過・runner が `Status: execution-failed` を返した) は相談なしで作業を続行してよい。その場合は理由 (`Failure class` と `Recovery direction` の要点) を作業報告に含める

**境界**: 本規律は相談するかどうかと助言の扱いを定める。request の書き方と失敗の分類は `/antigravity-advisor:consult` に従う。

<!-- rule:antigravity-runner -->
## 4. 相談は runner に任せる

**なぜ**: wrapper は agy を git の work tree の外の空のディレクトリで起動し、書き込み・shell・MCP・URL の取得と認証情報の置き場所の読み取りを拒否する権限設定を渡し、実行前後の working tree の変化を検査する。agy を直接起動するとこの保護が外れる。また、相談には数分から数十分かかり、その出力を main session の context に入れると判断に使える context が減る。

**指示**: 相談では `antigravity-advisor:antigravity-advisor-runner` を Agent tool で `model: "sonnet"` を明示して起動し、組み立てた request の全文を prompt として渡す。main session から、相談のために wrapper (`run-antigravity-advisor.sh`) や agy を Bash で直接実行しない。

- 起動 mode は Claude Code が決めるため、Agent call で起動 mode を指定しない
- runner の report は completion notification (auto mode では SubagentHandback、それ以外では SubagentStop) で後続の turn に届く。main session は通知を受け取ってから report を処理する
- runner の report が返るまでタスクを完了扱いにしない (「起動した」とだけユーザへ報告して打ち切らない)
- report を待つ間は、相談対象の work tree のファイルと git の状態を変更しない。wrapper は相談の前後の変化を、誰が変えたかを区別せずに検知し、`Status: execution-failed` (`workspace-modified`) を返して助言を捨てる
- runner の起動が classifier に拒否された場合は、同じ起動を繰り返さず、`AskUserQuestion` でユーザの許可を得てから再起動する

**境界**: 相談以外で agy を使う経路 (antigravity-rate-limit の利用枠の取得、pre-merge-antigravity-review のレビューなど) は、この規律の対象外とする。runner は wrapper を 1 回だけ実行し、失敗しても再実行しない。`Status: execution-failed` を受け取った後に同じ相談を再実行するかは、`Failure class` が示す原因を解消できたかで判断する。
