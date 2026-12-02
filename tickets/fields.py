from django.db import models

from .crypto import decrypt_bytes, encrypt_bytes


class EncryptedTextField(models.TextField):
    """Text stored as a Fernet token. Transparent to the rest of the code, but it can't be
    filtered or ordered on, since the database only ever sees the ciphertext."""

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if value is None:
            return None
        return encrypt_bytes(value.encode()).decode()

    def from_db_value(self, value, expression, connection):
        if value is None:
            return None
        return decrypt_bytes(value.encode()).decode()
