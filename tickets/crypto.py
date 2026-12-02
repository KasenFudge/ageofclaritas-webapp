from functools import lru_cache

from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings


@lru_cache
def _build(keys: str) -> MultiFernet:
    return MultiFernet([Fernet(key.strip()) for key in keys.split(",") if key.strip()])


def _fernet() -> MultiFernet:
    # TICKET_ENCRYPTION_KEY may hold several comma-separated keys: the first encrypts, and all of
    # them decrypt, so a key can be rotated without losing anything already stored.
    return _build(settings.TICKET_ENCRYPTION_KEY)


def encrypt_bytes(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def decrypt_bytes(token: bytes) -> bytes:
    return _fernet().decrypt(token)
