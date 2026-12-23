# transcript (JSONL) の末尾から、main 会話の現在の使用トークン数を見積もる。
#
# 直近の応答の usage に、その応答の開始より後に積まれたツール結果・発言・添付の量を足す。後続分は
# まだ API に送られておらず usage が無いため、UTF-8 の 3 byte を 1 トークンとみなして多めに
# 見積もる。usage を持つ応答が無ければ何も出力しない。
# 実行方法: jq -nR -f used-tokens.jq (解釈できない行は読み飛ばす)

# 画像 1 枚の見積もり (トークン)。base64 の長さは実際のトークン数と対応しないため固定値で数える。
def image_tokens: 5000;

# model に送られない、記録だけの添付。未知の種類は多めに見積もるため数える。
def is_record_only_attachment:
  .type == "prompt_snapshot" or .type == "deferred_tools_record" or .type == "thinking_drop";

# advisor のように 1 つの応答の中で model が複数回呼ばれると、usage の最上位は全回の合計になる。
# context を占める量は、main 会話の最後の呼び出し (iterations の最後の message) の値で求める。
def last_call_usage:
  ([.iterations | arrays | .[] | select(type == "object" and .type == "message")] | last) // .;

# 入力側の値が無い usage は context の量を表さないため、0 を返して測定値として使わない。
def response_tokens:
  .message.usage | last_call_usage
  | ((.input_tokens // 0) + (.cache_read_input_tokens // 0)
      + (.cache_creation_input_tokens // 0)) as $input
  | if $input > 0 then $input + (.output_tokens // 0) else 0 end;

def is_image: type == "object" and .type == "image";

def content_tokens:
  ([.. | select(is_image)] | length) as $images
  | (walk(if is_image then null else . end) | tojson | utf8bytelength) / 3
    + $images * image_tokens;

# 応答の後に積まれたエントリが model の入力に加えるトークン数。
def following_tokens:
  # usage の無い応答 (API エラーの記録等) は、内容の量で数える。
  if .type == "user" or .type == "assistant" then .message.content // "" | content_tokens
  elif .type == "attachment" and (.attachment | type) == "object" then
    .attachment
    | if is_record_only_attachment then 0
      elif .type == "hook_success" then .content // "" | content_tokens
      else content_tokens end
  else 0 end;

reduce (inputs | fromjson? | select(type == "object" and .isSidechain != true)) as $entry (
  {id: null, response: null, following: 0};
  if $entry.type == "assistant" and ($entry.message.usage | type) == "object"
      and ($entry | response_tokens) > 0 then
    # 1 つの応答は複数のエントリに分かれて記録され、並列なツール実行ではその間にツール結果が
    # 入る。同じ応答の続きでは、後続分を数え直さない。
    (if $entry.message.id != null and $entry.message.id == .id then .following else 0 end) as $following
    | {id: $entry.message.id, response: ($entry | response_tokens), following: $following}
  else .following += ($entry | following_tokens) end
)
| select(.response != null)
| .response + .following | ceil
