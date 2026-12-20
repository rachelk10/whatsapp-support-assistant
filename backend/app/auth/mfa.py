"""TOTP secrets and code checks."""

import time

import pyotp
from cryptography.fernet import Fernet
from pyotp.utils import strings_equal

from app.config import get_settings
from app.models import User

STEP_SECONDS = 30


def _fernet() -> Fernet:
    return Fernet(get_settings().encryption_key.get_secret_value())


def new_secret(user: User) -> tuple[str, str]:
    """Store a new encrypted secret on the user. Returns the secret and its otpauth URI."""
    secret = pyotp.random_base32()
    user.totp_secret_enc = _fernet().encrypt(secret.encode()).decode()
    user.totp_last_step = None
    uri = pyotp.TOTP(secret).provisioning_uri(
        name=user.email, issuer_name=get_settings().business_name
    )
    return secret, uri


def accept_code(user: User, code: str, now: float | None = None) -> bool:
    """Check a code, allowing one step of clock drift. Each code is accepted only once."""
    if user.totp_secret_enc is None:
        return False
    totp = pyotp.TOTP(_fernet().decrypt(user.totp_secret_enc.encode()).decode())
    current = int((time.time() if now is None else now) // STEP_SECONDS)
    for step in (current - 1, current, current + 1):
        if user.totp_last_step is not None and step <= user.totp_last_step:
            continue
        if strings_equal(totp.generate_otp(step), code):
            user.totp_last_step = step
            return True
    return False
