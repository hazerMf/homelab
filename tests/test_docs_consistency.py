"""Documentation and systemd template consistency tests."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent


class TestDocsConsistency(unittest.TestCase):
    def test_all_services_documented_in_services_md(self) -> None:
        services_doc = (REPO_DIR / "docs" / "services.md").read_text(encoding="utf-8").lower()
        pattern = re.compile(r"^\s*container_name:\s*([a-zA-Z0-9_-]+)\s*$", re.MULTILINE)
        for compose_file in (REPO_DIR / "stacks").glob("*/compose.yaml"):
            for name in pattern.findall(compose_file.read_text(encoding="utf-8")):
                self.assertIn(
                    name.lower(),
                    services_doc,
                    f"Container '{name}' from {compose_file.relative_to(REPO_DIR)} is missing from docs/services.md",
                )

    def test_markdown_relative_links_exist(self) -> None:
        link_pattern = re.compile(r"\[[^\]]+\]\((\./[^)#]+)\)")
        for md_name in ("README.md", "AGENTS.md"):
            md_path = REPO_DIR / md_name
            text = md_path.read_text(encoding="utf-8")
            for rel_target in link_pattern.findall(text):
                target = (md_path.parent / rel_target).resolve()
                self.assertTrue(
                    target.exists(),
                    f"Broken relative link '{rel_target}' in {md_name}",
                )

    def test_systemd_units_reference_existing_scripts(self) -> None:
        exec_pattern = re.compile(r"^ExecStart=(?:/usr/bin/env bash )?__REPO_DIR__/(.+)$", re.MULTILINE)
        for unit in (REPO_DIR / "systemd").glob("*.service"):
            text = unit.read_text(encoding="utf-8")
            matches = exec_pattern.findall(text)
            self.assertTrue(matches, f"{unit.name} has no ExecStart=__REPO_DIR__/...")
            for rel_script in matches:
                script_path = REPO_DIR / rel_script.strip()
                self.assertTrue(
                    script_path.is_file(),
                    f"{unit.name} references missing script: {rel_script}",
                )

    def test_samba_template_has_expected_placeholders(self) -> None:
        tpl = (REPO_DIR / "configs" / "samba" / "smb.conf.template").read_text(encoding="utf-8")
        self.assertIn("__DATA_ROOT__", tpl)
        self.assertIn("__SERVER_USER__", tpl)
        for share in ("[nas]", "[music]", "[sync]"):
            self.assertIn(share, tpl)


if __name__ == "__main__":
    unittest.main()
