"""HTTP client for Computer 2. Uses a machine credential, never an operator session."""

from __future__ import annotations

import httpx


class DistributionUnavailable(Exception):
    """Computer 2 could not be reached or did not answer in time."""


class DistributionClient:
    def __init__(self, http: httpx.Client, service_token: str):
        self._http = http
        self._headers = {"Authorization": f"Bearer {service_token}"}

    def _call(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            return self._http.request(method, path, headers=self._headers, **kwargs)
        except httpx.TransportError as exc:
            raise DistributionUnavailable(type(exc).__name__) from None

    def scenario(self, scenario_id: str) -> httpx.Response:
        return self._call("GET", f"/internal/scenarios/{scenario_id}")

    def preview(self, payload: dict) -> httpx.Response:
        return self._call("POST", "/internal/targeting/preview", json=payload)

    def submit_run(self, envelope: dict) -> httpx.Response:
        return self._call("POST", "/internal/runs", json=envelope)

    def stop_run(self, run_id: str, envelope: dict) -> httpx.Response:
        return self._call("POST", f"/internal/runs/{run_id}/stop", json=envelope)

    def run_status(self, run_id: str) -> httpx.Response:
        return self._call("GET", f"/internal/runs/{run_id}/status")

    def recipients(self) -> httpx.Response:
        return self._call("GET", "/internal/sms-recipients")

    def add_recipient(self, payload: dict) -> httpx.Response:
        return self._call("POST", "/internal/sms-recipients", json=payload)

    def remove_recipient(self, recipient_id: str) -> httpx.Response:
        return self._call("DELETE", f"/internal/sms-recipients/{recipient_id}")

    def sms_gateway_check(self) -> httpx.Response:
        return self._call("GET", "/internal/sms-gateway/check")

    def record_observation(self, run_id: str, job_id: str, payload: dict) -> httpx.Response:
        return self._call("POST", f"/internal/runs/{run_id}/sms-jobs/{job_id}/observation", json=payload)


def build_http_client(base_url: str, ca_file: str | None, timeout: float) -> httpx.Client:
    """Certificate verification stays on; a local CA file is the supported LAN setup."""
    verify: bool | str = ca_file if ca_file else True
    return httpx.Client(base_url=base_url, verify=verify, timeout=timeout)
