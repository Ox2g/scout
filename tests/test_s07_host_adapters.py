import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.host_adapters import SOURCE_KINDS, TARGET_HOSTS, probe_host_capability, verify_all_hosts


class TestS07HostAdapters(unittest.TestCase):
    def test_four_target_hosts_defined_and_verified_against_isolated_cli(self) -> None:
        self.assertEqual(set(TARGET_HOSTS), {"codex", "workbuddy", "deepseek-harness", "antigravity"})
        repo_root = Path(__file__).resolve().parent.parent

        with tempfile.TemporaryDirectory() as tmp:
            report = verify_all_hosts(
                repo_root=repo_root,
                work_dir=Path(tmp),
            )
            for host in TARGET_HOSTS:
                self.assertEqual(len(list((Path(tmp) / f"verify-{host}" / "vault" / "Clippings").glob("*.md"))), 4)

        self.assertEqual(len(report["hosts"]), 4)
        for host in report["hosts"]:
            self.assertTrue(host["cli_write_ok"])
            self.assertEqual(host["capability"]["skill_discovery"], "not_verified")
            self.assertEqual(host["capability"]["browser_access"], "not_verified")
            self.assertEqual(set(host["sources"]), set(SOURCE_KINDS))
            for source in host["sources"].values():
                self.assertEqual(source["status"], "cli_only")
                self.assertEqual(source["live_source"], "not_verified")
                self.assertIn("--html-file", source["recovery_method"])

    def test_finds_desktop_apps_and_reports_repo_skill_as_a_file_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            for name in ("WorkBuddy.app", "DeepSeek Harness.app"):
                app = home / "Applications" / name / "Contents"
                app.mkdir(parents=True)
                (app / "Info.plist").touch()
            repo = home / "repo"
            skill = repo / "skills" / "scout-clip" / "SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.touch()
            with (
                patch("core.host_adapters.shutil.which", return_value=None),
                patch.object(Path, "home", return_value=home),
                patch.object(Path, "expanduser", lambda path: home / path.relative_to("~")),
            ):
                for host in ("workbuddy", "deepseek-harness"):
                    cap = probe_host_capability(host, repo)
                    self.assertIsNotNone(cap.app_path)
                    self.assertIsNone(cap.cli_path)
                    self.assertEqual(cap.repo_skill_path, str(skill))
                    self.assertIsNone(cap.host_skill_path)
                    self.assertEqual(cap.skill_discovery, "not_verified")
                    self.assertEqual(cap.browser_access, "not_verified")


if __name__ == "__main__":
    unittest.main()
