
from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


def get_fernet() -> Fernet:
    key = settings.encryption_key

    if not key:
        raise RuntimeError(
            "ENCRYPTION_KEY is missing from environment settings."
        )

    try:
        return Fernet(key.encode("utf-8"))
    except Exception as exc:
        raise RuntimeError(
            "ENCRYPTION_KEY is invalid. Generate a valid Fernet key."
        ) from exc


def encrypt_config(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("VPN config cannot be empty.")

    encrypted = get_fernet().encrypt(value.encode("utf-8"))
    return encrypted.decode("utf-8")


def decrypt_config(value: str) -> str:
    if not value:
        raise ValueError("Encrypted VPN config is empty.")

    try:
        decrypted = get_fernet().decrypt(value.encode("utf-8"))
        return decrypted.decode("utf-8")
    except InvalidToken as exc:
        raise ValueError(
            "Could not decrypt VPN config. Check the encryption key."
        ) from exc
