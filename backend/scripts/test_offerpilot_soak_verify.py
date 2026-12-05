"""Offline shell verifier tests; no model, HTTP server or GPU process is started."""

import json
import os
import socket
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("offerpilot_gpu_soak.sh")


def invoke(*args, env=None):
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env={**os.environ, "OFFERPILOT_GPU_SOAK_ALLOW_LIVE": "", **(env or {})}, timeout=5)


def test_preflight_never_starts_services_and_rejects_occupied_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        result = invoke("--preflight", env={"OFFERPILOT_SOAK_BACKEND_URL": f"http://127.0.0.1:{port}"})
        assert result.returncode != 0
        assert "occupied" in result.stderr
    assert invoke("--preflight", env={"OFFERPILOT_SOAK_BACKEND_URL": f"http://127.0.0.1:{port}"}).returncode == 0


@pytest.mark.parametrize("url", ["http://127.0.0.1:8081", "http://127.0.0.1:3000", "http://example.com:18081", "http://localhost:18081", "http://127.0.0.1:18081/path", "http://127.0.0.1:1", "http://u:p@127.0.0.1:18081"])
def test_preflight_rejects_shared_or_unpinned_target(url):
    result = invoke("--preflight", env={"OFFERPILOT_SOAK_BACKEND_URL": url})
    assert result.returncode != 0
    assert "target" in result.stderr


def test_default_execution_requires_live_opt_in():
    assert "ALLOW_LIVE=1" in invoke().stderr


def test_shell_verifies_terminal_chat_not_just_http_200(tmp_path):
    path = tmp_path / "response"
    text = 'data: {"type":"text_delta","content":"A real answer."}\n\n'
    done = 'data: {"type":"done"}\n\ndata: [DONE]\n\n'
    path.write_text(text + done)
    assert invoke("--verify", "chat", str(path)).returncode == 0
    for body in (text, done, text + 'data: {"type":"error"}\n\n' + done, text + done + text):
        path.write_text(body)
        assert invoke("--verify", "chat", str(path)).returncode != 0


@pytest.mark.parametrize(
    ("kind", "valid"),
    [
        ("health", {"service": "offerpilot-python", "version": "0.4.2", "live": True, "ready": True, "modelConfigured": True}),
        ("resume", {"overallScore": 70, "summary": "Grounded review", "diagnosis": [{"section": "Experience", "score": 70, "evidence": ["Owned API"]}]}),
        ("answer", {"state": "completed", "reportReady": True, "progress": {"answered": 1, "target": 1}, "nextQuestion": None, "feedback": {"score": 70}}),
        ("report", {"overallScore": 70, "summary": "Grounded report"}),
    ],
)
def test_shell_rejects_invalid_json_results(tmp_path, kind, valid):
    path = tmp_path / "response.json"
    path.write_text(json.dumps(valid))
    assert invoke("--verify", kind, str(path)).returncode == 0
    for body in ({}, {"error": "private provider failure"}, {**valid, "error": "failed"}):
        path.write_text(json.dumps(body))
        result = invoke("--verify", kind, str(path))
        assert result.returncode != 0
        assert "private provider failure" not in result.stderr


def test_socket_owner_requires_actual_descendant_listener():
    from offerpilot_soak_verify import assert_owned_listener

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        assert_owned_listener(port, os.getpid())
        with pytest.raises(ValueError):
            assert_owned_listener(port, 99999999)
