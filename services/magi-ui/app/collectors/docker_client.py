"""Direct async Docker Engine API client over Unix domain socket (via httpx)."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Optional

import httpx

STACK_CORE_NAMES = {
    "core": "BALTHASAR-2",
    "apps": "CASPER-3",
    "ops": "MELCHIOR-1",
}

NATIVE_SUBDOMAINS = {
    "pihole": "pihole",
    "navidrome": "music",
    "cratedrop": "crate",
    "slskd": "slskd",
    "syncthing": "sync",
    "beszel": "monitor",
    "uptime-kuma": "kuma",
    "dockge": "dockge",
    "homepage": "homepage",
}


def compute_cpu_percent(stats: dict[str, Any]) -> float:
    """Compute Docker container CPU percentage from a Docker Engine /stats snapshot."""
    try:
        cpu_stats = stats.get("cpu_stats") or {}
        precpu_stats = stats.get("precpu_stats") or {}
        cpu_delta = (cpu_stats.get("cpu_usage", {}).get("total_usage", 0)) - (
            precpu_stats.get("cpu_usage", {}).get("total_usage", 0)
        )
        system_delta = (cpu_stats.get("system_cpu_usage", 0)) - (
            precpu_stats.get("system_cpu_usage", 0)
        )
        online_cpus = cpu_stats.get("online_cpus") or len(
            cpu_stats.get("cpu_usage", {}).get("percpu_usage") or [1]
        )
        if system_delta > 0 and cpu_delta > 0:
            return round((cpu_delta / system_delta) * online_cpus * 100.0, 2)
    except Exception:
        pass
    return 0.0


def compute_mem_mb(stats: dict[str, Any]) -> float:
    """Compute container memory usage in MiB excluding page cache when available."""
    try:
        mem = stats.get("memory_stats") or {}
        usage = float(mem.get("usage", 0))
        cache = float((mem.get("stats") or {}).get("cache", 0) or (mem.get("stats") or {}).get("inactive_file", 0))
        effective = max(0.0, usage - cache)
        return round(effective / (1024 * 1024), 1)
    except Exception:
        return 0.0


def strip_docker_log_headers(raw: bytes) -> list[str]:
    """Strip Docker multiplexed 8-byte stdout/stderr stream headers cleanly."""
    lines: list[str] = []
    idx = 0
    total = len(raw)
    # Detect multiplexed stream format (header byte 0 is 1=stdout or 2=stderr and bytes 1..3 are 0)
    if total >= 8 and raw[0] in (1, 2) and raw[1:4] == b"\x00\x00\x00":
        while idx + 8 <= total:
            size = int.from_bytes(raw[idx + 4 : idx + 8], "big")
            idx += 8
            chunk = raw[idx : idx + size].decode("utf-8", errors="replace")
            idx += size
            for line in chunk.splitlines():
                lines.append(_strip_ansi(line))
        return lines

    text = raw.decode("utf-8", errors="replace")
    return [_strip_ansi(line) for line in text.splitlines()]


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def classify_container_health(state: str, status_text: str, is_disabled: bool) -> str:
    """Map raw Docker state + status string into MAGI state: healthy | degraded | disabled | crashed."""
    s = (state or "").lower()
    st = (status_text or "").lower()
    if is_disabled:
        return "disabled"
    if s == "running":
        if "unhealthy" in st:
            return "crashed"
        if "starting" in st:
            return "degraded"
        return "healthy"
    if s in {"restarting", "dead"}:
        return "crashed"
    if s == "exited":
        # Clean Exit(0) treated as standby/stopped; non-zero treated as crash
        if "exited (0)" in st:
            return "disabled"
        return "crashed"
    return "degraded"


class DockerCollector:
    def __init__(self, socket_path: str = "/var/run/docker.sock") -> None:
        self.socket_path = socket_path

    def _client(self, timeout: float = 6.0) -> httpx.AsyncClient:
        transport = httpx.AsyncHTTPTransport(uds=self.socket_path)
        return httpx.AsyncClient(transport=transport, base_url="http://docker", timeout=timeout)

    def socket_available(self) -> bool:
        return Path(self.socket_path).exists()

    async def list_homelab_containers(
        self,
        *,
        disabled_names: set[str],
        local_domain: str,
        tailscale_domain: str = "",
        actual_port: int = 5006,
        include_stats: bool = True,
    ) -> dict[str, Any]:
        if not self.socket_available():
            return {"available": False, "error": f"Docker socket not found at {self.socket_path}", "containers": []}

        filters = json.dumps({"label": ["homelab.stack"]})
        try:
            async with self._client(timeout=8.0) as client:
                resp = await client.get("/containers/json", params={"all": "true", "filters": filters})
                resp.raise_for_status()
                raw_list = resp.json() or []

                # Fetch one-shot CPU/RAM stats concurrently for running containers
                stats_map: dict[str, dict[str, Any]] = {}
                if include_stats:
                    running_ids = [c["Id"] for c in raw_list if c.get("State") == "running"]
                    stat_tasks = [self._fetch_one_stat(client, cid) for cid in running_ids]
                    stat_results = await asyncio.gather(*stat_tasks, return_exceptions=True)
                    for cid, res in zip(running_ids, stat_results):
                        if isinstance(res, dict):
                            stats_map[cid] = res
        except Exception as exc:
            return {"available": False, "error": str(exc), "containers": []}

        containers: list[dict[str, Any]] = []
        for raw in raw_list:
            names = raw.get("Names") or []
            name = names[0].lstrip("/") if names else raw.get("Id", "")[:12]
            labels = raw.get("Labels") or {}
            stack = labels.get("homelab.stack", "ops")
            critical = labels.get("homelab.critical", "false").lower() == "true"
            state = str(raw.get("State") or "unknown").lower()
            status_text = str(raw.get("Status") or "")
            is_disabled = name in disabled_names
            magi_state = classify_container_health(state, status_text, is_disabled)

            st_data = stats_map.get(raw.get("Id", ""), {})
            cpu_pct = compute_cpu_percent(st_data) if state == "running" else 0.0
            mem_mb = compute_mem_mb(st_data) if state == "running" else 0.0

            containers.append(
                {
                    "id": raw.get("Id", "")[:12],
                    "name": name,
                    "image": raw.get("Image", ""),
                    "stack": stack,
                    "triad_core": STACK_CORE_NAMES.get(stack, "MELCHIOR-1"),
                    "state": state,
                    "status_text": status_text,
                    "magi_state": magi_state,
                    "critical": critical,
                    "disabled": is_disabled,
                    "cpu_pct": cpu_pct,
                    "mem_mb": mem_mb,
                    "native_url": _native_url_for(name, local_domain, tailscale_domain, actual_port),
                }
            )

        stack_order = {"core": 0, "apps": 1, "ops": 2}
        containers.sort(key=lambda c: (stack_order.get(c["stack"], 9), c["name"]))
        return {"available": True, "error": "", "containers": containers}

    async def _fetch_one_stat(self, client: httpx.AsyncClient, container_id: str) -> dict[str, Any]:
        resp = await client.get(
            f"/containers/{container_id}/stats",
            params={"stream": "false", "one-shot": "true"},
            timeout=3.5,
        )
        if resp.status_code == 200:
            return resp.json()
        return {}

    async def control_container(self, name: str, action: str) -> dict[str, Any]:
        """Execute start, stop, or restart on a labeled homelab container."""
        if action not in {"start", "stop", "restart"}:
            raise ValueError(f"Unsupported action: {action}")
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name):
            raise ValueError(f"Invalid container name: {name}")

        async with self._client(timeout=20.0) as client:
            resp = await client.post(f"/containers/{name}/{action}")
            if resp.status_code in (204, 304):
                return {"ok": True, "container": name, "action": action}
            raise RuntimeError(f"Docker {action} failed ({resp.status_code}): {resp.text.strip()}")

    async def get_container_logs(self, name: str, tail: int = 60) -> list[str]:
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name):
            raise ValueError(f"Invalid container name: {name}")
        async with self._client(timeout=8.0) as client:
            resp = await client.get(
                f"/containers/{name}/logs",
                params={"stdout": "true", "stderr": "true", "tail": str(max(1, min(tail, 300)))},
            )
            resp.raise_for_status()
            return strip_docker_log_headers(resp.content)


def _native_url_for(
    name: str,
    local_domain: str,
    tailscale_domain: str,
    actual_port: int,
) -> str:
    if name == "vaultwarden":
        if tailscale_domain:
            return f"https://{tailscale_domain}"
        return "http://localhost:8080"
    if name == "actual-server":
        if tailscale_domain:
            return f"https://{tailscale_domain}:{actual_port}"
        return f"http://localhost:{actual_port}"
    sub = NATIVE_SUBDOMAINS.get(name)
    if sub:
        return f"http://{sub}.{local_domain}"
    return ""
