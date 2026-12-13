"""Envelope encryption for OAuth access and refresh tokens.

Each record gets a fresh random 256-bit data encryption key (DEK) used with AES-256-GCM
to encrypt the token bytes. The DEK itself is wrapped with a key encryption key (KEK)
identified by `key_id`, so rotating the KEK only needs re-wrapping the DEKs (`rotate_keys`)
without re-connecting any account.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from backend.app.core.settings import get_settings

NONCE_BYTES = 12
DEK_BYTES = 32


class CryptoError(Exception):
    """Raised when ciphertext cannot be decrypted or key_id is unknown."""


@dataclass(frozen=True)
class EncryptedToken:
    key_id: str
    wrapped_dek: bytes
    access_ciphertext: bytes
    refresh_ciphertext: bytes | None = None


def _derive_kek(secret: str, key_id: str) -> bytes:
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=DEK_BYTES,
        salt=b"smms-token-kek-v1",
        info=key_id.encode("utf-8"),
    )
    return hkdf.derive(secret.encode("utf-8"))


def _gcm_seal(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def _gcm_open(key: bytes, blob: bytes, aad: bytes) -> bytes:
    if len(blob) <= NONCE_BYTES:
        raise CryptoError("Corrupt ciphertext.")
    nonce, ct = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
    try:
        return AESGCM(key).decrypt(nonce, ct, aad)
    except Exception as e:
        raise CryptoError("Could not decrypt ciphertext.") from e


class EnvelopeCipher:
    def __init__(self, active_key_id: str, keks: dict[str, bytes]) -> None:
        if active_key_id not in keks:
            raise CryptoError(f"Active key_id {active_key_id!r} missing from keyring.")
        self.active_key_id = active_key_id
        self._keks = keks

    @classmethod
    def from_settings(cls) -> EnvelopeCipher:
        settings = get_settings()
        active_secret = (
            settings.token_encryption_key.get_secret_value()
            if settings.token_encryption_key is not None
            else settings.secret_key.get_secret_value()
        )
        keks = {settings.token_key_id: _derive_kek(active_secret, settings.token_key_id)}
        for kid, old_secret in settings.token_previous_keys.items():
            if kid not in keks and old_secret:
                keks[kid] = _derive_kek(old_secret, kid)
        return cls(settings.token_key_id, keks)

    def _kek(self, key_id: str) -> bytes:
        kek = self._keks.get(key_id)
        if kek is None:
            raise CryptoError(f"Unknown key_id {key_id!r}.")
        return kek

    def encrypt_pair(
        self, access_token: str, refresh_token: str | None, *, context: str
    ) -> EncryptedToken:
        dek = os.urandom(DEK_BYTES)
        aad = context.encode("utf-8")
        wrapped_dek = _gcm_seal(self._kek(self.active_key_id), dek, aad)
        access_ct = _gcm_seal(dek, access_token.encode("utf-8"), aad)
        refresh_ct = (
            _gcm_seal(dek, refresh_token.encode("utf-8"), aad)
            if refresh_token is not None
            else None
        )
        return EncryptedToken(
            key_id=self.active_key_id,
            wrapped_dek=wrapped_dek,
            access_ciphertext=access_ct,
            refresh_ciphertext=refresh_ct,
        )

    def decrypt_pair(self, token: EncryptedToken, *, context: str) -> tuple[str, str | None]:
        aad = context.encode("utf-8")
        dek = _gcm_open(self._kek(token.key_id), token.wrapped_dek, aad)
        access = _gcm_open(dek, token.access_ciphertext, aad).decode("utf-8")
        refresh = (
            _gcm_open(dek, token.refresh_ciphertext, aad).decode("utf-8")
            if token.refresh_ciphertext is not None
            else None
        )
        return access, refresh

    def rewrap(self, token: EncryptedToken, *, context: str) -> EncryptedToken:
        """Rotate key_id by unwrapping the DEK with the old KEK and wrapping with active KEK."""
        if token.key_id == self.active_key_id:
            return token
        aad = context.encode("utf-8")
        dek = _gcm_open(self._kek(token.key_id), token.wrapped_dek, aad)
        new_wrapped = _gcm_seal(self._kek(self.active_key_id), dek, aad)
        return EncryptedToken(
            key_id=self.active_key_id,
            wrapped_dek=new_wrapped,
            access_ciphertext=token.access_ciphertext,
            refresh_ciphertext=token.refresh_ciphertext,
        )
