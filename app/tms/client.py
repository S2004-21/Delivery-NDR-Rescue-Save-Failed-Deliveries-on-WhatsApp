"""Async TMS API client with per-key rate limiting, retries, and pagination."""

import asyncio
import logging
import random
from typing import Any

import httpx

from app.tms.ratelimit import KeyedRateLimiter

logger = logging.getLogger(__name__)


class TMSError(Exception):
    """Base error for TMS interactions."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
        response_body: Any = None,
        transport_error: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.response_body = response_body
        self.transport_error = transport_error


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, min(float(value.strip()), 60.0))
    except ValueError:
        return None


def _safe_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return {"raw_text": response.text[:500]}


class TMSClient:
    """Async HTTP client for the Dellivery TMS sandbox."""

    def __init__(
        self,
        base_url: str,
        *,
        rate_limit_per_minute: float = 25.0,
        timeout_seconds: float = 15.0,
        max_retries: int = 3,
        backoff_base_seconds: float = 0.25,
        jitter_seconds: float = 0.1,
        rate_limiter: KeyedRateLimiter | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_base_seconds = backoff_base_seconds
        self.jitter_seconds = jitter_seconds
        self.rate_limiter = rate_limiter or KeyedRateLimiter(rate_limit_per_minute)
        self._transport = transport

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(self.timeout_seconds),
            transport=self._transport,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        api_key: str | None = None,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        priority: str = "high",
    ) -> tuple[int, Any]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        last_exc: TMSError | None = None
        async with self._build_client() as client:
            for attempt in range(self.max_retries + 1):
                if api_key:
                    await self.rate_limiter.acquire(api_key, priority=priority)
                try:
                    response = await client.request(
                        method, path, params=params, json=json_body, headers=headers
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = TMSError(
                        f"TMS transport error on {method} {path}: {type(exc).__name__}",
                        retryable=True,
                        transport_error=True,
                    )
                    if attempt >= self.max_retries:
                        raise last_exc from exc
                    delay = self._backoff_delay(attempt, None)
                    logger.warning("TMS %s %s transport error, retrying in %.2fs", method, path, delay)
                    await asyncio.sleep(delay)
                    continue

                status = response.status_code
                body = _safe_json(response)

                if 200 <= status < 300:
                    return status, body

                if status == 429 or 500 <= status < 600:
                    retry_after = (
                        _parse_retry_after(response.headers.get("Retry-After"))
                        if status == 429
                        else None
                    )
                    last_exc = TMSError(
                        f"TMS returned {status} on {method} {path}",
                        status_code=status,
                        retryable=True,
                        response_body=body,
                    )
                    if attempt >= self.max_retries:
                        raise last_exc
                    delay = self._backoff_delay(attempt, retry_after)
                    logger.warning(
                        "TMS %s %s returned %s (attempt %d/%d), retrying in %.2fs",
                        method,
                        path,
                        status,
                        attempt + 1,
                        self.max_retries + 1,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue

                # Non-retryable 4xx
                raise TMSError(
                    f"TMS rejected {method} {path} with {status}",
                    status_code=status,
                    retryable=False,
                    response_body=body,
                )

        if last_exc is not None:
            raise last_exc
        raise TMSError(f"TMS request {method} {path} failed unexpectedly")

    def _backoff_delay(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return retry_after
        jitter = random.uniform(0.0, self.jitter_seconds) if self.jitter_seconds > 0 else 0.0
        return (self.backoff_base_seconds * (2**attempt)) + jitter

    async def create_sandbox_tenant(self, name: str) -> dict[str, Any]:
        _, body = await self._request("POST", "/v1/sandbox/tenants", json_body={"name": name})
        return body if isinstance(body, dict) else {"data": body}

    async def create_sandbox_ndr(
        self,
        api_key: str,
        *,
        reason_code: str,
        language: str = "en",
        customer_name: str = "Test Customer",
    ) -> dict[str, Any]:
        _, body = await self._request(
            "POST",
            "/v1/sandbox/ndr",
            api_key=api_key,
            json_body={
                "reason_code": reason_code,
                "language": language,
                "customer_name": customer_name,
            },
            priority="high",
        )
        return body if isinstance(body, dict) else {"data": body}

    async def list_ndrs(
        self,
        api_key: str,
        *,
        status: str = "open",
        per_page: int = 50,
        awb: str | None = None,
        priority: str = "low",
        max_pages: int = 50,
    ) -> list[dict[str, Any]]:
        """Paginate through NDRs until next_page is null."""
        items: list[dict[str, Any]] = []
        page: int | None = 1
        seen_pages = 0

        while page is not None and seen_pages < max_pages:
            params: dict[str, Any] = {"status": status, "page": page, "per_page": per_page}
            if awb:
                params["awb"] = awb
            _, body = await self._request(
                "GET",
                "/v1/ndr",
                api_key=api_key,
                params=params,
                priority=priority,
            )
            seen_pages += 1
            if isinstance(body, list):
                items.extend(x for x in body if isinstance(x, dict))
                break
            if not isinstance(body, dict):
                break
            page_items = body.get("items") or body.get("data") or body.get("ndrs") or []
            if isinstance(page_items, list):
                items.extend(x for x in page_items if isinstance(x, dict))
            next_page = body.get("next_page")
            if next_page is None or next_page == page:
                break
            try:
                page = int(next_page)
            except (TypeError, ValueError):
                break
        return items

    async def get_shipment(
        self,
        api_key: str,
        awb: str,
        *,
        priority: str = "high",
    ) -> dict[str, Any]:
        _, body = await self._request(
            "GET", f"/v1/shipments/{awb}", api_key=api_key, priority=priority
        )
        return body if isinstance(body, dict) else {"data": body}

    async def check_pincode(
        self,
        api_key: str,
        pincode: str,
        *,
        priority: str = "high",
    ) -> dict[str, Any]:
        _, body = await self._request(
            "GET", f"/v1/pincodes/{pincode}", api_key=api_key, priority=priority
        )
        return body if isinstance(body, dict) else {"data": body}

    async def register_webhook(self, api_key: str, url: str) -> dict[str, Any]:
        _, body = await self._request(
            "POST", "/v1/webhooks", api_key=api_key, json_body={"url": url}, priority="low"
        )
        return body if isinstance(body, dict) else {"data": body}

    async def post_action(
        self,
        api_key: str,
        awb: str,
        action: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str,
    ) -> tuple[int, Any]:
        action_paths = {
            "reattempt": f"/v1/shipments/{awb}/reattempt",
            "address": f"/v1/shipments/{awb}/address",
            "prepaid": f"/v1/shipments/{awb}/payment-mode",
            "payment-mode": f"/v1/shipments/{awb}/payment-mode",
            "rto": f"/v1/shipments/{awb}/rto",
            "opt-out": f"/v1/shipments/{awb}/opt-out",
            "opt_out": f"/v1/shipments/{awb}/opt-out",
        }
        path = action_paths.get(action)
        if not path:
            raise ValueError(f"Unsupported TMS action: {action}")
        return await self._request(
            "POST",
            path,
            api_key=api_key,
            json_body=payload,
            idempotency_key=idempotency_key,
            priority="high",
        )
