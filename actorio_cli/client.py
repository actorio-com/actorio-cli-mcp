from dataclasses import dataclass
from urllib.parse import quote

import httpx


@dataclass
class ApiError(Exception):
    code: str
    message: str
    status: int

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


class Client:
    def __init__(self, *, base_url: str, token: str | None, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._http = httpx.Client(timeout=timeout)
        # Populated by _handle on every response that has X-Credits-* headers
        self.last_credits: dict | None = None

    def _headers(self) -> dict:
        h = {"Accept": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _capture_credits(self, resp: httpx.Response) -> None:
        if "X-Credits-Cost" in resp.headers:
            self.last_credits = {
                "cost": int(resp.headers["X-Credits-Cost"]),
                "remaining": int(resp.headers.get("X-Credits-Remaining", 0)),
                "reset": resp.headers.get("X-Credits-Reset", ""),
                "warning": resp.headers.get("X-Credits-Warning"),
            }

    def _handle(self, resp: httpx.Response) -> dict:
        self._capture_credits(resp)
        if resp.status_code >= 400:
            try:
                err = resp.json().get("error", {})
                code = err.get("code", "unknown")
                msg = err.get("message", resp.text)
            except Exception:
                code = "unknown"
                msg = resp.text
            raise ApiError(code=code, message=msg, status=resp.status_code)
        return resp.json()

    def device_start(self, *, label: str) -> dict:
        resp = self._http.post(
            f"{self.base_url}/cli/v1/auth/device/start",
            json={"label": label},
        )
        return self._handle(resp)

    def device_poll(self, device_code: str) -> dict:
        resp = self._http.post(
            f"{self.base_url}/cli/v1/auth/device/poll",
            json={"device_code": device_code},
        )
        return self._handle(resp)

    def me(self) -> dict:
        resp = self._http.get(
            f"{self.base_url}/cli/v1/me",
            headers=self._headers(),
        )
        return self._handle(resp)

    def usage(self) -> dict:
        resp = self._http.get(
            f"{self.base_url}/cli/v1/usage",
            headers=self._headers(),
        )
        return self._handle(resp)

    def search(self, kind: str, params: dict, *, limit: int | None = None,
               offset: int | None = None, page: int | None = None) -> dict:
        q = dict(params)
        if limit is not None:
            q["limit"] = limit
        if offset is not None:
            q["offset"] = offset
        if page is not None:  # legacy page-based pagination still accepted
            q["page"] = page
        resp = self._http.get(
            f"{self.base_url}/cli/v1/{kind}/search",
            params=q,
            headers=self._headers(),
        )
        return self._handle(resp)

    def open_sheet(self, kind: str, params: dict, *, refresh: bool = False,
                   timeout: float = 90.0) -> dict:
        """Run a search and open all its rows as a sheet. Charges a flat
        credit for a new sheet; empty and repeated searches are free.
        Returns {sheet, rows, summary, credits_charged, reused, reason?}."""
        resp = self._http.post(
            f"{self.base_url}/cli/v1/sheets",
            json={"kind": kind, "params": params, "refresh": refresh},
            headers=self._headers(),
            timeout=timeout,
        )
        return self._handle(resp)

    def query_sheet(self, sheet_id: str, spec: dict) -> dict:
        """Free: filter, sort, page or total an opened sheet."""
        resp = self._http.post(
            f"{self.base_url}/cli/v1/sheets/{quote(sheet_id, safe='')}/query",
            json=spec,
            headers=self._headers(),
        )
        return self._handle(resp)

    def purchase_info(self) -> dict:
        resp = self._http.get(
            f"{self.base_url}/cli/v1/credits/purchase-info",
            headers=self._headers(),
        )
        return self._handle(resp)
