"""Structured JSONL logging and trace propagation for Scout."""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import re
import sys
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, TextIO
from zoneinfo import ZoneInfo

_SENSITIVE_KEYS = r"api[_-]?key|token|authorization|bearer|cookie|password|passwd|secret|encryption[_-]?key|dsn|credential"
_SENSITIVE_KEY_RE = re.compile(_SENSITIVE_KEYS, re.IGNORECASE)

_SECRET_ASSIGNMENT_RE = re.compile(
    rf"""(?<![\w-])(?P<prefix>["']?[\w-]*(?:{_SENSITIVE_KEYS})[\w-]*["']?\s*[=:]\s*)"""
    r"""(?:"(?:\\.|[^"\\])*(?:"|$)|'(?:\\.|[^'\\])*(?:'|$)|(?:Bearer\s+)?[^\s,;&"'<>]+)""",
    re.IGNORECASE | re.DOTALL,
)
_BEARER_RE = re.compile(r"(Bearer\s+)[^\s,;\"']+", re.IGNORECASE)
_URI_CREDENTIAL_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:\s/@]+:)[^@\s/]+(@)")

_LOG_FILE_RE = re.compile(r"^app-(\d{4}-\d{2}-\d{2})\.log$")


def generate_trace_id() -> str:
    return uuid.uuid4().hex


def utc_now_iso(now: dt.datetime | None = None) -> str:
    current = now or dt.datetime.now(dt.timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=dt.timezone.utc)
    return current.astimezone(dt.timezone.utc).isoformat()


def _redact_string(value: str) -> str:
    value = _SECRET_ASSIGNMENT_RE.sub(r"\g<prefix>[REDACTED]", value)
    value = _BEARER_RE.sub(r"\1[REDACTED]", value)
    return _URI_CREDENTIAL_RE.sub(r"\1[REDACTED]\2", value)


def redact_value(value: Any) -> Any:
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _SENSITIVE_KEY_RE.search(key_str):
                redacted[key_str] = "[REDACTED]"
            else:
                redacted[key_str] = redact_value(v)
        return redacted
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        return _redact_string(value)
    return value


class ScoutLogger:
    """Thread-safe and process-safe daily-rotated JSONL logger."""

    def __init__(
        self,
        log_dir: Path | str | None = None,
        timezone_name: str | None = None,
        retention_days: int | None = None,
        clock: Callable[[], dt.datetime] | None = None,
        stderr: TextIO | None = None,
    ) -> None:
        env_dir = os.environ.get("SCOUT_LOG_DIR")
        self.log_dir = Path(log_dir) if log_dir is not None else Path(env_dir or "runtime/logs/app")
        tz_name = timezone_name or os.environ.get("SCOUT_LOG_TIMEZONE") or "UTC"
        self.tz = dt.timezone.utc if tz_name.upper() == "UTC" else ZoneInfo(tz_name)
        env_ret = os.environ.get("SCOUT_LOG_RETENTION_DAYS")
        days = retention_days if retention_days is not None else (int(env_ret) if env_ret else 7)
        if days < 1:
            raise ValueError("retention_days must be a positive integer")
        self.retention_days = days
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self._stderr = stderr if stderr is not None else sys.stderr
        self._lock = threading.Lock()
        self._last_cleanup_date: dt.date | None = None
        self._init_and_cleanup()

    def _current_utc(self) -> dt.datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=dt.timezone.utc)
        return now.astimezone(dt.timezone.utc)

    def _partition_date(self, now_utc: dt.datetime) -> dt.date:
        return now_utc.astimezone(self.tz).date()

    def _emit_stderr_error(self, message: str) -> None:
        try:
            self._stderr.write(f"scout-log-error: {_redact_string(message)}\n")
        except Exception:
            pass

    def _init_and_cleanup(self) -> None:
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self._cleanup_if_needed(self._partition_date(self._current_utc()))
        except Exception as exc:
            self._emit_stderr_error(f"init failed ({type(exc).__name__})")

    def _cleanup_if_needed(self, current_day: dt.date) -> None:
        if self._last_cleanup_date == current_day:
            return
        self._last_cleanup_date = current_day
        cutoff = current_day - dt.timedelta(days=self.retention_days - 1)
        try:
            if not self.log_dir.exists():
                return
            for entry in self.log_dir.iterdir():
                if not entry.is_file():
                    continue
                match = _LOG_FILE_RE.match(entry.name)
                if not match:
                    continue
                try:
                    file_date = dt.date.fromisoformat(match.group(1))
                except ValueError:
                    continue
                if file_date < cutoff:
                    entry.unlink(missing_ok=True)
        except Exception as exc:
            self._emit_stderr_error(f"cleanup failed ({type(exc).__name__})")

    def resolve_trace_id(self, trace_id: str | None = None) -> str:
        if trace_id and trace_id.strip():
            return trace_id.strip()
        env_tid = os.environ.get("SCOUT_TRACE_ID", "").strip()
        return env_tid or generate_trace_id()

    def log(
        self,
        module: str,
        operation: str,
        status: str,
        message: str,
        *,
        level: str | None = None,
        trace_id: str | None = None,
        duration_ms: int | None = None,
        error_code: str | None = None,
        fields: dict[str, Any] | None = None,
    ) -> str:
        resolved_trace_id = self.resolve_trace_id(trace_id)
        try:
            now_utc = self._current_utc()
            partition_day = self._partition_date(now_utc)
            record: dict[str, Any] = {
                "timestamp": now_utc.isoformat(),
                "level": level or ("ERROR" if status in ("error", "timeout") else "INFO"),
                "traceId": resolved_trace_id,
                "module": module,
                "operation": operation,
                "status": status,
                "message": _redact_string(message),
            }
            if duration_ms is not None:
                record["durationMs"] = max(0, int(duration_ms))
            if error_code is not None:
                record["errorCode"] = error_code
            if fields:
                record["fields"] = redact_value(fields)

            line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            target_file = self.log_dir / f"app-{partition_day.isoformat()}.log"
            with self._lock:
                self._cleanup_if_needed(partition_day)
                self.log_dir.mkdir(parents=True, exist_ok=True)
                with open(target_file, "a", encoding="utf-8") as fh:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                    try:
                        fh.write(line)
                        fh.flush()
                    finally:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except Exception as exc:
            self._emit_stderr_error(f"record failed ({type(exc).__name__})")
        return resolved_trace_id

    def start_operation(
        self,
        module: str,
        operation: str,
        *,
        trace_id: str | None = None,
        message: str = "operation started",
        fields: dict[str, Any] | None = None,
    ) -> str:
        return self.log(module, operation, "start", message, trace_id=trace_id, fields=fields)

    def end_operation(
        self,
        module: str,
        operation: str,
        *,
        trace_id: str,
        status: str,
        duration_ms: int,
        message: str = "operation finished",
        error_code: str | None = None,
        fields: dict[str, Any] | None = None,
    ) -> str:
        return self.log(
            module,
            operation,
            status,
            message,
            trace_id=trace_id,
            duration_ms=duration_ms,
            error_code=error_code,
            fields=fields,
        )
