"""OpenAI-compatible bridge to AWS Bedrock (Claude for chat, Titan for embeddings).

Lets Curio talk to Claude without an Anthropic or OpenAI key. It uses the AWS credentials
that boto3 finds (for example a profile made with ada). It listens on loopback only.

    AWS_PROFILE=rdp python3 bridge/bedrock_bridge.py

Settings (environment):
    BRIDGE_PORT          default 8765
    BEDROCK_REGION       default us-east-1
    BEDROCK_CHAT_MODEL   default us.anthropic.claude-sonnet-5-5   (the model name Curio sends is ignored)
    BEDROCK_EMBED_MODEL  default amazon.titan-embed-text-v2:0
    BEDROCK_EMBED_DIMS   default 1024 (Titan v2 maximum)
    BRIDGE_PAD_DIMS      default 1536 (zero-padded to the size Curio's database column expects)
"""
import json
import os
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import boto3

REGION = os.environ.get("BEDROCK_REGION", "us-east-1")
CHAT_MODEL = os.environ.get("BEDROCK_CHAT_MODEL", "us.anthropic.claude-sonnet-5-5")
EMBED_MODEL = os.environ.get("BEDROCK_EMBED_MODEL", "amazon.titan-embed-text-v2:0")
EMBED_DIMS = int(os.environ.get("BEDROCK_EMBED_DIMS", "1024"))
PAD_TO = int(os.environ.get("BRIDGE_PAD_DIMS", "1536"))   # Curio's pgvector column expects 1536 (OpenAI size)
PORT = int(os.environ.get("BRIDGE_PORT", "8765"))
# Loopback by default. In Docker set BRIDGE_HOST=0.0.0.0: the port is then only reachable
# on the internal compose network, because docker-compose.homeserver.yml publishes no port for it.
HOST = os.environ.get("BRIDGE_HOST", "127.0.0.1")

client = boto3.client("bedrock-runtime", region_name=REGION)


def _text(content) -> str:
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""


def chat(body: dict) -> dict:
    system, messages = [], []
    for m in body.get("messages", []):
        text = _text(m.get("content"))
        if m.get("role") == "system":
            system.append({"text": text})
        else:
            role = "assistant" if m.get("role") == "assistant" else "user"
            messages.append({"role": role, "content": [{"text": text}]})
    kwargs = {"modelId": CHAT_MODEL, "messages": messages,
              "inferenceConfig": {"maxTokens": int(body.get("max_tokens") or body.get("max_completion_tokens") or 1500)}}
    if system:
        kwargs["system"] = system
    resp = client.converse(**kwargs)                 # temperature is left out on purpose
    out = "".join(b.get("text", "") for b in resp["output"]["message"]["content"])
    u = resp.get("usage", {})
    return {"id": "chatcmpl-" + uuid.uuid4().hex[:12], "object": "chat.completion", "created": int(time.time()),
            "model": body.get("model", CHAT_MODEL),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": out},
                         "finish_reason": "stop" if resp.get("stopReason") in ("end_turn", "stop_sequence") else "length"}],
            "usage": {"prompt_tokens": u.get("inputTokens", 0), "completion_tokens": u.get("outputTokens", 0),
                      "total_tokens": u.get("totalTokens", 0)}}


def embeddings(body: dict) -> dict:
    inputs = body.get("input", [])
    inputs = [inputs] if isinstance(inputs, str) else inputs
    data, tokens = [], 0
    for i, text in enumerate(inputs):
        payload = json.dumps({"inputText": text[:20000], "dimensions": EMBED_DIMS, "normalize": True})
        r = client.invoke_model(modelId=EMBED_MODEL, body=payload, contentType="application/json")
        d = json.loads(r["body"].read())
        vec = d["embedding"]
        if PAD_TO > len(vec):                        # zero padding keeps cosine similarity unchanged
            vec = vec + [0.0] * (PAD_TO - len(vec))
        data.append({"object": "embedding", "index": i, "embedding": vec})
        tokens += d.get("inputTextTokenCount", 0)
    return {"object": "list", "data": data, "model": body.get("model", EMBED_MODEL),
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens}}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, obj: dict):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            self._send(200, {"object": "list", "data": [{"id": CHAT_MODEL, "object": "model"}]})
        else:
            self._send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            path = self.path.rstrip("/")
            if path.endswith("/chat/completions"):
                self._send(200, chat(body))
            elif path.endswith("/embeddings"):
                self._send(200, embeddings(body))
            else:
                self._send(404, {"error": {"message": "not found"}})
        except Exception as e:                       # report the real cause to the caller and the log
            print("bridge error:", repr(e), flush=True)
            self._send(500, {"error": {"message": str(e), "type": type(e).__name__}})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    print(f"Bedrock bridge on http://{HOST}:{PORT}/v1  chat={CHAT_MODEL} embed={EMBED_MODEL} region={REGION}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
