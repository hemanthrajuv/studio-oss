# SPDX-License-Identifier: AGPL-3.0-or-later
"""Provider credentials: encrypted at rest, decrypted only where a provider is called, never logged.

Secrets are sealed with AES-256-GCM under a key derived by HKDF-SHA256 from STUDIO_SECRET_KEY
(info `provider-secrets`). The associated data binds each ciphertext to its company and provider, so a
row copied to another company does not decrypt. API responses carry only the last four characters.
Every secret this process has seen is redacted from log messages (a log record factory), so a provider
that echoes its key in an error cannot leak it through logging.

Lose STUDIO_SECRET_KEY and stored keys cannot be read: owners re-enter them. To change the key, run
`python -m studio.generation.providers rotate-key` with the old key in STUDIO_OLD_SECRET_KEY.
"""
from __future__ import annotations

import logging
import os
import threading
import uuid
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.config import get_settings

INFO = b"provider-secrets"
REDACTED = "[redacted]"


class CannotDecrypt(Exception):
    """The stored secret does not open with the current STUDIO_SECRET_KEY."""

    def __init__(self, provider_id: str):
        super().__init__(f"The saved key for {provider_id} cannot be decrypted (was STUDIO_SECRET_KEY "
                         "changed?). Enter the key again.")


def derive_key(secret_key: str | None = None) -> bytes:
    material = (secret_key if secret_key is not None else get_settings().secret_key).encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=INFO).derive(material)


def _aad(company_id: Any, provider_id: str) -> bytes:
    return f"{company_id}:{provider_id}".encode()


def seal(secret: str, company_id: Any, provider_id: str, key: bytes | None = None) -> tuple[bytes, bytes]:
    """(ciphertext, nonce) for a secret."""
    nonce = os.urandom(12)
    ct = AESGCM(key or derive_key()).encrypt(nonce, secret.encode(), _aad(company_id, provider_id))
    remember(secret)
    return ct, nonce


def open_sealed(ct: bytes, nonce: bytes, company_id: Any, provider_id: str, key: bytes | None = None) -> str:
    try:
        value = AESGCM(key or derive_key()).decrypt(bytes(nonce), bytes(ct), _aad(company_id, provider_id)).decode()
    except InvalidTag:
        raise CannotDecrypt(provider_id) from None
    remember(value)
    return value


def last4(secret: str) -> str:
    return secret[-4:] if len(secret) >= 8 else ""  # a short secret shows nothing rather than half of it


# --- log redaction ----------------------------------------------------------------------------------
_known: set[str] = set()
_known_lock = threading.Lock()
_installed = False


def remember(secret: str | None) -> None:
    """Redact this value from every log message from now on."""
    if secret and len(secret) >= 4:
        with _known_lock:
            _known.add(secret)
        install_log_redaction()


def redact(text: str) -> str:
    with _known_lock:
        known = sorted(_known, key=len, reverse=True)
    for s in known:
        if s in text:
            text = text.replace(s, REDACTED)
    return text


def install_log_redaction() -> None:
    """Wrap the log record factory so every record's message is redacted when it is created."""
    global _installed
    if _installed:
        return
    _installed = True
    base = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = base(*args, **kwargs)
        if _known:
            try:
                msg = record.getMessage()
            except Exception:  # noqa: BLE001 - a malformed record is logged as it is
                return record
            clean = redact(msg)
            if clean != msg:
                record.msg, record.args = clean, None
            if record.exc_info and record.exc_info[1] is not None:
                record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
                record.exc_info = None
        return record

    logging.setLogRecordFactory(factory)


# --- stored accounts ----------------------------------------------------------------------------------

def _model():
    from studio.generation.models import ProviderAccount
    return ProviderAccount


def get_row(db: DB, company_id: uuid.UUID, provider_id: str):
    PA = _model()
    return db.scalar(select(PA).where(PA.company_id == company_id, PA.provider_id == provider_id))


def save(db: DB, company_id: uuid.UUID, provider_id: str, *, config: dict | None, secret: str | None,
         user_id: uuid.UUID | None, keep_secret: bool = True):
    """Create or update the company's account. `secret=None` with keep_secret keeps the stored one."""
    import datetime as dt
    PA = _model()
    row = get_row(db, company_id, provider_id)
    if row is None:
        row = PA(company_id=company_id, provider_id=provider_id, config={})
        db.add(row)
    if config is not None:
        row.config = config
    if secret is not None and secret != "":
        row.secret_ct, row.secret_nonce = seal(secret, company_id, provider_id)
        row.secret_last4 = last4(secret)
    elif not keep_secret:
        row.secret_ct = row.secret_nonce = row.secret_last4 = None
    row.updated_by = user_id
    row.updated_at = dt.datetime.now(dt.UTC)
    db.flush()
    return row


def delete(db: DB, company_id: uuid.UUID, provider_id: str) -> bool:
    row = get_row(db, company_id, provider_id)
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


def account(db: DB, company_id: uuid.UUID, provider_id: str):
    """The decrypted Account for a provider, or None when the company has none saved.
    Raises CannotDecrypt when the key changed."""
    from studio.generation.providers.contract import Account
    row = get_row(db, company_id, provider_id)
    if row is None:
        return None
    secret = None
    if row.secret_ct is not None:
        secret = open_sealed(row.secret_ct, row.secret_nonce, company_id, provider_id)
    return Account(provider_id=provider_id, company_id=str(company_id), config=dict(row.config or {}),
                   secret=secret)


def rotate(db: DB, old_secret_key: str, new_secret_key: str) -> int:
    """Re-encrypt every stored secret from the old key to the new one (owner role: all companies).
    Returns how many rows changed. Rows that open with neither key are left alone and reported."""
    PA = _model()
    if old_secret_key == new_secret_key:
        return 0
    old, new = derive_key(old_secret_key), derive_key(new_secret_key)
    changed = 0
    for row in db.scalars(select(PA).where(PA.secret_ct.is_not(None)).with_for_update()):
        try:
            value = open_sealed(row.secret_ct, row.secret_nonce, row.company_id, row.provider_id, key=old)
        except CannotDecrypt:
            try:
                open_sealed(row.secret_ct, row.secret_nonce, row.company_id, row.provider_id, key=new)
                continue  # already under the new key
            except CannotDecrypt:
                logging.getLogger("studio.providers").warning(
                    "rotate-key: %s for company %s opens with neither key; left as it is",
                    row.provider_id, row.company_id)
                continue
        row.secret_ct, row.secret_nonce = seal(value, row.company_id, row.provider_id, key=new)
        changed += 1
    db.flush()
    return changed
