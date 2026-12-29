"""Pi-hole v6 REST API collector (stats summary + pause/resume ad-blocking)."""
from __future__ import annotations

from typing import Any, Optional

import httpx

from app.config import Settings


class PiholeCollector:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._sid: Optional[str] = None

    async def _authenticate(self, client: httpx.AsyncClient) -> Optional[str]:
        if not self.settings.pihole_password:
            return None
        resp = await client.post(
            f"{self.settings.pihole_url}/api/auth",
            json={"password": self.settings.pihole_password},
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        session = data.get("session") or {}
        if session.get("valid") and session.get("sid"):
            self._sid = str(session["sid"])
            return self._sid
        return None

    async def _request(
        self,
        client: httpx.AsyncClient,
        method: str,
        path: str,
        json_body: Optional[dict[str, Any]] = None,
    ) -> httpx.Response:
        if not self._sid:
            await self._authenticate(client)
        headers = {"sid": self._sid} if self._sid else {}
        resp = await client.request(method, f"{self.settings.pihole_url}{path}", headers=headers, json=json_body)
        if resp.status_code == 401 and self.settings.pihole_password:
            self._sid = None
            await self._authenticate(client)
            headers = {"sid": self._sid} if self._sid else {}
            resp = await client.request(method, f"{self.settings.pihole_url}{path}", headers=headers, json=json_body)
        return resp

    async def collect(self) -> dict[str, Any]:
        if not self.settings.pihole_url:
            return {"available": False, "blocking": None, "queries_total": 0, "queries_blocked": 0, "percent_blocked": 0.0}

        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                summary_resp = await self._request(client, "GET", "/api/stats/summary")
                blocking_resp = await self._request(client, "GET", "/api/dns/blocking")

                if summary_resp.status_code != 200:
                    return {
                        "available": False,
                        "error": f"Pi-hole API HTTP {summary_resp.status_code}",
                        "blocking": None,
                        "queries_total": 0,
                        "queries_blocked": 0,
                        "percent_blocked": 0.0,
                    }

                summary = summary_resp.json()
                queries = summary.get("queries") or {}
                blocking_data = blocking_resp.json() if blocking_resp.status_code == 200 else {}
                blocking_state = blocking_data.get("blocking")
                is_enabled = blocking_state == "enabled" if isinstance(blocking_state, str) else bool(blocking_state)

                return {
                    "available": True,
                    "error": "",
                    "blocking": is_enabled,
                    "timer_sec": blocking_data.get("timer"),
                    "queries_total": int(queries.get("total", 0)),
                    "queries_blocked": int(queries.get("blocked", 0)),
                    "percent_blocked": round(float(queries.get("percent_blocked", 0.0)), 1),
                    "active_clients": int((summary.get("clients") or {}).get("active", 0)),
                }
        except Exception as exc:
            return {
                "available": False,
                "error": str(exc),
                "blocking": None,
                "queries_total": 0,
                "queries_blocked": 0,
                "percent_blocked": 0.0,
            }

    async def set_blocking(self, enabled: bool, timer_sec: Optional[int] = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"blocking": enabled}
        if not enabled and timer_sec:
            payload["timer"] = timer_sec

        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await self._request(client, "POST", "/api/dns/blocking", json_body=payload)
            if resp.status_code not in (200, 204):
                raise RuntimeError(f"Pi-hole blocking update failed ({resp.status_code}): {resp.text.strip()}")
            data = resp.json() if resp.content else {}
            return {
                "ok": True,
                "blocking": data.get("blocking", "enabled" if enabled else "disabled"),
                "timer": data.get("timer", timer_sec),
            }
