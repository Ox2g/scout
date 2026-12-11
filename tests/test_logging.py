import concurrent.futures
import datetime as dt
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.logging_utils import ScoutLogger, generate_trace_id, redact_value


class TestLoggingContract(unittest.TestCase):
    def test_default_utc_timestamp_and_rotation_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs" / "app"
            fixed_now = dt.datetime(2026, 12, 11, 23, 30, 0, tzinfo=dt.timezone.utc)
            logger = ScoutLogger(log_dir=log_dir, clock=lambda: fixed_now)
            trace_id = logger.start_operation("scanner", "scan_vault", fields={"vault": "synthetic"})
            logger.end_operation("scanner", "scan_vault", trace_id=trace_id, status="success", duration_ms=12)

            log_file = log_dir / "app-2026-12-11.log"
            self.assertTrue(log_file.exists())
            lines = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(lines), 2)
            self.assertTrue(lines[0]["timestamp"].endswith("+00:00"))
            self.assertEqual(lines[0]["traceId"], trace_id)
            self.assertEqual(lines[0]["status"], "start")
            self.assertEqual(lines[1]["status"], "success")
            self.assertEqual(lines[1]["durationMs"], 12)
            self.assertEqual(lines[1]["traceId"], trace_id)

    def test_explicit_timezone_override_only_changes_rotation_partition(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs" / "app"
            # 2026-12-11 20:00 UTC is 2026-12-12 04:00 Asia/Shanghai
            fixed_now = dt.datetime(2026, 12, 11, 20, 0, 0, tzinfo=dt.timezone.utc)
            logger = ScoutLogger(log_dir=log_dir, timezone_name="Asia/Shanghai", clock=lambda: fixed_now)
            tid = generate_trace_id()
            logger.log("cli", "clip_url", "error", "fetch failed", trace_id=tid, duration_ms=45, error_code="FETCH_BLOCKED")

            log_file = log_dir / "app-2026-12-12.log"
            self.assertTrue(log_file.exists())
            record = json.loads(log_file.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(record["timestamp"], "2026-12-11T20:00:00+00:00")
            self.assertEqual(record["errorCode"], "FETCH_BLOCKED")
            self.assertEqual(record["durationMs"], 45)

    def test_retention_keeps_seven_days_and_ignores_unknown_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs" / "app"
            log_dir.mkdir(parents=True)
            # Current day: 2026-12-11 -> keep 12-05..12-11 (7 days), delete 12-04 and earlier
            for day in ("2026-12-03", "2026-12-04", "2026-12-05", "2026-12-10", "2026-12-11"):
                (log_dir / f"app-{day}.log").write_text("{}\n", encoding="utf-8")
            unknown_file = log_dir / "keep-me.txt"
            unknown_file.write_text("important", encoding="utf-8")
            bad_date = log_dir / "app-not-a-date.log"
            bad_date.write_text("x", encoding="utf-8")

            fixed_now = dt.datetime(2026, 12, 11, 10, 0, 0, tzinfo=dt.timezone.utc)
            ScoutLogger(log_dir=log_dir, retention_days=7, clock=lambda: fixed_now)

            self.assertFalse((log_dir / "app-2026-12-03.log").exists())
            self.assertFalse((log_dir / "app-2026-12-04.log").exists())
            self.assertTrue((log_dir / "app-2026-12-05.log").exists())
            self.assertTrue((log_dir / "app-2026-12-10.log").exists())
            self.assertTrue((log_dir / "app-2026-12-11.log").exists())
            self.assertTrue(unknown_file.exists())
            self.assertTrue(bad_date.exists())

    def test_recursive_secret_redaction(self) -> None:
        raw = {
            "api_key": "sk-secret-123",
            "nested": {
                "Authorization": "Bearer super-secret-token",
                "cookie": "session=abc123",
                "safe": "hello",
            },
            "error": "failed with Bearer xyz987 and password=hunter2",
        }
        redacted = redact_value(raw)
        self.assertEqual(redacted["api_key"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["Authorization"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["cookie"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["safe"], "hello")
        self.assertNotIn("xyz987", redacted["error"])
        self.assertNotIn("hunter2", redacted["error"])

    def test_quoted_secret_is_redacted_in_records_and_messages(self) -> None:
        text = """failed password='fixture with spaces' and "api_key": """ + json.dumps('fixture with "quotes"')
        with tempfile.TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            logger = ScoutLogger(log_dir=tmp, stderr=stderr)
            logger.log("cli", "clip", "error", text, fields={"detail": text})
            record = json.loads(next(Path(tmp).glob("app-*.log")).read_text(encoding="utf-8"))
            for value in (record["message"], record["fields"]["detail"]):
                self.assertNotIn("fixture", value)
                self.assertEqual(value.count("[REDACTED]"), 2)
            self.assertEqual(stderr.getvalue(), "")

    def test_serialization_failure_preserves_trace_and_following_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            logger = ScoutLogger(log_dir=tmp, stderr=stderr)
            trace = logger.start_operation("cli", "clip", trace_id="synthetic-trace", fields={"date": dt.date(2026, 12, 12)})
            self.assertEqual(trace, "synthetic-trace")
            self.assertIn("scout-log-error", stderr.getvalue())
            logger.end_operation("cli", "clip", trace_id=trace, status="success", duration_ms=1)
            record = json.loads(next(Path(tmp).glob("app-*.log")).read_text(encoding="utf-8"))
            self.assertEqual(record["traceId"], trace)

    def test_concurrent_jsonl_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs" / "app"
            fixed_now = dt.datetime(2026, 12, 11, 12, 0, 0, tzinfo=dt.timezone.utc)
            logger = ScoutLogger(log_dir=log_dir, clock=lambda: fixed_now)

            def write_one(i: int) -> None:
                logger.log("worker", "task", "success", f"done {i}", trace_id=f"t-{i}", duration_ms=i)

            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(write_one, range(40)))

            lines = (log_dir / "app-2026-12-11.log").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 40)
            parsed = [json.loads(line) for line in lines]
            self.assertEqual(len({p["traceId"] for p in parsed}), 40)

    def test_write_failure_degrades_gracefully_without_raising(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs" / "app"
            stderr_buf = io.StringIO()
            logger = ScoutLogger(log_dir=log_dir, stderr=stderr_buf)
            with mock.patch("builtins.open", side_effect=OSError("disk full")):
                # Must not raise
                logger.log("cli", "save", "success", "saved", trace_id="t-1", duration_ms=3)
            self.assertIn("scout-log-error", stderr_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
