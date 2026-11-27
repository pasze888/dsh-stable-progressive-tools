"""Real headless DSH dual-arm smoke through a loopback Anthropic endpoint.

Only representative hidden Discovery + exact write invocation runs in full DSH.
The other seventeen task behaviors and Compaction are covered deterministically.
"""
import argparse
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dsh_bench.preset_assets import materialize_stable_preset
from dsh_bench.usage_proxy import request_metadata

EVAL_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = EVAL_DIR.parent
DSH_BIN = PROJECT_ROOT / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"


def _sse(content, stop_reason):
    events = [
        {"type": "message_start", "message": {"id": "micro-offline", "model": "deepseek-v4.1-flash-1017", "usage": {"input_tokens": 1, "output_tokens": 0}}},
        {"type": "content_block_start", "index": 0, "content_block": content},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop_reason}, "usage": {"output_tokens": 1}},
        {"type": "message_stop"},
    ]
    separator = chr(10) * 2
    return "".join(
        "event: " + event["type"] + chr(10) + "data: " + json.dumps(event) + separator
        for event in events
    ).encode()


def _run_code(call_id, code):
    return {
        "type": "tool_use", "id": call_id, "name": "run_code",
        "input": {"code": code, "description": "Offline micro hidden-write smoke"},
    }


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        request = json.loads(self.rfile.read(length) or b"{}")
        self.server.requests.append(request)
        primary = isinstance(request.get("tools"), list) and len(request["tools"]) == 1
        index = sum(
            1 for item in self.server.requests
            if isinstance(item.get("tools"), list) and len(item["tools"]) == 1
        )
        if self.server.arm == "stable":
            script = [
                "return await tools.search_tools({ query: 'write' })",
                "return await tools.describe_tools({ names: ['write'] })",
                "return await tools.write({ file_path: 'out.txt', content: 'real-smoke' })",
            ]
        else:
            script = ["return await tools.write({ file_path: 'out.txt', content: 'real-smoke' })"]
        if not primary:
            payload = _sse({"type": "text", "text": "micro smoke auxiliary"}, "end_turn")
        elif index <= len(script):
            code = script[index - 1]
            self.server.codes.append(code)
            payload = _sse(_run_code("micro-" + self.server.arm + "-" + str(index), code), "tool_use")
        else:
            payload = _sse({"type": "text", "text": "micro smoke ok"}, "end_turn")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def _mock_server(arm):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.arm = arm
    server.requests = []
    server.codes = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _run_arm(arm, output):
    mock = _mock_server(arm)
    try:
        arm_root = output / arm
        arm_root.mkdir(parents=True, exist_ok=True)
        route = arm_root / "route.yml"
        route.write_text(
            "- id: llm-deepseek" + chr(10) + "  config:" + chr(10)
            + "    baseURL: http://127.0.0.1:" + str(mock.server_port) + "/anthropic" + chr(10)
            + "- id: agent-default-model" + chr(10) + "  config:" + chr(10)
            + "    provider: deepseek-official" + chr(10) + "    model: deepseek-v4.1-flash-1017" + chr(10),
            encoding="utf-8",
        )
        patches = EVAL_DIR / "dsh-bench"
        preset = patches / "presets" / "ptc.yml" if arm == "ptc" else materialize_stable_preset(output)
        env = os.environ.copy()
        env.update({
            "DEEPSEEK_API_KEY": "micro-offline-zero-spend",
            "DSH_HOME": str(arm_root / "home"),
            "DSH_PERMISSION_MODE": "danger-full-access",
            "DSH_TELEMETRY_MODE": "DISABLED",
            "HTTP_PROXY": "", "HTTPS_PROXY": "", "ALL_PROXY": "",
            "http_proxy": "", "https_proxy": "", "all_proxy": "",
        })
        initialized = subprocess.run(
            ["node", str(DSH_BIN), "--profile", "micro-smoke-" + arm,
             "--from-default-profile", "headless", "--dump-config"],
            cwd=arm_root, env=env, capture_output=True, text=True, timeout=90,
        )
        if initialized.returncode:
            raise RuntimeError(arm + " profile initialization failed: " + initialized.stderr[-1000:])
        completed = subprocess.run(
            ["node", str(DSH_BIN), "--profile", "micro-smoke-" + arm,
             "--patch", str(patches / "overlays" / ("preset-runtime-" + arm + ".yml")),
             "--patch", str(preset), "--patch", str(route), "--json", "Run the offline hidden-write micro smoke"],
            cwd=arm_root, env=env, capture_output=True, text=True, timeout=90,
        )
        (arm_root / "stdout.txt").write_text(completed.stdout, encoding="utf-8")
        (arm_root / "stderr.txt").write_text(completed.stderr, encoding="utf-8")
        if completed.returncode:
            raise RuntimeError(arm + " real headless DSH failed; see " + str(arm_root / "stderr.txt"))
        metadata = [request_metadata(request) for request in mock.requests]
        metadata = [row for row in metadata if row["tools_len"] == 1]
        prefix_stable = bool(metadata) and all(
            row["sys_sha256"] == metadata[0]["sys_sha256"]
            and row["tools_sha256"] == metadata[0]["tools_sha256"]
            for row in metadata
        )
        discovery = any("tools.search_tools(" in code for code in mock.codes) and any(
            "tools.describe_tools(" in code for code in mock.codes
        )
        exact = any("tools.write(" in code for code in mock.codes)
        workspace = (arm_root / "out.txt").is_file() and (arm_root / "out.txt").read_text(encoding="utf-8") == "real-smoke"
        expected_requests = 4 if arm == "stable" else 2
        passed = prefix_stable and exact and workspace and len(metadata) == expected_requests
        passed = passed and discovery == (arm == "stable")
        return {
            "passed": passed, "requests": len(metadata), "discovery": discovery,
            "exact_target_invocation": exact, "prefix_stable": prefix_stable,
            "workspace_verified": workspace,
        }
    finally:
        mock.shutdown()
        mock.server_close()


def run_real_smoke(output):
    """Mount both real presets and prove hidden write end to end, offline."""
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    if not DSH_BIN.is_file() or not (PROJECT_ROOT / "lib" / "index.mjs").is_file():
        raise RuntimeError("Build the plugin and install the pinned DSH dependency first")
    arms = {arm: _run_arm(arm, output) for arm in ("ptc", "stable")}
    report = {
        "passed": all(result["passed"] for result in arms.values()),
        "zero_billable_calls": True, "real_headless": True,
        "compaction_exercised": False, "arms": arms,
    }
    (output / "report.json").write_text(json.dumps(report, indent=2) + chr(10), encoding="utf-8")
    if not report["passed"]:
        raise RuntimeError("Real micro smoke failed; see " + str(output / "report.json"))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(EVAL_DIR / "runs" / "micro-real-smoke"))
    args = parser.parse_args(argv)
    print(json.dumps(run_real_smoke(args.out), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
