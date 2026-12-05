"""Private-data-free, offline-testable GPU harness acceptance checks (Linux)."""

import json
import os
import re
import socket
import sys
from pathlib import Path


def target_port(url: str) -> int:
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{3,4})", url)
    if not match or not 1024 <= int(match[1]) <= 65535 or int(match[1]) in {3000, 8081}:
        raise ValueError("target must be an isolated explicit loopback URL")
    return int(match[1])


def assert_free(port: int) -> None:
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            raise ValueError("target port is occupied") from None


def owned_pids(root: int) -> set[int]:
    children = {}
    for process in Path("/proc").iterdir():
        if not process.name.isdigit():
            continue
        try:
            fields = (process / "stat").read_text().rsplit(")", 1)[1].split()
            children.setdefault(int(fields[1]), []).append(int(process.name))
        except (OSError, ValueError, IndexError):
            continue
    owned, pending = set(), [root]
    while pending:
        pid = pending.pop()
        if pid not in owned:
            owned.add(pid)
            pending.extend(children.get(pid, ()))
    return owned


def assert_owned_listener(port: int, root: int) -> None:
    inodes = set()
    for row in Path("/proc/net/tcp").read_text().splitlines()[1:]:
        fields = row.split()
        if fields[1] == f"0100007F:{port:04X}" and fields[3] == "0A":
            inodes.add(fields[9])
    if not inodes:
        raise ValueError("owned loopback listener is missing")
    for pid in owned_pids(root):
        try:
            for descriptor in Path(f"/proc/{pid}/fd").iterdir():
                try:
                    if os.readlink(descriptor) in {f"socket:[{inode}]" for inode in inodes}:
                        return
                except OSError:
                    continue
        except OSError:
            continue
    raise ValueError("target listener does not belong to the started process")


def verify(kind: str, text: str) -> None:
    if kind == "chat":
        done = sentinel = False
        content = ""
        for frame in text.replace("\r\n", "\n").strip().split("\n\n"):
            if sentinel:
                raise ValueError("data after final sentinel")
            data = "\n".join(line[5:].lstrip() for line in frame.splitlines() if line.startswith("data:"))
            if data == "[DONE]":
                if not done:
                    raise ValueError("missing done event")
                sentinel = True
                continue
            event = json.loads(data)
            if done or event.get("type") == "error":
                raise ValueError("failed chat stream")
            if event.get("type") == "text_delta":
                content += event["content"]
            elif event.get("type") == "done":
                done = True
            elif event.get("type") not in {"session", "thinking_delta"}:
                raise ValueError("invalid chat event")
        if not done or not sentinel or not content.strip() or "模拟回复" in content:
            raise ValueError("incomplete chat stream")
        return
    body = json.loads(text)
    if not isinstance(body, dict) or "error" in body:
        raise ValueError("failed JSON result")
    if kind == "health":
        valid = body.get("service") == "offerpilot-python" and body.get("version") == "0.4.2" and all(body.get(field) is True for field in ("live", "ready", "modelConfigured"))
    elif kind in {"resume", "report"}:
        valid = type(body.get("overallScore")) is int and 0 <= body["overallScore"] <= 100 and bool(body.get("summary", "").strip())
        if kind == "resume":
            valid = valid and bool(body.get("diagnosis")) and all(section.get("section") and isinstance(section.get("evidence"), list) for section in body["diagnosis"])
    elif kind == "answer":
        valid = (
            body.get("state") == "completed"
            and body.get("reportReady") is True
            and body.get("nextQuestion") is None
            and body.get("progress", {}).get("answered") == 1
            and body["progress"].get("target") == 1
            and type(body.get("feedback", {}).get("score")) is int
        )
    elif kind == "start":
        valid = body.get("state") == "questioning" and body.get("progress", {}).get("target") == 1 and body["progress"].get("answered") == 0 and body.get("question", {}).get("text", "").strip()
        valid = valid and all(re.fullmatch(r"[\w-]{1,128}", value, re.ASCII) for value in (body.get("interviewId", ""), body.get("question", {}).get("id", "")))
    else:
        raise ValueError("unknown verification kind")
    if not valid:
        raise ValueError("invalid result contract")


def main(argv: list[str]) -> int:
    try:
        if argv[0] == "target":
            port = target_port(argv[1])
            assert_free(port)
            print(port)
        elif argv[0] == "owned":
            assert_owned_listener(target_port(argv[1]), int(argv[2]))
        elif argv[0] == "pids":
            print("\n".join(str(pid) for pid in sorted(owned_pids(int(argv[1])))))
        else:
            path = Path(argv[1])
            if path.stat().st_size > 32 << 20:
                raise ValueError("response exceeds limit")
            verify(argv[0], path.read_text())
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        # Never print an exception or response: they may contain private data.
        message = "target invalid or port occupied" if argv and argv[0] == "target" else "response or owned-process verification failed"
        print(f"GPU soak failed: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
