"""Syntax, line-ending, and real behavioral tests for all shell scripts.

Runs natively with bash on Linux/macOS or via WSL bash on Windows.
"""
from __future__ import annotations

import os
import platform
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent

LF_CHECK_EXTENSIONS = {
    ".sh",
    ".yaml",
    ".yml",
    ".py",
    ".html",
    ".js",
    ".css",
    ".md",
    ".service",
    ".timer",
    ".template",
    ".example",
}
LF_CHECK_FILENAMES = {"Caddyfile", "Dockerfile", "requirements.txt", ".gitattributes", ".gitignore"}


def to_bash_path(path: Path) -> str:
    """Convert a host Path into a POSIX path usable inside native bash or WSL."""
    resolved = path.resolve()
    if platform.system() == "Windows":
        drive = resolved.drive.rstrip(":").lower()
        rest = resolved.as_posix().split(":", 1)[1]
        return f"/mnt/{drive}{rest}"
    return resolved.as_posix()


def run_bash(script_body: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Execute a bash script via stdin natively on POSIX or via WSL on Windows."""
    exports = []
    if extra_env:
        for k, v in extra_env.items():
            safe_v = v.replace("'", "'\"'\"'")
            exports.append(f"export {k}='{safe_v}'")
    full_cmd = "\n".join(exports + [script_body]) + "\n"

    if platform.system() == "Windows":
        if not shutil.which("wsl"):
            raise unittest.SkipTest("WSL not available on Windows host to run bash tests")
        cmd = ["wsl", "--", "bash", "-s"]
    else:
        cmd = ["bash", "-s"]

    proc = subprocess.run(cmd, input=full_cmd.encode("utf-8"), capture_output=True, check=False)
    return subprocess.CompletedProcess(
        args=proc.args,
        returncode=proc.returncode,
        stdout=proc.stdout.decode("utf-8", errors="replace"),
        stderr=proc.stderr.decode("utf-8", errors="replace"),
    )


class TestLineEndingsAndSyntax(unittest.TestCase):
    def test_no_crlf_line_endings(self) -> None:
        offenders: list[str] = []
        for path in REPO_DIR.rglob("*"):
            if ".git" in path.parts or "__pycache__" in path.parts or not path.is_file():
                continue
            if path.suffix in LF_CHECK_EXTENSIONS or path.name in LF_CHECK_FILENAMES:
                raw = path.read_bytes()
                if b"\r\n" in raw:
                    offenders.append(str(path.relative_to(REPO_DIR)))
        self.assertEqual(offenders, [], f"CRLF line endings found in: {offenders}")

    def test_bash_syntax_all_scripts(self) -> None:
        scripts = [REPO_DIR / "homelab.sh", *(REPO_DIR / "scripts").rglob("*.sh")]
        self.assertGreaterEqual(len(scripts), 9)
        for script in scripts:
            posix_path = to_bash_path(script)
            proc = run_bash(f"bash -n '{posix_path}'")
            self.assertEqual(
                proc.returncode,
                0,
                f"bash -n failed for {script.relative_to(REPO_DIR)}:\n{proc.stderr}",
            )


class TestScriptBehavior(unittest.TestCase):
    def test_init_env_creates_strong_secrets_and_is_idempotent(self) -> None:
        repo_posix = to_bash_path(REPO_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_posix = to_bash_path(env_file)

            # First run: create .env
            proc1 = run_bash(
                f"bash '{repo_posix}/scripts/init-env.sh'",
                extra_env={"REPO_DIR": repo_posix, "ENV_FILE": env_posix},
            )
            self.assertEqual(proc1.returncode, 0, proc1.stderr + proc1.stdout)
            self.assertTrue(env_file.exists())

            content1 = env_file.read_text(encoding="utf-8")
            self.assertNotIn("CHANGE_ME_", content1, "All CHANGE_ME_ placeholders must be replaced")

            kv1 = dict(
                line.split("=", 1)
                for line in content1.splitlines()
                if line and not line.startswith("#") and "=" in line
            )
            for secret_key in ("PIHOLE_PASSWORD", "SLSKD_WEB_PASSWORD", "SLSKD_API_KEY", "RESTIC_PASSWORD"):
                self.assertGreaterEqual(len(kv1[secret_key]), 32, f"{secret_key} too short")

            # Second run: must NOT overwrite existing secrets
            proc2 = run_bash(
                f"bash '{repo_posix}/scripts/init-env.sh'",
                extra_env={"REPO_DIR": repo_posix, "ENV_FILE": env_posix},
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr + proc2.stdout)
            content2 = env_file.read_text(encoding="utf-8")
            self.assertEqual(content1, content2, "init-env.sh must be idempotent and preserve existing secrets")

    def test_setup_storage_creates_all_directories(self) -> None:
        repo_posix = to_bash_path(REPO_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            appdata = tmp_path / "appdata"
            data = tmp_path / "data"
            restic = tmp_path / "backups" / "restic"
            env_file = tmp_path / ".env"
            env_file.write_text(
                f"APPDATA_ROOT={to_bash_path(appdata)}\n"
                f"DATA_ROOT={to_bash_path(data)}\n"
                f"RESTIC_REPOSITORY={to_bash_path(restic)}\n",
                encoding="utf-8",
                newline="\n",
            )

            proc = run_bash(
                f"bash '{repo_posix}/scripts/setup-storage.sh'",
                extra_env={"REPO_DIR": repo_posix, "ENV_FILE": to_bash_path(env_file)},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)

            for rel in (
                "pihole/etc-pihole",
                "vaultwarden",
                "actual",
                "navidrome",
                "slskd",
                "cratedrop/data",
                "cratedrop/config",
                "syncthing",
                "beszel/socket",
                "uptime-kuma",
                "dockge",
                "watchdog",
                "diun",
            ):
                self.assertTrue((appdata / rel).is_dir(), f"Missing appdata dir: {rel}")

            for rel in ("nas", "sync", "music/inbox", "music/incomplete", "music/staging", "music/library"):
                self.assertTrue((data / rel).is_dir(), f"Missing data dir: {rel}")
            self.assertTrue(restic.is_dir(), "Missing local restic directory")

    def test_homelab_dry_run_up_succeeds(self) -> None:
        repo_posix = to_bash_path(REPO_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            proc = run_bash(
                f"bash '{repo_posix}/homelab.sh' --dry-run up",
                extra_env={"REPO_DIR": repo_posix, "ENV_FILE": to_bash_path(env_file)},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            output = proc.stdout + proc.stderr
            self.assertIn("[DRY-RUN]", output)
            self.assertIn("stacks/core/compose.yaml", output)
            self.assertIn("stacks/apps/compose.yaml", output)
            self.assertIn("stacks/ops/compose.yaml", output)

    def test_watchdog_healthy_pings_healthchecks(self) -> None:
        repo_posix = to_bash_path(REPO_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_bin = tmp_path / "bin"
            mock_bin.mkdir()
            calls_log = tmp_path / "calls.log"
            state_dir = tmp_path / "state"
            log_file = tmp_path / "watchdog.log"
            env_file = tmp_path / ".env"
            env_file.write_text(
                "HEALTHCHECKS_PING_URL=https://hc-ping.example/test-uuid\n"
                "DISCORD_WEBHOOK_URL=https://discord.example/webhook\n",
                encoding="utf-8",
                newline="\n",
            )

            # Mock docker: all critical containers healthy
            (mock_bin / "docker").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"docker $*\" >> '{to_bash_path(calls_log)}'\n"
                "if [[ \"$1\" == \"ps\" ]]; then\n"
                "  printf 'pihole|running|Up 2 hours (healthy)\\n'\n"
                "  printf 'caddy|running|Up 2 hours (healthy)\\n'\n"
                "  printf 'vaultwarden|running|Up 2 hours (healthy)\\n'\n"
                "fi\n",
                encoding="utf-8",
                newline="\n",
            )
            (mock_bin / "curl").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"curl $*\" >> '{to_bash_path(calls_log)}'\n",
                encoding="utf-8",
                newline="\n",
            )

            proc = run_bash(
                f"chmod +x '{to_bash_path(mock_bin)}'/* && "
                f"PATH='{to_bash_path(mock_bin)}':\"$PATH\" bash '{repo_posix}/scripts/watchdog.sh'",
                extra_env={
                    "REPO_DIR": repo_posix,
                    "ENV_FILE": to_bash_path(env_file),
                    "WATCHDOG_STATE_DIR": to_bash_path(state_dir),
                    "WATCHDOG_LOG_FILE": to_bash_path(log_file),
                    "WATCHDOG_SKIP_SYSTEMCTL": "true",
                },
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            calls = calls_log.read_text(encoding="utf-8")
            self.assertNotIn("docker restart", calls)
            self.assertIn("https://hc-ping.example/test-uuid", calls)

    def test_watchdog_restarts_unhealthy_and_enforces_retry_cap(self) -> None:
        repo_posix = to_bash_path(REPO_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_bin = tmp_path / "bin"
            mock_bin.mkdir()
            calls_log = tmp_path / "calls.log"
            state_dir = tmp_path / "state"
            log_file = tmp_path / "watchdog.log"
            env_file = tmp_path / ".env"
            env_file.write_text(
                "WATCHDOG_MAX_RETRIES=2\n"
                "WATCHDOG_COOLDOWN_SECONDS=1800\n"
                "HEALTHCHECKS_PING_URL=https://hc-ping.example/test-uuid\n"
                "DISCORD_WEBHOOK_URL=https://discord.example/webhook\n",
                encoding="utf-8",
                newline="\n",
            )

            # Mock docker: navidrome unhealthy, slskd exited (real OOM crash 137)
            (mock_bin / "docker").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"docker $*\" >> '{to_bash_path(calls_log)}'\n"
                "if [[ \"$1\" == \"ps\" ]]; then\n"
                "  printf 'pihole|running|Up 2 hours (healthy)\\n'\n"
                "  printf 'caddy|running|Up 2 hours (healthy)\\n'\n"
                "  printf 'vaultwarden|running|Up 2 hours (healthy)\\n'\n"
                "  printf 'navidrome|running|Up 1 hour (unhealthy)\\n'\n"
                "  printf 'slskd|exited|Exited (137) 1 minute ago\\n'\n"
                "elif [[ \"$1\" == \"inspect\" ]]; then\n"
                "  printf '137|true\\n'\n"
                "elif [[ \"$1\" == \"logs\" ]]; then\n"
                "  echo 'simulated crash stack trace'\n"
                "fi\n",
                encoding="utf-8",
                newline="\n",
            )
            (mock_bin / "curl").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"curl $*\" >> '{to_bash_path(calls_log)}'\n",
                encoding="utf-8",
                newline="\n",
            )

            cmd = (
                f"chmod +x '{to_bash_path(mock_bin)}'/* && "
                f"PATH='{to_bash_path(mock_bin)}':\"$PATH\" bash '{repo_posix}/scripts/watchdog.sh'"
            )
            env = {
                "REPO_DIR": repo_posix,
                "ENV_FILE": to_bash_path(env_file),
                "WATCHDOG_STATE_DIR": to_bash_path(state_dir),
                "WATCHDOG_LOG_FILE": to_bash_path(log_file),
                "WATCHDOG_SKIP_SYSTEMCTL": "true",
            }

            # Run 3 times with MAX_RETRIES=2
            for _ in range(3):
                proc = run_bash(cmd, extra_env=env)
                self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)

            calls = calls_log.read_text(encoding="utf-8")
            self.assertEqual(calls.count("docker restart navidrome"), 2, "Must cap restarts at MAX_RETRIES=2")
            self.assertEqual(calls.count("docker restart slskd"), 2, "Must cap restarts at MAX_RETRIES=2")
            self.assertNotIn("https://hc-ping.example/test-uuid", calls, "Must NOT ping healthy URL when degraded")
            self.assertIn("https://discord.example/webhook", calls, "Must send alert notifications")

            wlog = log_file.read_text(encoding="utf-8")
            self.assertIn("simulated crash stack trace", wlog)
            self.assertIn("exceeded max retries (2)", wlog)

    def test_watchdog_restarts_inactive_docker_daemon(self) -> None:
        repo_posix = to_bash_path(REPO_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_bin = tmp_path / "bin"
            mock_bin.mkdir()
            calls_log = tmp_path / "calls.log"
            state_dir = tmp_path / "state"
            log_file = tmp_path / "watchdog.log"
            env_file = tmp_path / ".env"
            env_file.write_text("DISCORD_WEBHOOK_URL=https://discord.example/webhook\n", encoding="utf-8", newline="\n")

            (mock_bin / "systemctl").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"systemctl $*\" >> '{to_bash_path(calls_log)}'\n"
                "if [[ \"$1\" == \"is-active\" && \"$3\" == \"docker\" ]]; then\n"
                "  exit 3\n"
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
                newline="\n",
            )
            (mock_bin / "docker").write_text(
                "#!/usr/bin/env bash\n"
                "if [[ \"$1\" == \"ps\" ]]; then\n"
                "  printf 'pihole|running|Up 1 minute (healthy)\\n'\n"
                "  printf 'caddy|running|Up 1 minute (healthy)\\n'\n"
                "  printf 'vaultwarden|running|Up 1 minute (healthy)\\n'\n"
                "fi\n",
                encoding="utf-8",
                newline="\n",
            )
            (mock_bin / "curl").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"curl $*\" >> '{to_bash_path(calls_log)}'\n",
                encoding="utf-8",
                newline="\n",
            )

            proc = run_bash(
                f"chmod +x '{to_bash_path(mock_bin)}'/* && "
                f"PATH='{to_bash_path(mock_bin)}':\"$PATH\" bash '{repo_posix}/scripts/watchdog.sh'",
                extra_env={
                    "REPO_DIR": repo_posix,
                    "ENV_FILE": to_bash_path(env_file),
                    "WATCHDOG_STATE_DIR": to_bash_path(state_dir),
                    "WATCHDOG_LOG_FILE": to_bash_path(log_file),
                    "WATCHDOG_SKIP_SYSTEMCTL": "false",
                },
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            calls = calls_log.read_text(encoding="utf-8")
            self.assertIn("systemctl restart docker", calls)

    def test_watchdog_respects_disabled_apps_via_cli_and_env(self) -> None:
        repo_posix = to_bash_path(REPO_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_bin = tmp_path / "bin"
            mock_bin.mkdir()
            calls_log = tmp_path / "calls.log"
            state_dir = tmp_path / "state"
            log_file = tmp_path / "watchdog.log"
            env_file = tmp_path / ".env"
            env_file.write_text(
                "WATCHDOG_DISABLED_CONTAINERS=cratedrop\n"
                "HEALTHCHECKS_PING_URL=https://hc-ping.example/disabled-test\n",
                encoding="utf-8",
                newline="\n",
            )

            (mock_bin / "docker").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"docker $*\" >> '{to_bash_path(calls_log)}'\n"
                "if [[ \"$1\" == \"ps\" ]]; then\n"
                "  printf 'pihole|running|Up 2 hours (healthy)\\n'\n"
                "  printf 'caddy|running|Up 2 hours (healthy)\\n'\n"
                "  printf 'vaultwarden|running|Up 2 hours (healthy)\\n'\n"
                "  printf 'slskd|exited|Exited (143) 5 minutes ago\\n'\n"
                "  printf 'cratedrop|exited|Exited (143) 5 minutes ago\\n'\n"
                "elif [[ \"$1\" == \"inspect\" ]]; then\n"
                "  printf '143|false\\n'\n"
                "fi\n",
                encoding="utf-8",
                newline="\n",
            )
            (mock_bin / "curl").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"curl $*\" >> '{to_bash_path(calls_log)}'\n",
                encoding="utf-8",
                newline="\n",
            )

            env = {
                "REPO_DIR": repo_posix,
                "ENV_FILE": to_bash_path(env_file),
                "WATCHDOG_STATE_DIR": to_bash_path(state_dir),
                "WATCHDOG_LOG_FILE": to_bash_path(log_file),
                "WATCHDOG_SKIP_SYSTEMCTL": "true",
            }
            path_prefix = f"chmod +x '{to_bash_path(mock_bin)}'/* && PATH='{to_bash_path(mock_bin)}':\"$PATH\""

            # Disable slskd via CLI -> creates state file & stops container
            p_dis = run_bash(f"{path_prefix} bash '{repo_posix}/homelab.sh' disable slskd", extra_env=env)
            self.assertEqual(p_dis.returncode, 0, p_dis.stderr + p_dis.stdout)
            self.assertTrue((state_dir / "slskd.disabled").is_file())

            # Watchdog pass -> skips BOTH slskd (CLI disabled) & cratedrop (.env disabled) and pings healthy!
            p_wd = run_bash(f"{path_prefix} bash '{repo_posix}/scripts/watchdog.sh'", extra_env=env)
            self.assertEqual(p_wd.returncode, 0, p_wd.stderr + p_wd.stdout)

            calls = calls_log.read_text(encoding="utf-8")
            self.assertIn("docker stop slskd", calls)
            self.assertNotIn("docker restart slskd", calls)
            self.assertNotIn("docker restart cratedrop", calls)
            self.assertIn("https://hc-ping.example/disabled-test", calls)

            # Re-enable slskd via CLI -> removes state file & starts container
            p_en = run_bash(f"{path_prefix} bash '{repo_posix}/homelab.sh' enable slskd", extra_env=env)
            self.assertEqual(p_en.returncode, 0, p_en.stderr + p_en.stdout)
            self.assertFalse((state_dir / "slskd.disabled").exists())
            self.assertIn("docker start slskd", calls_log.read_text(encoding="utf-8"))

    def test_watchdog_respects_clean_dockge_stop_but_restarts_crashes(self) -> None:
        repo_posix = to_bash_path(REPO_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_bin = tmp_path / "bin"
            mock_bin.mkdir()
            calls_log = tmp_path / "calls.log"
            state_dir = tmp_path / "state"
            log_file = tmp_path / "watchdog.log"
            env_file = tmp_path / ".env"
            env_file.write_text(
                "WATCHDOG_RESPECT_MANUAL_STOP=true\n"
                "HEALTHCHECKS_PING_URL=https://hc-ping.example/manual-stop\n",
                encoding="utf-8",
                newline="\n",
            )

            # navidrome cleanly stopped via Dockge (ExitCode=0), slskd OOM-killed (137), pihole exited cleanly (critical!)
            (mock_bin / "docker").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"docker $*\" >> '{to_bash_path(calls_log)}'\n"
                "if [[ \"$1\" == \"ps\" ]]; then\n"
                "  printf 'pihole|exited|Exited (0) 1 minute ago\\n'\n"
                "  printf 'caddy|running|Up 2 hours (healthy)\\n'\n"
                "  printf 'vaultwarden|running|Up 2 hours (healthy)\\n'\n"
                "  printf 'navidrome|exited|Exited (0) 2 minutes ago\\n'\n"
                "  printf 'slskd|exited|Exited (137) 1 minute ago\\n'\n"
                "elif [[ \"$1\" == \"inspect\" ]]; then\n"
                "  target=\"${!#}\"\n"
                "  if [[ \"$target\" == \"slskd\" ]]; then\n"
                "    printf '137|true\\n'\n"
                "  else\n"
                "    printf '0|false\\n'\n"
                "  fi\n"
                "fi\n",
                encoding="utf-8",
                newline="\n",
            )
            (mock_bin / "curl").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"curl $*\" >> '{to_bash_path(calls_log)}'\n",
                encoding="utf-8",
                newline="\n",
            )

            proc = run_bash(
                f"chmod +x '{to_bash_path(mock_bin)}'/* && "
                f"PATH='{to_bash_path(mock_bin)}':\"$PATH\" bash '{repo_posix}/scripts/watchdog.sh'",
                extra_env={
                    "REPO_DIR": repo_posix,
                    "ENV_FILE": to_bash_path(env_file),
                    "WATCHDOG_STATE_DIR": to_bash_path(state_dir),
                    "WATCHDOG_LOG_FILE": to_bash_path(log_file),
                    "WATCHDOG_SKIP_SYSTEMCTL": "true",
                },
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            calls = calls_log.read_text(encoding="utf-8")
            self.assertNotIn("docker restart navidrome", calls, "Clean Dockge stop (ExitCode=0) must NOT be restarted")
            self.assertIn("docker restart slskd", calls, "OOM-killed container (137) MUST be restarted")
            self.assertIn("docker restart pihole", calls, "Critical service MUST be restarted unless explicitly disabled")

    def test_backup_creates_consistent_sqlite_snapshot_and_runs_restic(self) -> None:
        repo_posix = to_bash_path(REPO_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_bin = tmp_path / "bin"
            mock_bin.mkdir()
            appdata = tmp_path / "appdata"
            vw_dir = appdata / "vaultwarden"
            vw_dir.mkdir(parents=True)
            staging = tmp_path / "staging"
            restic_calls = tmp_path / "restic.log"

            # Create a real SQLite DB to verify consistent online snapshot
            vw_db = vw_dir / "db.sqlite3"
            conn = sqlite3.connect(vw_db)
            conn.execute("CREATE TABLE ciphers (id TEXT PRIMARY KEY, name TEXT)")
            conn.execute("INSERT INTO ciphers VALUES ('1', 'homelab-secret-entry')")
            conn.commit()
            conn.close()

            env_file = tmp_path / ".env"
            env_file.write_text(
                f"APPDATA_ROOT={to_bash_path(appdata)}\n"
                f"DATA_ROOT={to_bash_path(tmp_path / 'data')}\n"
                f"RESTIC_REPOSITORY={to_bash_path(tmp_path / 'restic-repo')}\n"
                "RESTIC_PASSWORD=super-secret-test-password-1234567890\n",
                encoding="utf-8",
                newline="\n",
            )

            (mock_bin / "restic").write_text(
                "#!/usr/bin/env bash\n"
                f"echo \"restic $*\" >> '{to_bash_path(restic_calls)}'\n"
                "if [[ \"$1\" == \"snapshots\" ]]; then\n"
                "  exit 1\n"
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
                newline="\n",
            )

            proc = run_bash(
                f"chmod +x '{to_bash_path(mock_bin)}'/* && "
                f"PATH='{to_bash_path(mock_bin)}':\"$PATH\" bash '{repo_posix}/scripts/backup.sh'",
                extra_env={
                    "REPO_DIR": repo_posix,
                    "ENV_FILE": to_bash_path(env_file),
                    "BACKUP_STAGING_DIR": to_bash_path(staging),
                },
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)

            # Verify consistent SQLite dump contains our row
            dumped_db = staging / "vaultwarden-db.sqlite3"
            self.assertTrue(dumped_db.is_file(), "Vaultwarden SQLite snapshot was not created")
            check_conn = sqlite3.connect(dumped_db)
            rows = check_conn.execute("SELECT id, name FROM ciphers").fetchall()
            check_conn.close()
            self.assertEqual(rows, [("1", "homelab-secret-entry")])

            # Verify restic init, backup (with live DBs excluded), and forget --prune ran
            rcalls = restic_calls.read_text(encoding="utf-8")
            self.assertIn("restic init", rcalls)
            self.assertIn("restic backup", rcalls)
            self.assertIn("vaultwarden/db.sqlite3*", rcalls)
            self.assertIn("actual/account.sqlite*", rcalls)
            self.assertIn("restic forget --prune", rcalls)

    def test_load_env_resilient_to_crlf_windows_edits(self) -> None:
        repo_posix = to_bash_path(REPO_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_bytes(b"SERVER_IP=10.0.0.50\r\nWATCHDOG_MAX_RETRIES=5\r\n")
            proc = run_bash(
                f"source '{repo_posix}/scripts/lib/common.sh' && load_env && printf '%s|%s' \"$SERVER_IP\" \"$WATCHDOG_MAX_RETRIES\"",
                extra_env={"REPO_DIR": repo_posix, "ENV_FILE": to_bash_path(env_file)},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, "10.0.0.50|5")


if __name__ == "__main__":
    unittest.main()
