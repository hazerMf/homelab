"""MAGI-OS FastAPI application: real live homelab telemetry, SSE stream, and per-app controls."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.collectors.docker_client import DockerCollector
from app.collectors.host_metrics import collect_host_metrics
from app.collectors.media import (
    collect_cratedrop,
    collect_navidrome,
    collect_slskd,
    dispatch_to_cratedrop,
)
from app.collectors.pihole import PiholeCollector
from app.collectors.watchdog import WatchdogBridge
from app.config import Settings, load_settings

BASE_DIR = Path(__file__).resolve().parent.parent


class PiholeBlockingRequest(BaseModel):
    enabled: bool
    timer_sec: Optional[int] = 300


class CrateDispatchRequest(BaseModel):
    url: str


def compute_triad_consensus(containers: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute BALTHASAR-2 (core), CASPER-3 (apps), MELCHIOR-1 (ops) triad status."""
    stacks: dict[str, dict[str, Any]] = {}
    nominal_stacks = 0
    any_alert = False
    any_standby = False

    for stack_key, triad_name in (("core", "BALTHASAR-2"), ("apps", "CASPER-3"), ("ops", "MELCHIOR-1")):
        grp = [c for c in containers if c.get("stack") == stack_key]
        total = len(grp)
        healthy = sum(1 for c in grp if c.get("magi_state") == "healthy")
        crashed = [c["name"] for c in grp if c.get("magi_state") == "crashed"]
        disabled = [c["name"] for c in grp if c.get("magi_state") == "disabled"]

        if crashed:
            status = "alert"
            any_alert = True
        elif disabled:
            status = "standby"
            any_standby = True
            nominal_stacks += 1
        elif total == 0:
            status = "standby"
        else:
            status = "nominal"
            nominal_stacks += 1

        stacks[stack_key] = {
            "triad_name": triad_name,
            "status": status,
            "healthy": healthy,
            "total": total,
            "crashed": crashed,
            "disabled": disabled,
        }

    overall = "alert" if any_alert else ("standby" if any_standby else "nominal")
    total_containers = len(containers)
    total_healthy = sum(1 for c in containers if c.get("magi_state") == "healthy")
    sync_ratio = round((total_healthy / total_containers) * 100.0, 1) if total_containers else 100.0

    return {
        "overall": overall,
        "nominal_stacks": nominal_stacks,
        "total_healthy": total_healthy,
        "total_containers": total_containers,
        "sync_ratio": sync_ratio,
        "stacks": stacks,
    }


