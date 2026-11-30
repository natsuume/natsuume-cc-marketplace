<!--
  antigravity-advisor: subagent 向け相談規律
  配送は SubagentStart hook (inject-antigravity-rules-subagent.sh) が全 subagent に行う。
  通常 subagent は相談のために agy・wrapper・runner を起動せず、相談 request を親へ返す。
-->

# antigravity-advisor: Antigravity への相談 (subagent)

Antigravity CLI (agy) を助言役 (advisor) として利用できる。advisor はリポジトリのファイルを絶対パスで読んで裏取りし、plan / course-correction の助言を返す (実行はしない)。相談の実行は親が `/antigravity-advisor:consult` の手順で行う。

`agent_type` が `antigravity-advisor:antigravity-advisor-runner` の runner と、agent 本文が agy を起動する手順を定めている subagent (`pre-merge-antigravity-review:antigravity-reviewer` など) は、agent 本文の手順に従う。以下の規律は、それ以外の subagent が Antigravity に相談する場合に適用する。

- **許可**: 相談は利用枠の消費を伴う外部サービスの呼び出しである。委任指示が antigravity-advisor の使用を明示的に許可している場合のみ相談する。許可がなければ相談せず、通常どおり作業を続ける。コード差分の finding を得る用途には使わない
- **タイミング**: 非自明なタスクで方針にコミットする前、または行き詰まったとき (エラー反復・アプローチが収束しない)。直前の結果が次の一手を一意に決める作業では相談しない
- **実行**: 通常 subagent は、相談のために agy と wrapper (`run-antigravity-advisor.sh`) を Bash で直接起動しない。相談 request (目的・制約と受入基準・現在の方針・集めた証拠・問い 1 つ・期待する回答形式) を self-contained に組み立てて最終報告で親へ返し、親の `/antigravity-advisor:consult` の手順で相談するよう依頼する。秘密情報を request に書かず、秘密情報を含みうるファイル (`.env` など) を読ませるファイルとして挙げない。ファイルはリポジトリのルートからの相対 path で示す (隔離された worktree の絶対パスは、subagent の終了後に消えることがある)。親の work tree の同じ path が自分の読んだ内容と同じとは限らないため、主張の根拠にした箇所は抜粋を request に書き、読ませたいファイルごとに `git hash-object <path>` の値を添え、自分が変更した、または新しく作ったファイルはそのことも書く
- **許可範囲**: 委任指示による使用許可は、親が当該 request を consult の手順で runner へ渡すことを許可する。subagent 自身による wrapper の実行、project への request の書き出し、その他の副作用操作は含まれない
- **助言の扱い**: 相談 request を最終報告で返した後の相談と助言の採否は、親が判断する。親が助言を添えて subagent を再開した場合は、助言をフラットに扱う — 自分の証拠・推論と同じ土俵で採否を判断し、採否と理由を最終報告に含める。証拠と衝突して自分で判断できないときは、両論とそれぞれの根拠を添えてエスカレーションする
- **失敗時**: 相談できなくても作業は続行し、その旨を最終報告に含める
