"""Forwarding model proxy with prefix hashes and normalized provider usage.

Only request metadata is persisted: request bodies, prompts, arguments, credentials and
responses are never written to the usage log.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _system_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(
            item.get("text", "") if isinstance(item, dict) else ""
            for item in value
        )
    return ""


def request_metadata(body: dict) -> dict:
    """Return stable prefix metadata for Anthropic or OpenAI request bodies."""
    if "system" in body:
        system = body.get("system")
        system_bytes = _canonical(system)
        text = _system_text(system)
    else:
        parts = [m.get("content", "") for m in body.get("messages", [])
                 if isinstance(m, dict) and m.get("role") == "system"]
        text = "".join(_system_text(part) for part in parts)
        system_bytes = text.encode()
    tools = body.get("tools") or []
    return {
        "sys_chars": len(text),
        "sys_sha256": hashlib.sha256(system_bytes).hexdigest(),
        "tools_sha256": hashlib.sha256(_canonical(tools)).hexdigest(),
        "tools_len": len(tools) if isinstance(tools, list) else 0,
        "search_tools": "search_tools" in text,
        "describe_tools": "describe_tools" in text,
    }


def response_usage(obj: dict) -> dict:
    """Normalize one OpenAI/Anthropic response or streaming event."""
    if isinstance(obj.get("message"), dict) and isinstance(obj["message"].get("usage"), dict):
        return response_usage({"usage": obj["message"]["usage"]})
    usage = obj.get("usage")
    if not isinstance(usage, dict):
        return {}
    input_tokens = usage.get("input_tokens", usage.get("prompt_tokens"))
    output_tokens = usage.get("output_tokens", usage.get("completion_tokens"))
    details = usage.get("prompt_tokens_details") or {}
    cache_read = usage.get("cache_read_input_tokens", usage.get("prompt_cache_hit_tokens", details.get("cached_tokens")))
    cache_write = usage.get("cache_creation_input_tokens")
    cache_miss = usage.get("prompt_cache_miss_tokens")
    result = {}
    for key, value in {
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
        "cache_miss_input_tokens": cache_miss,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }.items():
        if isinstance(value, int) and not isinstance(value, bool):
            result[key] = value
    return result


def upstream_path(base: str, request: str) -> str:
    """Join paths without repeating DSH's local /anthropic or /v1 route prefix."""
    first = request.lstrip("/").split("/", 1)[0]
    suffix = request.lstrip("/")[len(first):] if first else ""
    if first in {"anthropic", "v1"} and base.rstrip("/").endswith("/" + first):
        request = suffix
    return base.rstrip("/") + "/" + request.lstrip("/")


class ProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], upstream: str, log: str | Path):
        super().__init__(address, ProxyHandler)
        self.upstream = upstream.rstrip("/")
        self.log = str(log)
        self.tag = None
        self.tag_lock = threading.Lock()


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (ConnectionError, TimeoutError, OSError):
            self.close_connection = True

    def do_GET(self):
        if self.path == "/__health":
            self._send_json(200, {"ok": True})
        else:
            self._forward("GET")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b""
        if self.path == "/__tag":
            try:
                tag = json.loads(body or b"{}").get("tag")
            except (ValueError, AttributeError):
                self._send_json(400, {"error": "invalid tag"})
                return
            with self.server.tag_lock:
                self.server.tag = tag
            self._send_json(204, {})
            return
        self._forward("POST", body)

    def _send_json(self, status: int, obj: dict):
        payload = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "0" if status == 204 else str(len(payload)))
        self.end_headers()
        if status != 204:
            self.wfile.write(payload)

    def _record(self, record: dict):
        Path(self.server.log).parent.mkdir(parents=True, exist_ok=True)
        with self.server.tag_lock, Path(self.server.log).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _forward(self, method: str, body: bytes = b""):
        started = time.time()
        with self.server.tag_lock:
            tag = self.server.tag
        record = {"ts": started, "tag": tag, "path": self.path}
        try:
            request = json.loads(body or b"{}")
            record["model"] = request.get("model")
            record.update(request_metadata(request))
        except (ValueError, AttributeError):
            request = {}
        upstream = urlsplit(self.server.upstream)
        connection_type = http.client.HTTPSConnection if upstream.scheme == "https" else http.client.HTTPConnection
        options = {"context": ssl.create_default_context()} if upstream.scheme == "https" else {}
        connection = connection_type(upstream.hostname, upstream.port or (443 if upstream.scheme == "https" else 80), timeout=900, **options)
        headers = {key: value for key, value in self.headers.items()
                   if key.lower() not in {"host", "content-length", "accept-encoding", "connection"}}
        headers["Host"] = upstream.netloc
        try:
            connection.request(method, upstream_path(upstream.path, self.path), body=body or None, headers=headers)
            response = connection.getresponse()
        except Exception as error:
            record.update({"status": 502, "error": type(error).__name__})
            self._record(record)
            self._send_json(502, {"error": {"type": "proxy_upstream_error"}})
            return
        self.send_response(response.status)
        for key, value in response.getheaders():
            if key.lower() not in {"transfer-encoding", "connection", "content-length", "content-encoding"}:
                self.send_header(key, value)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        buffered = b""
        captured = []
        try:
            while True:
                chunk = response.read1(65536) if hasattr(response, "read1") else response.read(65536)
                if not chunk:
                    break
                if sum(map(len, captured)) < 8_000_000:
                    captured.append(chunk)
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                self.wfile.flush()
                buffered += chunk
                while b"\n" in buffered:
                    line, buffered = buffered.split(b"\n", 1)
                    if line.strip().startswith(b"data:"):
                        try:
                            record.update(response_usage(json.loads(line.strip()[5:])))
                        except ValueError:
                            pass
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionError, OSError):
            self.close_connection = True
        if not any(key in record for key in ("input_tokens", "output_tokens")):
            try:
                record.update(response_usage(json.loads(b"".join(captured))))
            except ValueError:
                pass
        record.update({"status": response.status, "dur_s": round(time.time() - started, 3)})
        self._record(record)


def start(port: int, log: str | Path, upstream: str, bind: str = "127.0.0.1") -> ProxyServer:
    server = ProxyServer((bind, port), upstream, log)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--log", required=True)
    parser.add_argument("--upstream", required=True)
    parser.add_argument("--bind", default="127.0.0.1")
    args = parser.parse_args(argv)
    server = ProxyServer((args.bind, args.port), args.upstream, args.log)
    print(f"usage proxy :{server.server_port} -> {args.upstream}, log {args.log}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
