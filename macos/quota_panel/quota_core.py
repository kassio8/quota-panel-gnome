# SPDX-License-Identifier: GPL-2.0-or-later
"""Codex app-server reader for the macOS menu-bar app."""

from __future__ import annotations

import json
import os
import signal
import selectors
import subprocess
import sys
import time
from typing import Mapping, Optional, Sequence

from .locator import child_environment

MAX_RESPONSE_BYTES = 1024 * 1024


class QueryCancelled(Exception):
    """The owning application is shutting down this quota query."""


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def normalize_rate_limits(result, checked_at):
    if not isinstance(result, dict):
        raise ValueError("Invalid rate limit response")
    multi = result.get("rateLimitsByLimitId")
    if isinstance(multi, dict):
        snapshots = list(multi.items())
    else:
        legacy = result.get("rateLimits")
        snapshots = [(legacy.get("limitId") or "codex", legacy)] if isinstance(legacy, dict) else []
    buckets = []
    for bucket_id, snapshot in snapshots:
        if not isinstance(snapshot, dict):
            continue
        windows = []
        for slot in ("primary", "secondary"):
            window = snapshot.get(slot)
            if not isinstance(window, dict):
                continue
            duration = window.get("windowDurationMins")
            used = window.get("usedPercent")
            resets = window.get("resetsAt")
            windows.append({
                "durationMinutes": duration if isinstance(duration, int) and not isinstance(duration, bool) and duration > 0 else None,
                "usedPercent": used if _number(used) and 0 <= used <= 100 else None,
                "resetsAt": resets if isinstance(resets, int) and not isinstance(resets, bool) and resets > 0 else None,
            })
        if not windows:
            continue
        windows.sort(key=lambda entry: entry["durationMinutes"] or float("inf"))
        name = snapshot.get("limitName")
        if not isinstance(name, str) or not name.strip():
            name = "Codex" if bucket_id == "codex" else str(bucket_id)
        buckets.append({"id": str(bucket_id), "name": name, "windows": windows})
    buckets.sort(key=lambda entry: (entry["id"] != "codex", entry["name"].lower()))
    has_usage = any(window["usedPercent"] is not None for bucket in buckets for window in bucket["windows"])
    quota = {
        "status": "ok" if has_usage else "unavailable",
        "checkedAt": checked_at,
        "ordinaryUsageAllowed": result.get("ordinaryUsageAllowed") if isinstance(result.get("ordinaryUsageAllowed"), bool) else None,
        "buckets": buckets,
    }
    if not has_usage:
        quota["message"] = "O Codex não informou percentuais de cota"
    return quota


def _send(process, message):
    process.stdin.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
    process.stdin.flush()


def _response(process, request_id, deadline, pending, cancel_event=None):
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise QueryCancelled("Quota query cancelled")
            if b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                if not line:
                    continue
                message = json.loads(line)
                if not isinstance(message, dict) or message.get("id") != request_id:
                    continue
                if "error" in message:
                    error = message["error"]
                    raise RuntimeError(error.get("message", "RPC error") if isinstance(error, dict) else "RPC error")
                if "result" not in message:
                    raise ValueError("Codex response has no result")
                return message["result"], pending
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Codex did not answer in time")
            wait_for = min(remaining, 0.1) if cancel_event is not None else remaining
            if not selector.select(wait_for):
                continue
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                raise RuntimeError("Codex app server closed the connection")
            pending += chunk
            if len(pending) > MAX_RESPONSE_BYTES:
                raise ValueError("Codex response is too large")


def _stop_process_group(process):
    """Stop only the session/process group created for this query."""
    process_group = process.pid  # start_new_session makes the child its leader.
    try:
        os.killpg(process_group, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        # Still reap the direct child; callers will not signal any unrelated PID.
        if process.poll() is None:
            process.terminate()
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process_group, signal.SIGKILL)
        except ProcessLookupError:
            pass
        # SIGKILL is not a guarantee that a process stuck in the kernel
        # has exited. Keep the owning worker alive until reaping succeeds;
        # check at bounded intervals and report a prolonged wait once.
        warned = False
        while True:
            try:
                process.wait(timeout=1)
                return
            except subprocess.TimeoutExpired:
                if not warned:
                    print("Quota Panel: aguardando o encerramento do processo próprio após SIGKILL.", file=sys.stderr)
                    warned = True
    # A CLI may exit on TERM while a descendant remains in its private group.
    try:
        os.killpg(process_group, 0)
    except ProcessLookupError:
        return
    try:
        os.killpg(process_group, signal.SIGKILL)
    except ProcessLookupError:
        pass


def read_quota(command: Sequence[str], env: Optional[Mapping[str, str]] = None,
               timeout_seconds=15, cancel_event=None):
    process = None
    try:
        if cancel_event is not None and cancel_event.is_set():
            raise QueryCancelled("Quota query cancelled")
        process = subprocess.Popen(command, env=dict(env) if env is not None else None,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
        deadline = time.monotonic() + timeout_seconds
        _send(process, {"id": 1, "method": "initialize", "params": {"clientInfo": {
            "name": "codex_macos_quota", "title": "Codex macOS Quota", "version": "0.1.0"}}})
        _, pending = _response(process, 1, deadline, b"", cancel_event)
        _send(process, {"method": "initialized", "params": {}})
        _send(process, {"id": 2, "method": "account/rateLimits/read"})
        result, _ = _response(process, 2, deadline, pending, cancel_event)
        return normalize_rate_limits(result, int(time.time()))
    finally:
        if process is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
            _stop_process_group(process)
            try:
                process.stdout.close()
            except OSError:
                pass


def query_quota(binary: Optional[str], environ=None, cancel_event=None):
    if not binary:
        return {"status": "error", "message": "Codex CLI não encontrado; configure o caminho em config.json", "buckets": []}
    try:
        return read_quota([binary, "app-server"], env=child_environment(binary, environ=environ),
                          cancel_event=cancel_event)
    except TimeoutError:
        message = "Tempo esgotado ao consultar o Codex"
    except QueryCancelled:
        return {"status": "unavailable", "message": "Consulta encerrada.", "buckets": []}
    except (OSError, ValueError, RuntimeError) as error:
        message = "Entre na sua assinatura pelo Codex CLI" if "auth" in str(error).lower() else "Não foi possível ler a cota do Codex"
    return {"status": "error", "message": message, "buckets": []}
