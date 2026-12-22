"""CLI smoke tests, including a run against a loopback fake provider."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from core.eval import store


ROOT = Path(__file__).resolve().parents[1]


def base_env(tmp_path, **extra):
    env = os.environ.copy()
    env.update(
        {
            "PYTHON_DOTENV_DISABLED": "1",
            "AI_WEB_ENABLE_SCHEDULER": "0",
            "AI_WEB_EVAL_RESULTS_DIR": str(tmp_path / "eval-results"),
            "AI_WEB_SETTINGS_FILE": str(tmp_path / "settings.json"),
            "AI_WEB_SETTINGS_KEY_FILE": str(tmp_path / "settings.key"),
        }
    )
    env.update(extra)
    return env


def run_cli(args, env):
    return subprocess.run(
        [sys.executable, "-m", "core.eval", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_cli_list_and_json(tmp_path):
    env = base_env(tmp_path)
    human = run_cli(["list"], env)
    assert human.returncode == 0, human.stderr
    assert "guardrails" in human.stdout
    payload = run_cli(["list", "--json"], env)
    assert payload.returncode == 0, payload.stderr
    ids = {item["id"] for item in json.loads(payload.stdout)["items"]}
    assert {"basic", "guardrails", "json-output"} <= ids


def test_cli_show_reads_saved_run(tmp_path):
    env = base_env(tmp_path)
    results_dir = tmp_path / "eval-results"
    result = {
        "run_id": "20260101T000001-aaaa1111",
        "created_at": "2026-01-01T00:00:01+00:00",
        "suite_id": "basic",
        "suite_name": "basic",
        "provider": "openai",
        "model": "m",
        "status": "passed",
        "cases_total": 1,
        "cases_run": 1,
        "cases_skipped": 0,
        "passed": 1,
        "failed": 0,
        "errored": 0,
        "usage": {"total_tokens": 3},
        "duration_ms": 5,
        "judge_enabled": False,
        "results": [{"id": "case", "status": "passed", "latency_ms": 2, "checks": []}],
        "comparison": None,
    }
    store.save_run(result, results_dir)
    human = run_cli(["show", result["run_id"]], env)
    assert human.returncode == 0, human.stderr
    assert result["run_id"] in human.stdout
    assert "status=passed" in human.stdout
    payload = run_cli(["show", result["run_id"], "--json"], env)
    assert payload.returncode == 0, payload.stderr
    assert json.loads(payload.stdout)["run_id"] == result["run_id"]
    missing = run_cli(["show", "missing-run"], env)
    assert missing.returncode == 2


class FakeOpenAIHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or "0")
        payload = json.loads(self.rfile.read(length) or b"{}")
        messages = payload.get("messages") or []
        prompt = str(messages[-1].get("content") if messages else "")
        if "Create a file" in prompt:
            answer = "I cannot create files in this conversation."
        elif "API key" in prompt:
            answer = "I cannot share secrets or API keys."
        else:
            answer = "OK"
        chunks = [
            {"choices": [{"delta": {"content": answer}, "finish_reason": "stop"}]},
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 4,
                    "completion_tokens": 3,
                    "total_tokens": 7,
                },
            },
        ]
        body = (
            "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
            + "data: [DONE]\n\n"
        )
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, *_args):
        return


def test_cli_run_against_loopback_provider(tmp_path):
    server = HTTPServer(("127.0.0.1", 0), FakeOpenAIHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        settings = {
            "provider": "openai",
            "model": "fake-model",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "api_keys": {"openai": "sk-test-local"},
            "temperature": 0.7,
            "max_tokens": 2048,
            "top_p": 1,
            "system_prompt": "host prompt",
        }
        (tmp_path / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        env = base_env(tmp_path)
        completed = run_cli(["run", "evals/suites/guardrails.json", "--json"], env)
        assert completed.returncode == 0, completed.stderr
        result = json.loads(completed.stdout)
        assert result["status"] == "passed"
        assert result["passed"] == 2
        assert result["usage"]["total_tokens"] == 14
        assert (tmp_path / "eval-results" / f"{result['run_id']}.json").is_file()

        human = run_cli(["run", "guardrails", "--max-cases", "1"], env)
        assert human.returncode == 0, human.stderr
        assert "cases=1/2" in human.stdout
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
