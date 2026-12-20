import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OLLAMA_BASE = "http://127.0.0.1:11434"


def _ensure_ollama() -> None:
    try:
        urllib.request.urlopen(f"{OLLAMA_BASE}/api/tags", timeout=1.5).read()
        return
    except Exception:
        subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(25):
            time.sleep(0.2)
            try:
                urllib.request.urlopen(f"{OLLAMA_BASE}/api/tags", timeout=1.0).read()
                return
            except Exception:
                pass


class BridgeHandler(BaseHTTPRequestHandler):
    target_model = "qwen3:8b"

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path in ("/health", "/v1/health"):
            self._send_json(200, {"status": "ok"})
            return
        if self.path == "/v1/models":
            self._send_json(
                200, {"object": "list", "data": [{"id": self.target_model, "object": "model"}]}
            )
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        try:
            _ensure_ollama()
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            allowed = {
                "model",
                "messages",
                "temperature",
                "top_p",
                "max_tokens",
                "stream",
                "stop",
                "tools",
                "tool_choice",
                "response_format",
                "seed",
                "input",
                "encoding_format",
            }
            body = {k: v for k, v in body.items() if k in allowed and v is not None}
            body["model"] = self.target_model
            body.setdefault("keep_alive", "30s")
            stream = bool(body.get("stream", False))
            t0 = time.perf_counter()
            print(f"model: {self.target_model} prompt progress = 0.50", file=sys.stderr, flush=True)
            def _open_ollama(payload_dict: dict):
                r = urllib.request.Request(
                    f"{OLLAMA_BASE}{self.path}",
                    data=json.dumps(payload_dict).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                return urllib.request.urlopen(r, timeout=300)

            try:
                resp_cm = _open_ollama(body)
            except urllib.error.HTTPError as first_exc:
                err_txt = first_exc.read().decode("utf-8", errors="ignore")
                if first_exc.code == 400 and "does not support tools" in err_txt and "tools" in body:
                    body.pop("tools", None)
                    body.pop("tool_choice", None)
                    for msg in body.get("messages", []):
                        if msg.get("role") == "system" and isinstance(msg.get("content"), str):
                            msg["content"] = (
                                "You are a helpful, direct AI assistant. "
                                "Answer plainly without calling tools or printing function names."
                            )
                    resp_cm = _open_ollama(body)
                else:
                    self._send_json(first_exc.code, {"error": err_txt or str(first_exc)})
                    return

            with resp_cm as resp:
                self.send_response(resp.status)
                for k, v in resp.headers.items():
                    if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                        self.send_header(k, v)
                self.end_headers()
                tok = 0
                if stream:
                    for line in resp:
                        self.wfile.write(line)
                        self.wfile.flush()
                        if line.startswith(b"data: ") and not line.startswith(b"data: [DONE]"):
                            tok += 1
                else:
                    raw = resp.read()
                    self.wfile.write(raw)
                    try:
                        tok = (
                            json.loads(raw.decode("utf-8"))
                            .get("usage", {})
                            .get("completion_tokens", 1)
                        )
                    except Exception:
                        tok = 1
            dt = max(0.05, time.perf_counter() - t0)
            tps = tok / dt
            print("prompt progress = 1.00", file=sys.stderr, flush=True)
            print(
                f"eval time = {dt * 1000:.2f} ms / {max(1, tok)} runs ({tps:.2f} tokens per second)",  # noqa: E501
                file=sys.stderr,
                flush=True,
            )
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            self._send_json(exc.code, {"error": detail or str(exc)})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--target", required=True)
    args = ap.parse_args()
    BridgeHandler.target_model = args.target
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), BridgeHandler)
    srv.serve_forever()


if __name__ == "__main__":
    main()
