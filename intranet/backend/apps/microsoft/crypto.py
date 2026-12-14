"""Chiffrement des jetons Microsoft au repos (Fernet, clé dérivée de SECRET_KEY).

Les jetons d'accès/rafraîchissement donnent accès à la boîte mail d'une personne :
ils ne sont jamais stockés en clair. Changer ``DJANGO_SECRET_KEY`` les rend
illisibles — chaque utilisateur devra simplement reconnecter son compte Microsoft.
"""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet() -> Fernet:
    digest = hashlib.sha256(f"microsoft-tokens:{settings.SECRET_KEY}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str | None:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except (InvalidToken, ValueError):
        return None
