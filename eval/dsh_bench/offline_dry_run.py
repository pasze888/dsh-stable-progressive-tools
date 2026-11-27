"""Zero-spend two-turn dry run through real headless DSH preset mounting."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .preflight import preflight
from .preset_assets import materialize_stable_preset
from .usage_proxy import start

EVAL_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = EVAL_DIR.parent
DSH_BIN = PROJECT_ROOT / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"


def _sse(content: dict, stop_reason: str) -> bytes:
    events = [
        {"type": "message_start", "message": {"id": "offline", "model": "deepseek-v4.1-flash-1017", "usage": {"input_tokens": 10, "output_tokens": 0}}},
        {"type": "content_block_start", "index": 0, "content_block": content},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop_reason}, "usage": {"output_tokens": 1}},
        {"type": "message_stop"},
    ]
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()


class MockHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.server.count += 1
        if b'"tool_result"' not in body:
            content = {"type": "tool_use", "id": f"call-{self.server.count}", "name": "run_code", "input": {"code": "return 'offline ok'", "description": "Verify two stable-prefix turns"}}
            payload = _sse(content, "tool_use")
        else:
            payload = _sse({"type": "text", "text": "offline ok"}, "end_turn")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def _mock_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    server.count = 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run_dry_run(output: str | Path, stable_variant: str = "stable") -> dict:
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    if not DSH_BIN.is_file():
        raise RuntimeError(f"DSH 0.2.2-rc.2 is not installed at {DSH_BIN}")
    mock = _mock_server()
    proxies = {}
    arms = {}
    try:
        for arm in ("ptc", "stable"):
            usage = output / f"{arm}-usage.jsonl"
            proxy = start(0, usage, f"http://127.0.0.1:{mock.server_port}")
            proxies[arm] = proxy
            route = output / f"{arm}-route.yml"
            route.write_text(
                "- id: llm-deepseek\n  config:\n"
                f"    baseURL: http://127.0.0.1:{proxy.server_port}/anthropic\n"
                "- id: agent-default-model\n  config:\n    provider: deepseek-official\n    model: deepseek-v4.1-flash-1017\n",
                encoding="utf-8",
            )
            arm_root = output / arm
            arm_root.mkdir(exist_ok=True)
            patches = EVAL_DIR / "dsh-bench"
            preset_patch = patches / "presets" / f"{arm}.yml"
            if arm == "stable":
                preset_patch = materialize_stable_preset(output, stable_variant)
            runtime_arm = stable_variant if arm == "stable" else arm
            command = [
                "node", str(DSH_BIN), "--profile", f"offline-{arm}",
                "--patch", str(patches / "overlays" / f"preset-runtime-{runtime_arm}.yml"),
                "--patch", str(preset_patch),
                "--patch", str(route), "--json", "Return offline ok",
            ]
            env = os.environ.copy()
            env.update({
                "DEEPSEEK_API_KEY": "offline-zero-spend",
                "DSH_HOME": str(arm_root / "home"),
                "DSH_PERMISSION_MODE": "danger-full-access",
                "DSH_TELEMETRY_MODE": "DISABLED",
                "HTTP_PROXY": "", "HTTPS_PROXY": "", "ALL_PROXY": "",
                "http_proxy": "", "https_proxy": "", "all_proxy": "",
            })
            initialized = subprocess.run(
                ["node", str(DSH_BIN), "--profile", f"offline-{arm}", "--from-default-profile", "headless", "--dump-config"],
                cwd=arm_root, env=env, capture_output=True, text=True, timeout=90,
            )
            if initialized.returncode:
                raise RuntimeError(f"{arm} profile initialization failed: {initialized.stderr[-1000:]}")
            completed = subprocess.run(command, cwd=arm_root, env=env, capture_output=True, text=True, timeout=90)
            (output / f"{arm}-stdout.txt").write_text(completed.stdout, encoding="utf-8")
            (output / f"{arm}-stderr.txt").write_text(completed.stderr, encoding="utf-8")
            if completed.returncode:
                raise RuntimeError(f"{arm} headless DSH failed ({completed.returncode}); see {output / f'{arm}-stderr.txt'}")
            records = [json.loads(line) for line in usage.read_text(encoding="utf-8").splitlines()]
            records = [row for row in records if row.get("tools_len") == 1]
            if len(records) != 2:
                raise RuntimeError(f"{arm}: expected two model requests, captured {len(records)}")
            arms[arm] = records
        checks = preflight(
            EVAL_DIR / "dsh-bench" / "presets" / "ptc.yml",
            EVAL_DIR / "dsh-bench" / "presets" / f"{stable_variant}.yml",
            {arm: records[0] for arm, records in arms.items()},
            ["read", "grep", "glob", "edit", "write"] if stable_variant == "stable-eager-write" else None,
        )
        report = {"passed": True, "isolation": "env", "isolation_strength": "soft", "preflight": checks, "arms": {}}
        for arm, records in arms.items():
            stable = all(
                row["sys_sha256"] == records[0]["sys_sha256"] and row["tools_sha256"] == records[0]["tools_sha256"]
                for row in records
            )
            if not stable:
                raise RuntimeError(f"{arm}: non-Compaction prefix changed across turns")
            report["arms"][arm] = {"requests": len(records), "prefix_stable": stable}
        (output / "dry-run-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report
    finally:
        for proxy in proxies.values():
            proxy.shutdown()
            proxy.server_close()
        mock.shutdown()
        mock.server_close()


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(EVAL_DIR / "runs" / "offline-dry-run"))
    parser.add_argument("--stable-variant", default="stable")
    args = parser.parse_args(argv)
    report = run_dry_run(args.out, args.stable_variant)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
