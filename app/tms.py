"""Client for the courier's TMS (transport management system) API."""

import time

import httpx2

MAX_ATTEMPTS = 4
RETRY_PAUSE_SECONDS = 0.5


class TmsRejected(Exception):
    """The TMS understood the request and refused it (a 4xx). Retrying will not help."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code


class TmsUnavailable(Exception):
    """No clear answer from the TMS after several tries."""


class TmsClient:
    def __init__(self, base_url: str, api_key: str, transport: httpx2.BaseTransport | None = None):
        self._http = httpx2.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx2.Timeout(8.0, connect=3.0),
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def find_ndr(self, awb: str) -> dict | None:
        """The failed-delivery record for one shipment, or None if there is none."""
        body = self._call("GET", "/v1/ndr", params={"awb": awb})
        return body["data"][0] if body["data"] else None

    def schedule_reattempt(self, awb: str, date: str, slot: str, idempotency_key: str) -> dict:
        """Book a new delivery attempt. Safe to call again with the same key."""
        return self._call(
            "POST",
            f"/v1/shipments/{awb}/reattempt",
            json={"date": date, "slot": slot},
            headers={"Idempotency-Key": idempotency_key},
        )

    def _call(self, method: str, path: str, **kwargs) -> dict:
        """Send one request, trying again while the answer is unclear.

        A timeout, a dropped connection or a 5xx says nothing about whether the TMS
        acted, so the same request is sent again. Writes carry an idempotency key,
        so a repeat cannot book twice. A 4xx is a clear "no" and is not retried.
        """
        for _ in range(MAX_ATTEMPTS):
            try:
                response = self._http.request(method, path, **kwargs)
            except httpx2.TransportError:
                time.sleep(RETRY_PAUSE_SECONDS)
                continue
            status = response.status_code
            if status == 429:
                # Rate limited: the TMS says how many seconds to wait.
                time.sleep(float(response.headers.get("retry-after", "1")))
            elif status >= 500:
                time.sleep(RETRY_PAUSE_SECONDS)
            elif status >= 400:
                error = response.json().get("error", {})
                raise TmsRejected(status, error.get("code", ""), error.get("message", ""))
            else:
                return response.json()
        raise TmsUnavailable(f"{method} {path}: no clear answer after {MAX_ATTEMPTS} tries")
