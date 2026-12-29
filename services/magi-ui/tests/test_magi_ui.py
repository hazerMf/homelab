"""Verification test suite for MAGI-OS (live telemetry, Triad consensus, and container controls)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

MAGI_ROOT = Path(__file__).resolve().parent.parent
if str(MAGI_ROOT) not in sys.path:
    sys.path.insert(0, str(MAGI_ROOT))

from fastapi.testclient import TestClient

from app.collectors.docker_client import (
    classify_container_health,
    compute_cpu_percent,
    compute_mem_mb,
    strip_docker_log_headers,
)
from app.collectors.watchdog import WatchdogBridge
from app.config import Settings
from app.main import compute_triad_consensus, create_app


class TestDockerHelpers(unittest.TestCase):
    def test_cpu_and_memory_calculations(self) -> None:
        stats = {
            "cpu_stats": {"cpu_usage": {"total_usage": 250_000_000}, "system_cpu_usage": 2_000_000_000, "online_cpus": 4},
            "precpu_stats": {"cpu_usage": {"total_usage": 150_000_000}, "system_cpu_usage": 1_000_000_000},
            "memory_stats": {"usage": 120 * 1024 * 1024, "stats": {"cache": 20 * 1024 * 1024}},
        }
        self.assertAlmostEqual(compute_cpu_percent(stats), 40.0, delta=0.1)
        self.assertAlmostEqual(compute_mem_mb(stats), 100.0, delta=0.1)

    def test_strip_multiplexed_docker_log_headers(self) -> None:
        msg = b"\x1b[32mhello\x1b[0m\nworld\n"
        frame = bytes([1, 0, 0, 0]) + len(msg).to_bytes(4, "big") + msg
        self.assertEqual(strip_docker_log_headers(frame), ["hello", "world"])

    def test_classify_container_health(self) -> None:
        self.assertEqual(classify_container_health("running", "Up 2 hours (healthy)", False), "healthy")
        self.assertEqual(classify_container_health("running", "Up 1 hour (unhealthy)", False), "crashed")
        self.assertEqual(classify_container_health("exited", "Exited (137) 1m ago", False), "crashed")
        self.assertEqual(classify_container_health("exited", "Exited (0) 2m ago", False), "disabled")
        self.assertEqual(classify_container_health("exited", "Exited (143) 2m ago", True), "disabled")


class TestTriadConsensusAndWatchdog(unittest.TestCase):
    def test_triad_consensus_nominal_standby_and_alert(self) -> None:
        base = [
            {"name": "pihole", "stack": "core", "magi_state": "healthy"},
            {"name": "caddy", "stack": "core", "magi_state": "healthy"},
            {"name": "slskd", "stack": "apps", "magi_state": "healthy"},
            {"name": "dockge", "stack": "ops", "magi_state": "healthy"},
        ]
        t_ok = compute_triad_consensus(base)
        self.assertEqual(t_ok["overall"], "nominal")
        self.assertEqual(t_ok["nominal_stacks"], 3)
        self.assertEqual(t_ok["sync_ratio"], 100.0)

        base[2]["magi_state"] = "disabled"
        t_stby = compute_triad_consensus(base)
        self.assertEqual(t_stby["overall"], "standby")
        self.assertEqual(t_stby["stacks"]["apps"]["status"], "standby")

        base[2]["magi_state"] = "crashed"
        t_alert = compute_triad_consensus(base)
        self.assertEqual(t_alert["overall"], "alert")
        self.assertEqual(t_alert["stacks"]["apps"]["status"], "alert")
        self.assertEqual(t_alert["nominal_stacks"], 2)

    def test_watchdog_bridge_disable_enable_markers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bridge = WatchdogBridge(Path(tmp), env_disabled=("env-paused",))
            self.assertEqual(bridge.get_disabled_containers(), {"env-paused"})
            bridge.mark_disabled("slskd")
            self.assertIn("slskd", bridge.get_disabled_containers())
            self.assertTrue((Path(tmp) / "slskd.disabled").is_file())
            bridge.mark_enabled("slskd")
            self.assertNotIn("slskd", bridge.get_disabled_containers())


class TestMagiFastApiEndpoints(unittest.TestCase):
    def test_snapshot_controls_pihole_and_cratedrop_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Settings(
                local_domain="home.arpa",
                server_ip="192.168.1.50",
                tailscale_domain="server.tail123.ts.net",
                actual_port=5006,
                docker_socket="/nonexistent/docker.sock",
                watchdog_state_dir=root / "wd",
                watchdog_disabled_env=(),
                host_appdata_path=root,
                host_data_path=root,
                pihole_url="http://pihole:80",
                pihole_password="secret",
                navidrome_url="",
                navidrome_user="",
                navidrome_password="",
                cratedrop_url="http://cratedrop:8000",
                slskd_url="",
                slskd_api_key="",
                poll_interval_sec=1.0,
            )

            mock_docker = MagicMock()
            mock_docker.socket_available.return_value = True
            mock_docker.list_homelab_containers = AsyncMock(
                return_value={
                    "available": True,
                    "error": "",
                    "containers": [
                        {"id": "aaa", "name": "pihole", "stack": "core", "triad_core": "BALTHASAR-2", "state": "running", "status_text": "Up 1h (healthy)", "magi_state": "healthy", "critical": True, "disabled": False, "cpu_pct": 1.2, "mem_mb": 88.0, "native_url": "http://pihole.home.arpa"},
                        {"id": "bbb", "name": "slskd", "stack": "apps", "triad_core": "CASPER-3", "state": "running", "status_text": "Up 1h (healthy)", "magi_state": "healthy", "critical": False, "disabled": False, "cpu_pct": 0.8, "mem_mb": 52.0, "native_url": "http://slskd.home.arpa"},
                        {"id": "ccc", "name": "magi-ui", "stack": "ops", "triad_core": "MELCHIOR-1", "state": "running", "status_text": "Up 1h (healthy)", "magi_state": "healthy", "critical": False, "disabled": False, "cpu_pct": 0.4, "mem_mb": 42.0, "native_url": ""},
                    ],
                }
            )
            mock_docker.control_container = AsyncMock(return_value={"ok": True, "container": "slskd", "action": "stop"})
            mock_docker.get_container_logs = AsyncMock(return_value=["line 1", "line 2"])

            mock_pihole = MagicMock()
            mock_pihole.collect = AsyncMock(
                return_value={"available": True, "blocking": True, "queries_total": 1000, "queries_blocked": 250, "percent_blocked": 25.0, "active_clients": 5}
            )
            mock_pihole.set_blocking = AsyncMock(return_value={"ok": True, "blocking": "disabled", "timer": 300})

            app = create_app(settings=cfg, docker_collector=mock_docker, pihole_collector=mock_pihole)
            client = TestClient(app)

            # 1. Health & HTML dashboard
            self.assertEqual(client.get("/health").status_code, 200)
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("MAGI-OS", home.text)

            # 2. Live snapshot aggregates real collectors
            with patch("app.main.collect_cratedrop", new=AsyncMock(return_value={"available": True, "inbox_count": 2, "active_jobs": 0, "review_pending": 1, "recent_jobs": []})):
                snap = client.get("/api/snapshot").json()
                self.assertEqual(snap["triad"]["overall"], "nominal")
                self.assertEqual(snap["pihole"]["percent_blocked"], 25.0)
                self.assertEqual(snap["media"]["cratedrop"]["inbox_count"], 2)
                self.assertEqual(snap["config"]["urls"]["actual"], "https://server.tail123.ts.net:5006")

            # 3. Disable container writes .disabled marker & calls Docker stop
            dis = client.post("/api/containers/slskd/disable")
            self.assertEqual(dis.status_code, 200)
            self.assertTrue((cfg.watchdog_state_dir / "slskd.disabled").is_file())
            mock_docker.control_container.assert_awaited_with("slskd", "stop")

            # 4. Self-disable protection
            self.assertEqual(client.post("/api/containers/magi-ui/disable").status_code, 400)

            # 5. Live container logs
            logs_resp = client.get("/api/containers/slskd/logs")
            self.assertEqual(logs_resp.status_code, 200)
            self.assertEqual(logs_resp.json()["lines"], ["line 1", "line 2"])

            # 6. Pi-hole 5-min pause
            ph_resp = client.post("/api/pihole/blocking", json={"enabled": False, "timer_sec": 300})
            self.assertEqual(ph_resp.status_code, 200)
            mock_pihole.set_blocking.assert_awaited_once_with(False, timer_sec=300)

            # 7. CrateDrop quick dispatch
            with patch("app.main.dispatch_to_cratedrop", new=AsyncMock(return_value={"id": "job99", "status": "queued"})) as mock_cd:
                cd_resp = client.post("/api/cratedrop/dispatch", json={"url": "https://example.com/album"})
                self.assertEqual(cd_resp.status_code, 200)
                self.assertEqual(cd_resp.json()["id"], "job99")
                mock_cd.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
