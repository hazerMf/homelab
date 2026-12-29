"""Cross-consistency tests for Caddyfile, Homepage services.yaml, and port registry."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
CADDYFILE = REPO_DIR / "stacks" / "core" / "caddy" / "Caddyfile"
HOMEPAGE_SERVICES = REPO_DIR / "stacks" / "ops" / "homepage" / "services.yaml"
PORT_REGISTRY = REPO_DIR / "docs" / "port-registry.md"


def get_all_compose_container_names() -> set[str]:
    names: set[str] = set()
    pattern = re.compile(r"^\s*container_name:\s*([a-zA-Z0-9_-]+)\s*$", re.MULTILINE)
    for compose_file in (REPO_DIR / "stacks").glob("*/compose.yaml"):
        text = compose_file.read_text(encoding="utf-8")
        names.update(pattern.findall(text))
    return names


class TestCaddyAndDns(unittest.TestCase):
    def test_caddy_disables_auto_https(self) -> None:
        text = CADDYFILE.read_text(encoding="utf-8")
        self.assertIn("auto_https off", text, "Caddyfile must disable auto_https for local HTTP *.home.arpa")

    def test_caddy_does_not_expose_https_only_apps_over_http(self) -> None:
        text = CADDYFILE.read_text(encoding="utf-8")
        non_comment = "\n".join(
            line for line in text.splitlines() if not line.strip().startswith("#")
        ).lower()
        self.assertNotIn(
            "vaultwarden",
            non_comment,
            "SECURITY: Vaultwarden must NOT be routed via HTTP in Caddyfile",
        )
        self.assertNotIn(
            "actual-server",
            non_comment,
            "SECURITY: Actual Budget must NOT be routed via HTTP in Caddyfile (requires HTTPS for SharedArrayBuffer)",
        )

    def test_caddy_upstreams_match_compose_containers(self) -> None:
        containers = get_all_compose_container_names()
        text = CADDYFILE.read_text(encoding="utf-8")
        upstreams = re.findall(r"reverse_proxy\s+([a-zA-Z0-9_-]+):(\d+)", text)
        self.assertGreaterEqual(len(upstreams), 7, "Expected at least 7 Caddy reverse_proxy routes")
        for svc, port in upstreams:
            self.assertIn(
                svc,
                containers,
                f"Caddy upstream '{svc}:{port}' does not match any container_name in stacks/*/compose.yaml",
            )

    def test_caddy_routes_documented_in_port_registry_and_homepage(self) -> None:
        caddy_text = CADDYFILE.read_text(encoding="utf-8")
        registry_text = PORT_REGISTRY.read_text(encoding="utf-8")
        homepage_text = HOMEPAGE_SERVICES.read_text(encoding="utf-8")

        subdomains = re.findall(r"http://([a-z0-9-]+)\.\{\$LOCAL_DOMAIN:home\.arpa\}", caddy_text)
        self.assertTrue(subdomains, "No subdomain routes found in Caddyfile")

        for sub in subdomains:
            url = f"http://{sub}.home.arpa"
            self.assertIn(
                url,
                registry_text,
                f"Caddy route '{url}' is missing from docs/port-registry.md",
            )
            if sub not in {"dash", "homepage"}:
                self.assertIn(
                    url,
                    homepage_text,
                    f"Caddy route '{url}' is missing from stacks/ops/homepage/services.yaml",
                )

    def test_homepage_container_references_are_valid(self) -> None:
        containers = get_all_compose_container_names()
        homepage_text = HOMEPAGE_SERVICES.read_text(encoding="utf-8")
        referenced = re.findall(r"^\s*container:\s*([a-zA-Z0-9_-]+)\s*$", homepage_text, re.MULTILINE)
        self.assertTrue(referenced, "Expected container status bindings in Homepage services.yaml")
        for name in referenced:
            self.assertIn(
                name,
                containers,
                f"Homepage references unknown container '{name}'",
            )


if __name__ == "__main__":
    unittest.main()
