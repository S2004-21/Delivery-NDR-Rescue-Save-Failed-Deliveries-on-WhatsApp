"""Authenticated encryption and signed tokens using only Python stdlib.

Uses HMAC-SHA256 in CTR-like keystream mode with Encrypt-then-MAC (bound to optional
associated data such as conversation ID), avoiding extra native dependencies on
bleeding-edge Python versions while preserving confidentiality and integrity.
"""

import base64
import hashlib
import hmac
import secrets


def _derive_keys(secret: str, context: bytes = b"") -> tuple[bytes, bytes]:
    master = hashlib.sha256(secret.encode("utf-8") + b"\x00" + context).digest()
    enc_key = hmac.new(master, b"enc", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"mac", hashlib.sha256).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str, app_secret: str, aad: str = "") -> str:
    """Encrypt a string with Encrypt-then-MAC bound to optional AAD."""
    if not plaintext:
        return ""
    enc_key, mac_key = _derive_keys(app_secret, b"secret-box")
    nonce = secrets.token_bytes(16)
    raw = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(raw))
    ciphertext = bytes(a ^ b for a, b in zip(raw, stream, strict=True))
    aad_bytes = aad.encode("utf-8")
    tag = hmac.new(mac_key, nonce + b"|" + aad_bytes + b"|" + ciphertext, hashlib.sha256).digest()
    blob = nonce + tag + ciphertext
    return base64.urlsafe_b64encode(blob).decode("ascii")


def decrypt_secret(token: str, app_secret: str, aad: str = "") -> str:
    """Decrypt and verify a token produced by encrypt_secret."""
    if not token:
        return ""
    enc_key, mac_key = _derive_keys(app_secret, b"secret-box")
    blob = base64.urlsafe_b64decode(token.encode("ascii"))
    if len(blob) < 48:
        raise ValueError("Invalid encrypted token")
    nonce = blob[:16]
    tag = blob[16:48]
    ciphertext = blob[48:]
    aad_bytes = aad.encode("utf-8")
    expected = hmac.new(
        mac_key, nonce + b"|" + aad_bytes + b"|" + ciphertext, hashlib.sha256
    ).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Encrypted token verification failed")
    stream = _keystream(enc_key, nonce, len(ciphertext))
    raw = bytes(a ^ b for a, b in zip(ciphertext, stream, strict=True))
    return raw.decode("utf-8")


def hash_phone(phone: str, app_secret: str) -> str:
    """One-way keyed hash of a phone number for opt-out suppression."""
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if len(digits) > 10:
        digits = digits[-10:]
    return hmac.new(
        app_secret.encode("utf-8"),
        f"phone:{digits}".encode(),
        hashlib.sha256,
    ).hexdigest()


def sign_value(value: str, app_secret: str, purpose: str = "chat") -> str:
    """Create a URL-safe HMAC signature for tokens and CSRF protection."""
    sig = hmac.new(
        app_secret.encode("utf-8"),
        f"{purpose}:{value}".encode(),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(sig[:18]).decode("ascii").rstrip("=")


def verify_signature(value: str, signature: str, app_secret: str, purpose: str = "chat") -> bool:
    expected = sign_value(value, app_secret, purpose)
    return hmac.compare_digest(expected, signature or "")


def make_chat_token(conversation_id: str, app_secret: str) -> str:
    sig = sign_value(conversation_id, app_secret, "chat")
    return f"{conversation_id}.{sig}"


def verify_chat_token(token: str, app_secret: str) -> str | None:
    if "." not in token:
        return None
    conversation_id, sig = token.rsplit(".", 1)
    if not conversation_id or not verify_signature(conversation_id, sig, app_secret, "chat"):
        return None
    return conversation_id


def make_session_token(subject: str, app_secret: str) -> str:
    sig = sign_value(subject, app_secret, "console-session")
    return f"{subject}.{sig}"


def verify_session_token(token: str | None, app_secret: str) -> str | None:
    if not token or "." not in token:
        return None
    subject, sig = token.rsplit(".", 1)
    if not subject or not verify_signature(subject, sig, app_secret, "console-session"):
        return None
    return subject


def make_csrf_token(session_token: str, app_secret: str) -> str:
    return sign_value(session_token, app_secret, "csrf")


def verify_csrf_token(token: str | None, session_token: str | None, app_secret: str) -> bool:
    if not token or not session_token:
        return False
    return verify_signature(session_token, token, app_secret, "csrf")
