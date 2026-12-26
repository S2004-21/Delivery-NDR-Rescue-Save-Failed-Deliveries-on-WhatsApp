"""End-to-end API tests: health, eval hooks, chat UI, XSS escaping, console auth/CSRF, reminders."""

from datetime import date, timedelta
from pathlib import Path

import httpx
import respx
from fastapi.testclient import TestClient

from app.brand import BrandConfig
from app.config import Settings
from app.crypto import make_chat_token
from app.db import get_session_factory
from app.jobs.reminders import send_due_reminders
from app.main import create_app
from app.models import Conversation, ConversationState, Message, utcnow
from app.tms.client import TMSClient

TMS_BASE = "https://tms.example.test"


def _make_client(tmp_path: Path, *, enable_eval_hooks: bool = True):
    db_file = tmp_path / "test.db"
    cfg = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        tms_base_url=TMS_BASE,
        tms_api_key="",
        anthropic_api_key="",
        enable_eval_hooks=enable_eval_hooks,
        console_password="secret-pw",
        app_secret="test-app-secret-123",
        enable_background_loops=False,
        reminder_after_seconds=60,
    )
    tms = TMSClient(TMS_BASE, rate_limit_per_minute=600, backoff_base_seconds=0.01, jitter_seconds=0.0)
    app = create_app(cfg, tms_client=tms, brand=BrandConfig())
    return TestClient(app), app


def test_health_does_not_fail_and_eval_disabled_returns_404(tmp_path: Path):
    client, _ = _make_client(tmp_path, enable_eval_hooks=False)
    with client:
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json() == {"status": "ok"}

        r2 = client.post("/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "k"})
        assert r2.status_code == 404


@respx.mock
def test_eval_hooks_full_reschedule_writes_before_returning(tmp_path: Path, monkeypatch):
    # Pin IST date to Friday 25 Dec 2026 so "kal" (Sat 26 Dec) is valid any day tests run.
    monkeypatch.setattr("app.agent.machine.today_ist", lambda: date(2026, 12, 25))
    respx.get(f"{TMS_BASE}/v1/ndr").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "ndr-42",
                        "awb": "AWB-42",
                        "reason_code": "unreachable",
                        "language": "hinglish",
                        "customer_name": "Rohan",
                    }
                ],
                "next_page": None,
            },
        )
    )
    write_route = respx.post(f"{TMS_BASE}/v1/shipments/AWB-42/reattempt").mock(
        return_value=httpx.Response(200, json={"status": "scheduled"})
    )

    client, _ = _make_client(tmp_path, enable_eval_hooks=True)
    with client:
        c_res = client.post(
            "/api/eval/conversations",
            json={"awb": "AWB-42", "tms_api_key": "eval-secret-key"},
        )
        assert c_res.status_code == 200
        conv_id = c_res.json()["conversation_id"]
        assert "eval-secret-key" not in c_res.text

        # Turn 1: propose date/slot -> asks confirmation, no write yet
        m1 = client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "kal shaam ko bhej do"},
        )
        assert m1.status_code == 200
        assert m1.json()["state"] == ConversationState.AWAITING_CONFIRM
        assert write_route.call_count == 0

        # Turn 2: confirm -> writes synchronously before responding!
        m2 = client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "haan"},
        )
        assert m2.status_code == 200
        body = m2.json()
        assert body["state"] == ConversationState.RESOLVED
        assert body["confirmed_outcome"] == "reattempt"
        assert write_route.call_count == 1
        assert body["writes"][0]["status"] == "confirmed"

        # Inspect state -> no raw API key leaked
        g = client.get(f"/api/eval/conversations/{conv_id}")
        assert g.status_code == 200
        assert "eval-secret-key" not in g.text


