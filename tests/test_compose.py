"""Validation tests for all Docker Compose stacks."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
STACKS = ("core", "apps", "ops")
ENV_EXAMPLE = REPO_DIR / ".env.example"

CRITICAL_HEALTHCHECK_SERVICES = {
    "pihole",
    "caddy",
    "vaultwarden",
    "actual-server",
    "navidrome",
    "slskd",
    "cratedrop",
    "syncthing",
    "beszel",
    "magi-ui",
    "homepage",
    "uptime-kuma",
    "dockge",
}


def load_env_example_keys() -> set[str]:
    keys: set[str] = set()
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" in stripped:
            keys.add(stripped.split("=", 1)[0].strip())
    return keys


def render_compose(stack: str) -> dict:
    compose_file = REPO_DIR / "stacks" / stack / "compose.yaml"
    cmd = [
        "docker",
        "compose",
        "--env-file",
        str(ENV_EXAMPLE),
        "-f",
        str(compose_file),
        "config",
        "--format",
        "json",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(
            f"docker compose config failed for stack '{stack}':\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return json.loads(proc.stdout)


class TestComposeStacks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not shutil.which("docker"):
            raise unittest.SkipTest("docker CLI not found in PATH")
        cls.rendered: dict[str, dict] = {stack: render_compose(stack) for stack in STACKS}

    def test_expected_services_present(self) -> None:
        expected = {
            "core": {"pihole", "caddy"},
            "apps": {"vaultwarden", "actual-server", "navidrome", "slskd", "cratedrop", "syncthing"},
            "ops": {"magi-ui", "beszel", "beszel-agent", "homepage", "uptime-kuma", "dockge", "diun", "autoheal"},
        }
        for stack, expected_svcs in expected.items():
            actual = set(self.rendered[stack]["services"].keys())
            self.assertEqual(actual, expected_svcs, f"Service mismatch in stack '{stack}'")

    def test_restart_policy_and_stack_labels(self) -> None:
        for stack, cfg in self.rendered.items():
            for name, svc in cfg["services"].items():
                self.assertEqual(
                    svc.get("restart"),
                    "unless-stopped",
                    f"{stack}/{name} must set restart: unless-stopped",
                )
                labels = svc.get("labels", {})
                self.assertEqual(
                    labels.get("homelab.stack"),
                    stack,
                    f"{stack}/{name} must set label homelab.stack={stack}",
                )

    def test_no_legacy_watchtower_image(self) -> None:
        for stack, cfg in self.rendered.items():
            for name, svc in cfg["services"].items():
                image = svc.get("image", "")
                self.assertNotIn(
                    "containrrr/watchtower",
                    image,
                    f"{stack}/{name} uses archived containrrr/watchtower image",
                )

    def test_no_duplicate_host_ports(self) -> None:
        seen: dict[tuple[str, str, str], str] = {}
        for stack, cfg in self.rendered.items():
            for name, svc in cfg["services"].items():
                for port in svc.get("ports", []):
                    host_ip = port.get("host_ip") or "0.0.0.0"
                    published = str(port.get("published"))
                    protocol = port.get("protocol", "tcp")
                    key = (host_ip, published, protocol)
                    self.assertNotIn(
                        key,
                        seen,
                        f"Duplicate host port {key} between {seen.get(key)} and {stack}/{name}",
                    )
                    seen[key] = f"{stack}/{name}"

    def test_vaultwarden_bound_strictly_to_loopback(self) -> None:
        vw = self.rendered["apps"]["services"]["vaultwarden"]
        ports = vw.get("ports", [])
        self.assertEqual(len(ports), 1, "Vaultwarden must expose exactly one loopback port")
        self.assertEqual(
            ports[0].get("host_ip"),
            "127.0.0.1",
            "SECURITY: Vaultwarden MUST bind strictly to 127.0.0.1 (served via Tailscale HTTPS)",
        )

    def test_actual_server_bound_strictly_to_loopback(self) -> None:
        actual = self.rendered["apps"]["services"]["actual-server"]
        ports = actual.get("ports", [])
        self.assertEqual(len(ports), 1, "actual-server must expose exactly one loopback port")
        self.assertEqual(
            ports[0].get("host_ip"),
            "127.0.0.1",
            "SECURITY: actual-server MUST bind strictly to 127.0.0.1 (served via Tailscale HTTPS for SharedArrayBuffer)",
        )

    def test_navidrome_and_slskd_music_library_readonly(self) -> None:
        for svc_name, target_path in (("navidrome", "/music"), ("slskd", "/music-shared")):
            svc = self.rendered["apps"]["services"][svc_name]
            matched = [v for v in svc.get("volumes", []) if v.get("target") == target_path]
            self.assertEqual(len(matched), 1, f"{svc_name} missing mount for {target_path}")
            self.assertTrue(
                matched[0].get("read_only"),
                f"{svc_name} must mount {target_path} read-only (:ro)",
            )

    def test_cratedrop_is_local_build_and_not_diun_watched(self) -> None:
        cd = self.rendered["apps"]["services"]["cratedrop"]
        self.assertIn("build", cd, "cratedrop must build from services/cratedrop")
        self.assertNotIn(
            "diun.enable",
            cd.get("labels", {}),
            "Locally built cratedrop image must NOT enable diun registry polling",
        )
        self.assertEqual(cd.get("ports", []), [], "cratedrop must stay internal on homelab_net behind Caddy")

    def test_magi_ui_is_local_build_and_not_diun_watched(self) -> None:
        mg = self.rendered["ops"]["services"]["magi-ui"]
        self.assertIn("build", mg, "magi-ui must build from services/magi-ui")
        self.assertNotIn(
            "diun.enable",
            mg.get("labels", {}),
            "Locally built magi-ui image must NOT enable diun registry polling",
        )
        self.assertEqual(mg.get("ports", []), [], "magi-ui must stay internal on homelab_net behind Caddy")

    def test_standalone_cratedrop_compose_renders_cleanly(self) -> None:
        standalone = REPO_DIR / "services" / "cratedrop" / "docker-compose.yml"
        env_ex = REPO_DIR / "services" / "cratedrop" / ".env.example"
        proc = subprocess.run(
            ["docker", "compose", "--env-file", str(env_ex), "-f", str(standalone), "config", "--quiet"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_standalone_magi_ui_compose_renders_cleanly(self) -> None:
        standalone = REPO_DIR / "services" / "magi-ui" / "docker-compose.yml"
        proc = subprocess.run(
            ["docker", "compose", "-f", str(standalone), "config", "--quiet"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_dockge_matching_stacks_path_and_internal_routing(self) -> None:
        dg = self.rendered["ops"]["services"]["dockge"]
        self.assertEqual(dg.get("ports", []), [], "dockge must stay internal on homelab_net behind Caddy")
        stacks_dir = dg.get("environment", {}).get("DOCKGE_STACKS_DIR")
        self.assertTrue(stacks_dir, "dockge must define DOCKGE_STACKS_DIR")
        matching_mounts = [
            v for v in dg.get("volumes", [])
            if v.get("target") == stacks_dir and Path(str(v.get("source"))).as_posix().endswith(stacks_dir)
        ]
        self.assertEqual(
            len(matching_mounts),
            1,
            f"dockge must bind-mount {stacks_dir}:{stacks_dir} identically for relative compose paths",
        )

    def test_healthchecks_and_autoheal_labels(self) -> None:
        for stack, cfg in self.rendered.items():
            for name, svc in cfg["services"].items():
                if name in CRITICAL_HEALTHCHECK_SERVICES:
                    self.assertIn(
                        "healthcheck",
                        svc,
                        f"{stack}/{name} must define a healthcheck",
                    )
                    self.assertEqual(
                        svc.get("labels", {}).get("autoheal"),
                        "true",
                        f"{stack}/{name} must set label autoheal='true'",
                    )

    def test_pihole_uses_v6_ftlconf_variables(self) -> None:
        env = self.rendered["core"]["services"]["pihole"].get("environment", {})
        self.assertNotIn("WEBPASSWORD", env, "Pi-hole v6 uses FTLCONF_webserver_api_password, not WEBPASSWORD")
        self.assertIn("FTLCONF_webserver_api_password", env)
        self.assertIn("FTLCONF_misc_dnsmasq_lines", env)

    def test_shared_external_network(self) -> None:
        for stack, cfg in self.rendered.items():
            nets = cfg.get("networks", {})
            self.assertIn("homelab_net", nets, f"{stack} must declare homelab_net")
            self.assertTrue(
                nets["homelab_net"].get("external"),
                f"{stack} homelab_net must be external: true",
            )

    def test_all_compose_env_vars_exist_in_env_example(self) -> None:
        example_keys = load_env_example_keys()
        var_pattern = re.compile(r"\$\{([A-Z0-9_]+)(?:[:?][^}]*)?\}")
        for stack in STACKS:
            raw = (REPO_DIR / "stacks" / stack / "compose.yaml").read_text(encoding="utf-8")
            for match in var_pattern.finditer(raw):
                var = match.group(1)
                self.assertIn(
                    var,
                    example_keys,
                    f"Env var '${{{var}}}' in stacks/{stack}/compose.yaml is missing from .env.example",
                )


if __name__ == "__main__":
    unittest.main()
