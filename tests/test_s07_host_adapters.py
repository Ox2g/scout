import tempfile
import unittest
from pathlib import Path

from core.host_adapters import TARGET_HOSTS, HostCapability, verify_all_hosts


class TestS07HostAdapters(unittest.TestCase):
    def test_four_target_hosts_defined_and_verified_against_isolated_cli(self) -> None:
        self.assertEqual(set(TARGET_HOSTS), {"codex", "workbuddy", "deepseek-harness", "antigravity"})
        repo_root = Path(__file__).resolve().parent.parent

        with tempfile.TemporaryDirectory() as tmp:
            # Simulate mixed host capabilities: antigravity has browser, deepseek-harness lacks browser
            custom_caps = {
                "codex": HostCapability(host="codex", installed=True, skill_discovered=True, has_browser=True, has_local_cli=True),
                "workbuddy": HostCapability(host="workbuddy", installed=False, skill_discovered=False, has_browser=False, has_local_cli=True),
                "deepseek-harness": HostCapability(host="deepseek-harness", installed=True, skill_discovered=True, has_browser=False, has_local_cli=True),
                "antigravity": HostCapability(host="antigravity", installed=True, skill_discovered=True, has_browser=True, has_local_cli=True),
            }
            report = verify_all_hosts(
                repo_root=repo_root,
                work_dir=Path(tmp),
                capability_override=custom_caps,
            )

        self.assertEqual(len(report["hosts"]), 4)
        by_host = {h["host"]: h for h in report["hosts"]}

        # Antigravity & Codex pass unified CLI write and all 4 source paths
        self.assertTrue(by_host["antigravity"]["cli_write_ok"])
        self.assertEqual(by_host["antigravity"]["sources"]["wechat"]["status"], "passed")
        self.assertEqual(by_host["codex"]["sources"]["x_article"]["status"], "passed")

        # DeepSeek Harness passes webpage + CLI write, but explicitly reports missing browser for WeChat/X with recovery steps
        ds = by_host["deepseek-harness"]
        self.assertTrue(ds["cli_write_ok"])
        self.assertEqual(ds["sources"]["webpage"]["status"], "passed")
        self.assertEqual(ds["sources"]["wechat"]["status"], "blocked")
        self.assertIn("浏览器", ds["sources"]["wechat"]["blocked_reason"])
        self.assertIn("--html-file", ds["sources"]["wechat"]["recovery_method"])

        # Uninstalled host reports clear blocked_reason and skill installation recovery
        wb = by_host["workbuddy"]
        self.assertEqual(wb["sources"]["wechat"]["status"], "blocked")
        self.assertTrue(wb["recovery_steps"])


if __name__ == "__main__":
    unittest.main()