def create_app(
    settings: Optional[Settings] = None,
    docker_collector: Optional[DockerCollector] = None,
    pihole_collector: Optional[PiholeCollector] = None,
) -> FastAPI:
    cfg = settings or load_settings()
    docker_col = docker_collector or DockerCollector(cfg.docker_socket)
    pihole_col = pihole_collector or PiholeCollector(cfg)
    watchdog = WatchdogBridge(cfg.watchdog_state_dir, cfg.watchdog_disabled_env)

    app = FastAPI(title="MAGI-OS Homelab Command Center", version="1.0.0")
    templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

    app.state.settings = cfg
    app.state.docker = docker_col
    app.state.pihole = pihole_col
    app.state.watchdog = watchdog

    async def build_snapshot() -> dict[str, Any]:
        disabled = watchdog.get_disabled_containers()
        host_task = asyncio.to_thread(collect_host_metrics, cfg.host_appdata_path, cfg.host_data_path)
        docker_task = docker_col.list_homelab_containers(
            disabled_names=disabled,
            local_domain=cfg.local_domain,
            tailscale_domain=cfg.tailscale_domain,
            actual_port=cfg.actual_port,
        )
        pihole_task = pihole_col.collect()
        navidrome_task = collect_navidrome(cfg)
        cratedrop_task = collect_cratedrop(cfg)
        slskd_task = collect_slskd(cfg)

        host_m, docker_m, pihole_m, nav_m, crate_m, slskd_m = await asyncio.gather(
            host_task,
            docker_task,
            pihole_task,
            navidrome_task,
            cratedrop_task,
            slskd_task,
        )

        containers = docker_m.get("containers") or []
        triad = compute_triad_consensus(containers)

        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "config": {
                "local_domain": cfg.local_domain,
                "server_ip": cfg.server_ip,
                "tailscale_domain": cfg.tailscale_domain,
                "actual_port": cfg.actual_port,
                "urls": {
                    "pihole": f"http://pihole.{cfg.local_domain}",
                    "music": f"http://music.{cfg.local_domain}",
                    "crate": f"http://crate.{cfg.local_domain}",
                    "slskd": f"http://slskd.{cfg.local_domain}",
                    "sync": f"http://sync.{cfg.local_domain}",
                    "monitor": f"http://monitor.{cfg.local_domain}",
                    "kuma": f"http://kuma.{cfg.local_domain}",
                    "dockge": f"http://dockge.{cfg.local_domain}",
                    "homepage": f"http://homepage.{cfg.local_domain}",
                    "vaultwarden": f"https://{cfg.tailscale_domain}" if cfg.tailscale_domain else "http://localhost:8080",
                    "actual": f"https://{cfg.tailscale_domain}:{cfg.actual_port}" if cfg.tailscale_domain else f"http://localhost:{cfg.actual_port}",
                },
            },
            "host": host_m,
            "docker": docker_m,
            "triad": triad,
            "pihole": pihole_m,
            "media": {
                "navidrome": nav_m,
                "cratedrop": crate_m,
                "slskd": slskd_m,
            },
            "watchdog": watchdog.summary(),
        }

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "docker_socket_available": docker_col.socket_available(),
            "local_domain": cfg.local_domain,
        }

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "local_domain": cfg.local_domain,
                "server_ip": cfg.server_ip,
                "tailscale_domain": cfg.tailscale_domain,
                "actual_port": cfg.actual_port,
            },
        )

    @app.get("/api/snapshot")
    async def api_snapshot() -> dict[str, Any]:
        return await build_snapshot()

    @app.get("/api/stream")
    async def api_stream(request: Request) -> StreamingResponse:
        async def event_generator() -> AsyncGenerator[str, None]:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    snap = await build_snapshot()
                    yield f"event: telemetry\ndata: {json.dumps(snap)}\n\n"
                except Exception as exc:
                    yield f"event: error\ndata: {json.dumps({'error': str(exc)})}\n\n"
                await asyncio.sleep(cfg.poll_interval_sec)

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @app.post("/api/containers/{name}/{action}")
    async def control_container(name: str, action: str) -> dict[str, Any]:
        if name == "magi-ui" and action in {"stop", "disable"}:
            raise HTTPException(status_code=400, detail="Cannot disable MAGI-OS from inside itself.")

        try:
            if action == "disable":
                watchdog.mark_disabled(name)
                await docker_col.control_container(name, "stop")
                return {"ok": True, "container": name, "action": "disable", "watchdog_paused": True}
            if action == "enable":
                watchdog.mark_enabled(name)
                await docker_col.control_container(name, "start")
                return {"ok": True, "container": name, "action": "enable", "watchdog_paused": False}
            if action in {"start", "stop", "restart"}:
                return await docker_col.control_container(name, action)
            raise HTTPException(status_code=400, detail=f"Unsupported action: {action}")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/containers/{name}/logs")
    async def container_logs(name: str, tail: int = 80) -> dict[str, Any]:
        try:
            lines = await docker_col.get_container_logs(name, tail=tail)
            return {"container": name, "lines": lines}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/pihole/blocking")
    async def toggle_pihole_blocking(payload: PiholeBlockingRequest) -> dict[str, Any]:
        try:
            return await pihole_col.set_blocking(payload.enabled, timer_sec=payload.timer_sec)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/cratedrop/dispatch")
    async def cratedrop_dispatch(payload: CrateDispatchRequest) -> dict[str, Any]:
        url = payload.url.strip()
        if not url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="Please enter a full http:// or https:// URL.")
        try:
            return await dispatch_to_cratedrop(cfg, url)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return app


app = create_app()