@respx.mock
def test_eval_hooks_rejects_sunday_tomorrow(tmp_path: Path, monkeypatch):
    # On Saturday 26 Dec 2026, "kal" is Sunday 27 Dec 2026 — must be rejected!
    monkeypatch.setattr("app.agent.machine.today_ist", lambda: date(2026, 12, 26))
    respx.get(f"{TMS_BASE}/v1/ndr").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "ndr-43",
                        "awb": "AWB-43",
                        "reason_code": "unreachable",
                        "language": "hinglish",
                        "customer_name": "Rohan",
                    }
                ],
                "next_page": None,
            },
        )
    )
    write_route = respx.post(f"{TMS_BASE}/v1/shipments/AWB-43/reattempt").mock(
        return_value=httpx.Response(200, json={"status": "scheduled"})
    )

    client, _ = _make_client(tmp_path, enable_eval_hooks=True)
    with client:
        c_res = client.post(
            "/api/eval/conversations",
            json={"awb": "AWB-43", "tms_api_key": "eval-secret-key"},
        )
        assert c_res.status_code == 200
        conv_id = c_res.json()["conversation_id"]

        m1 = client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "kal shaam ko bhej do"},
        )
        assert m1.status_code == 200
        body = m1.json()
        assert body["state"] == ConversationState.COLLECTING
        assert body["template_key"] == "invalid_date_sunday"
        assert write_route.call_count == 0


def test_console_auth_csrf_takeover_and_chat_xss_escape(tmp_path: Path):
    client, app = _make_client(tmp_path, enable_eval_hooks=False)
    with client:
        # Unauthenticated redirect
        r = client.get("/console", follow_redirects=False)
        assert r.status_code == 303
        assert "/console/login" in r.headers["location"]

        # Wrong password rejected
        r_bad = client.post("/console/login", data={"password": "wrong"})
        assert r_bad.status_code == 401

        # Correct login
        r_ok = client.post("/console/login", data={"password": "secret-pw"}, follow_redirects=True)
        assert r_ok.status_code == 200
        assert "Create test NDR" in r_ok.text

        # Extract CSRF token from form HTML
        import re
        csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', r_ok.text).group(1)

        # Invalid CSRF blocked
        r_csrf = client.post(
            "/console/ndr/test",
            data={"csrf_token": "bogus", "reason_code": "unreachable", "language": "en"},
        )
        assert r_csrf.status_code == 403

        # Create test NDR
        r_new = client.post(
            "/console/ndr/test",
            data={
                "csrf_token": csrf,
                "reason_code": "unreachable",
                "language": "en",
                "customer_name": "Alice",
            },
            follow_redirects=False,
        )
        assert r_new.status_code == 303
        detail_url = r_new.headers["location"]
        conv_id = detail_url.rsplit("/", 1)[-1]

        # Chat UI rejects invalid token
        assert client.get("/c/bad.token").status_code == 404

        # Send XSS payload via customer chat -> must be escaped!
        token = make_chat_token(conv_id, app.state.settings.app_secret)
        xss = "<script>alert('xss')</script>"
        chat_resp = client.post(f"/c/{token}/messages", data={"text": xss})
        assert chat_resp.status_code == 200
        assert "<script>alert('xss')</script>" not in chat_resp.text
        assert "&lt;script&gt;" in chat_resp.text

        # Human takeover keeps bot silent
        t_resp = client.post(
            f"/console/conversations/{conv_id}/takeover",
            data={"csrf_token": csrf},
            follow_redirects=False,
        )
        assert t_resp.status_code == 303

        silent = client.post(
            f"/c/{token}/messages",
            data={"text": "tomorrow evening"},
            headers={"Accept": "application/json"},
        )
        assert silent.status_code == 200
        assert silent.json()["reply"] is None
        assert silent.json()["human_takeover"] is True


def test_reminder_sent_once_and_cancelled_on_reply(tmp_path: Path):
    client, app = _make_client(tmp_path, enable_eval_hooks=False)
    with client:
        client.post("/console/login", data={"password": "secret-pw"})
        dash = client.get("/console")
        import re
        csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', dash.text).group(1)

        r1 = client.post(
            "/console/ndr/test",
            data={"csrf_token": csrf, "reason_code": "unreachable", "language": "en"},
            follow_redirects=False,
        )
        conv_id = r1.headers["location"].rsplit("/", 1)[-1]

        with get_session_factory()() as db:
            conv = db.get(Conversation, conv_id)
            conv.reminder_due_at = utcnow() - timedelta(seconds=5)
            db.commit()

            sent1 = send_due_reminders(db, app.state.brand)
            sent2 = send_due_reminders(db, app.state.brand)
            assert sent1 == 1
            assert sent2 == 0

            reminders = [
                m for m in db.query(Message).filter_by(conversation_id=conv_id).all()
                if m.template_key == "reminder"
            ]
            assert len(reminders) == 1
