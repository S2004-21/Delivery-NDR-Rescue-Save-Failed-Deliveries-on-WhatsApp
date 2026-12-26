"""Tests for TMS client: retries, 429 Retry-After, pagination, and idempotent outbox."""

import httpx
import pytest
import respx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import Conversation, Outbox, OutboxStatus, Shipment
from app.tms.client import TMSClient, TMSError
from app.tms.outbox import execute_outbox_write, make_idempotency_key

BASE = "https://tms.example.test"


def _make_db():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    ship = Shipment(ndr_id="NDR-1", awb="AWB-1", tenant="t1", reason_code="unreachable", language="en")
    db.add(ship)
    db.flush()
    conv = Conversation(shipment_id=ship.id, awb="AWB-1", state="WRITING", language="en", reason_flow="unreachable")
    db.add(conv)
    db.commit()
    return db, ship, conv


@pytest.mark.asyncio
@respx.mock
async def test_500_then_200_retries_with_same_idempotency_key():
    seen_keys: list[str] = []
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        seen_keys.append(request.headers.get("Idempotency-Key", ""))
        if calls["n"] == 1:
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json={"status": "scheduled"})

    respx.post(f"{BASE}/v1/shipments/AWB-1/reattempt").mock(side_effect=handler)
    client = TMSClient(BASE, backoff_base_seconds=0.01, jitter_seconds=0.0, rate_limit_per_minute=600)

    status, body = await client.post_action(
        "key-1", "AWB-1", "reattempt", {"date": "2026-12-28", "slot": "evening"}, idempotency_key="idem-abc"
    )
    assert status == 200
    assert body["status"] == "scheduled"
    assert calls["n"] == 2
    assert seen_keys == ["idem-abc", "idem-abc"]


@pytest.mark.asyncio
@respx.mock
async def test_429_honours_retry_after():
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.02"}, json={"error": "rate"})
        return httpx.Response(200, json={"ok": True})

    respx.get(f"{BASE}/v1/shipments/AWB-1").mock(side_effect=handler)
    client = TMSClient(BASE, backoff_base_seconds=0.01, jitter_seconds=0.0, rate_limit_per_minute=600)

    data = await client.get_shipment("key-1", "AWB-1")
    assert data == {"ok": True}
    assert calls["n"] == 2


@pytest.mark.asyncio
@respx.mock
async def test_400_is_not_retried():
    route = respx.post(f"{BASE}/v1/shipments/AWB-1/reattempt").mock(
        return_value=httpx.Response(400, json={"error": "sunday_not_allowed"})
    )
    client = TMSClient(BASE, max_retries=3, backoff_base_seconds=0.01, rate_limit_per_minute=600)
    with pytest.raises(TMSError) as exc_info:
        await client.post_action("key-1", "AWB-1", "reattempt", {"date": "2026-12-27"}, idempotency_key="k1")
    assert exc_info.value.status_code == 400
    assert exc_info.value.retryable is False
    assert route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_pagination_three_pages():
    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page")
        if page == "1":
            return httpx.Response(200, json={"items": [{"id": "n1", "awb": "A1"}], "next_page": 2})
        if page == "2":
            return httpx.Response(200, json={"items": [{"id": "n2", "awb": "A2"}], "next_page": 3})
        return httpx.Response(200, json={"items": [{"id": "n3", "awb": "A3"}], "next_page": None})

    respx.get(f"{BASE}/v1/ndr").mock(side_effect=handler)
    client = TMSClient(BASE, rate_limit_per_minute=600)
    items = await client.list_ndrs("key-1")
    assert [x["id"] for x in items] == ["n1", "n2", "n3"]


@pytest.mark.asyncio
@respx.mock
async def test_timeout_after_successful_write_reconciles_confirmed():
    db, ship, conv = _make_db()
    respx.post(f"{BASE}/v1/shipments/AWB-1/reattempt").mock(
        side_effect=httpx.ReadTimeout("response lost")
    )
    respx.get(f"{BASE}/v1/shipments/AWB-1").mock(
        return_value=httpx.Response(
            200,
            json={
                "awb": "AWB-1",
                "status": "reattempt_scheduled",
                "timeline": [{"event": "reattempt_scheduled", "date": "2026-12-28", "slot": "evening"}],
            },
        )
    )
    client = TMSClient(BASE, max_retries=1, backoff_base_seconds=0.01, jitter_seconds=0.0, rate_limit_per_minute=600)
    row = await execute_outbox_write(
        db,
        client,
        api_key="key-1",
        conversation=conv,
        tenant=ship.tenant,
        ndr_id=ship.ndr_id,
        awb=ship.awb,
        action="reattempt",
        payload={"date": "2026-12-28", "slot": "evening", "note": "ok"},
    )
    assert row.status == OutboxStatus.CONFIRMED
    assert row.response_body["reconciled"] is True


@pytest.mark.asyncio
@respx.mock
async def test_timeout_without_timeline_evidence_marks_unknown():
    db, ship, conv = _make_db()
    respx.post(f"{BASE}/v1/shipments/AWB-1/reattempt").mock(
        side_effect=httpx.ReadTimeout("response lost")
    )
    respx.get(f"{BASE}/v1/shipments/AWB-1").mock(
        return_value=httpx.Response(200, json={"awb": "AWB-1", "status": "open", "timeline": []})
    )
    client = TMSClient(BASE, max_retries=1, backoff_base_seconds=0.01, jitter_seconds=0.0, rate_limit_per_minute=600)
    row = await execute_outbox_write(
        db,
        client,
        api_key="key-1",
        conversation=conv,
        tenant=ship.tenant,
        ndr_id=ship.ndr_id,
        awb=ship.awb,
        action="reattempt",
        payload={"date": "2026-12-28", "slot": "evening"},
    )
    assert row.status == OutboxStatus.UNKNOWN


@pytest.mark.asyncio
@respx.mock
async def test_duplicate_outcome_writes_once():
    db, ship, conv = _make_db()
    route = respx.post(f"{BASE}/v1/shipments/AWB-1/reattempt").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    client = TMSClient(BASE, rate_limit_per_minute=600)
    payload = {"date": "2026-12-28", "slot": "morning"}

    r1 = await execute_outbox_write(
        db, client, api_key="k", conversation=conv, tenant="t1", ndr_id="NDR-1", awb="AWB-1", action="reattempt", payload=payload
    )
    r2 = await execute_outbox_write(
        db, client, api_key="k", conversation=conv, tenant="t1", ndr_id="NDR-1", awb="AWB-1", action="reattempt", payload=payload
    )
    assert r1.id == r2.id
    assert r1.idempotency_key == make_idempotency_key("t1", "NDR-1", "reattempt", payload)
    assert route.call_count == 1
    assert len(db.scalars(select(Outbox)).all()) == 1
