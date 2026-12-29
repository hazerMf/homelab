"""Real host CPU, RAM, disk, temperature, and uptime metrics via psutil."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

import psutil

# Prime psutil's non-blocking CPU delta counter at import so the very first snapshot is accurate.
psutil.cpu_percent(interval=None)


def _disk_stats(path: Path) -> dict[str, Any]:
    target = path if path.exists() else Path("/")
    try:
        usage = psutil.disk_usage(str(target))
        return {
            "path": str(target),
            "used_gb": round(usage.used / (1024**3), 1),
            "total_gb": round(usage.total / (1024**3), 1),
            "percent": round(usage.percent, 1),
        }
    except Exception:
        return {"path": str(target), "used_gb": 0.0, "total_gb": 0.0, "percent": 0.0}


def _read_cpu_temp_c() -> Optional[float]:
    if hasattr(psutil, "sensors_temperatures"):
        try:
            temps = psutil.sensors_temperatures() or {}
            for key in ("coretemp", "k10temp", "cpu_thermal", "acpitz", "zenpower"):
                entries = temps.get(key)
                if entries:
                    vals = [e.current for e in entries if e.current and e.current > 0]
                    if vals:
                        return round(max(vals), 1)
            for entries in temps.values():
                vals = [e.current for e in entries if e.current and e.current > 0]
                if vals:
                    return round(max(vals), 1)
        except Exception:
            pass
    return None


def collect_host_metrics(appdata_path: Path, data_path: Path) -> dict[str, Any]:
    """Collect real live host CPU, RAM, storage, uptime, and temperature."""
    cpu_pct = round(psutil.cpu_percent(interval=None), 1)
    vm = psutil.virtual_memory()
    uptime_sec = max(0, int(time.time() - psutil.boot_time()))
    try:
        load_1m = round(psutil.getloadavg()[0], 2)
    except (AttributeError, OSError):
        load_1m = 0.0

    return {
        "cpu_pct": cpu_pct,
        "cpu_cores": psutil.cpu_count(logical=True) or 1,
        "cpu_temp_c": _read_cpu_temp_c(),
        "load_1m": load_1m,
        "ram_used_gb": round(vm.used / (1024**3), 2),
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "ram_pct": round(vm.percent, 1),
        "uptime_seconds": uptime_sec,
        "appdata_disk": _disk_stats(appdata_path),
        "data_disk": _disk_stats(data_path),
    }
