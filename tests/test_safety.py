"""Safety tests: PII masking before LLM, address never sent to LLM, log redaction, encryption."""

import logging
from types import SimpleNamespace

import pytest

from app.agent.machine import ConversationSnapshot, process_customer_message
from app.agent.safety import mask_pii
from app.brand import BrandConfig
from app.config import Settings
from app.crypto import decrypt_secret, encrypt_secret
from app.logging_utils import RedactingFilter, redact_sensitive
from app.models import ConversationState


class _SpyLLMClient:
    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.messages = self

    async def create(self, **kwargs):
        for m in kwargs.get("messages", []):
            self.prompts.append(str(m.get("content", "")))
        return SimpleNamespace(
            content=[
                SimpleNamespace(
                    text='{"intent":"unclear","date_phrase":null,"slot":null,"language":"en","confidence":0.2}'
                )
            ],
            usage=SimpleNamespace(input_tokens=40, output_tokens=20),
        )


def test_mask_pii_scrubs_all_fields():
    raw = "I am Priya Sharma, email priya@example.com phone 9876543210 pin 560001 flat 42B"
    masked = mask_pii(raw, customer_name="Priya Sharma")
    assert "Priya" not in masked
    assert "Sharma" not in masked
    assert "priya@example.com" not in masked
    assert "9876543210" not in masked
    assert "560001" not in masked
    assert "[NAME]" in masked
    assert "[EMAIL]" in masked
    assert "[PHONE]" in masked
    assert "[PINCODE]" in masked
    assert "[ADDR_NUM]" in masked


@pytest.mark.asyncio
async def test_pii_is_masked_before_llm_call():
    spy = _SpyLLMClient()
    snap = ConversationSnapshot(
        state=ConversationState.AWAITING_REPLY,
        awb="AWB-9",
        language="en",
        reason_flow="unreachable",
        customer_name="Priya Sharma",
    )
    await process_customer_message(
        snap,
        "Hey I am Priya Sharma, email priya@example.com phone 9876543210 what is this",
        brand=BrandConfig(),
        anthropic_api_key="test-key",
        allow_llm=True,
        llm_client=spy,
    )
    assert len(spy.prompts) == 1
    sent = spy.prompts[0]
    assert "Priya" not in sent
    assert "Sharma" not in sent
    assert "priya@example.com" not in sent
    assert "9876543210" not in sent
    assert "[NAME]" in sent
    assert "[EMAIL]" in sent
    assert "[PHONE]" in sent


@pytest.mark.asyncio
async def test_free_text_address_never_sent_to_llm():
    spy = _SpyLLMClient()
    snap = ConversationSnapshot(
        state=ConversationState.COLLECTING,
        awb="AWB-9",
        language="en",
        reason_flow="wrong_address",
        customer_name="Customer",
        context={"flow": "address"},
    )
    await process_customer_message(
        snap,
        "House 17B, Indiranagar 2nd Stage, near BDA Complex, Bengaluru 560038",
        brand=BrandConfig(),
        anthropic_api_key="test-key",
        allow_llm=True,
        llm_client=spy,
    )
    assert spy.prompts == []


def test_log_redaction_filter():
    secret = "sk-ant-api03-ABCDEF1234567890"
    msg = f"Calling with key {secret} Bearer mysecretkey1234 phone 9876543210 email a@b.com pin 560001"
    redacted = redact_sensitive(msg)
    assert secret not in redacted
    assert "mysecretkey1234" not in redacted
    assert "9876543210" not in redacted
    assert "a@b.com" not in redacted
    assert "560001" not in redacted

    record = logging.LogRecord("test", logging.INFO, "", 1, msg, (), None)
    assert RedactingFilter().filter(record) is True
    assert secret not in record.msg


def test_encrypt_secret_bound_to_conversation_aad():
    token = encrypt_secret("tms-live-secret-xyz", "app-secret-1", aad="conv-1")
    assert "tms-live-secret-xyz" not in token
    assert decrypt_secret(token, "app-secret-1", aad="conv-1") == "tms-live-secret-xyz"
    with pytest.raises(ValueError):
        decrypt_secret(token, "app-secret-1", aad="conv-2")


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("", "sqlite:///./ndr_rescue.db"),
        ("   ", "sqlite:///./ndr_rescue.db"),
        (
            "psql 'postgresql://user:pass@ep-demo.neon.tech/neondb?sslmode=require'",
            "postgresql+psycopg://user:pass@ep-demo.neon.tech/neondb?sslmode=require",
        ),
        (
            '"postgres://user:pass@ep-demo.neon.tech/neondb"',
            "postgresql+psycopg://user:pass@ep-demo.neon.tech/neondb",
        ),
        (
            "DATABASE_URL=postgresql://user:pass@ep-demo.neon.tech/neondb",
            "postgresql+psycopg://user:pass@ep-demo.neon.tech/neondb",
        ),
    ],
)
def test_database_url_normalization(raw, expected):
    cfg = Settings(database_url=raw, _env_file=None)
    assert cfg.database_url == expected
