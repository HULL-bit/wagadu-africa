"""OAuth2 (code d'autorisation, permissions déléguées) + client Microsoft Graph.

Configuré via ``settings.WAGADU["MICROSOFT"]`` :
``{"CLIENT_ID", "CLIENT_SECRET", "TENANT_ID", "REDIRECT_URI"}``.
Sans configuration, :func:`is_configured` renvoie ``False`` et les endpoints
répondent 503 (même principe que Rocket.Chat / Jitsi).

Aucun jeton n'est journalisé ni renvoyé au navigateur.
"""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlencode, urlsplit

import requests
from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import APIException

from .crypto import decrypt, encrypt

TIMEOUT = 20
UPLOAD_TIMEOUT = 90
GRAPH_URL = "https://graph.microsoft.com/v1.0"
LOGIN_URL = "https://login.microsoftonline.com"

# Permissions déléguées demandées (consentement utilisateur, pas d'accès à d'autres boîtes).
SCOPES = [
    "offline_access", "openid", "profile",
    "User.Read",
    "Mail.ReadWrite", "Mail.Send",
    "Calendars.ReadWrite",
]


class MicrosoftError(APIException):
    """Erreur renvoyée telle quelle à l'API (JSON ``{"detail", "code"}``)."""

    status_code = 502
    default_detail = "Service Microsoft indisponible."
    default_code = "microsoft_error"

    def __init__(self, detail: str | None = None, *, status: int | None = None,
                 code: str | None = None):
        message = str(detail or self.default_detail)
        self.code = code or self.default_code
        # dict → renvoyé tel quel par DRF : le front lit `code` pour réagir (reconnexion…).
        super().__init__({"detail": message, "code": self.code})
        self.message = message
        if status:
            self.status_code = status

    def __str__(self) -> str:
        return self.message


class NotConfigured(MicrosoftError):
    status_code = 503
    default_detail = "Intégration Microsoft 365 non configurée."
    default_code = "not_configured"


class NotConnected(MicrosoftError):
    status_code = 409
    default_detail = "Compte Microsoft non connecté."
    default_code = "not_connected"


# --- Configuration --------------------------------------------------------
def _conf() -> dict:
    return settings.WAGADU.get("MICROSOFT", {})


def is_configured() -> bool:
    c = _conf()
    return bool(c.get("CLIENT_ID") and c.get("CLIENT_SECRET") and c.get("REDIRECT_URI"))


def _require_configured() -> dict:
    if not is_configured():
        raise NotConfigured()
    return _conf()


def _authority() -> str:
    return f"{LOGIN_URL}/{_conf().get('TENANT_ID') or 'organizations'}/oauth2/v2.0"


def frontend_base() -> str:
    """Origine du Hub (déduite de l'URI de redirection) pour revenir à l'interface."""
    from urllib.parse import urlsplit

    parts = urlsplit(_conf().get("REDIRECT_URI", ""))
    return f"{parts.scheme}://{parts.netloc}"


# --- OAuth2 ---------------------------------------------------------------
def build_authorize_url(*, state: str, login_hint: str = "") -> str:
    c = _require_configured()
    params = {
        "client_id": c["CLIENT_ID"],
        "response_type": "code",
        "redirect_uri": c["REDIRECT_URI"],
        "response_mode": "query",
        "scope": " ".join(SCOPES),
        "state": state,
        "prompt": "select_account",
    }
    if login_hint:
        params["login_hint"] = login_hint
    return f"{_authority()}/authorize?{urlencode(params)}"


def _token_request(data: dict) -> dict:
    c = _require_configured()
    payload = {
        "client_id": c["CLIENT_ID"],
        "client_secret": c["CLIENT_SECRET"],
        "scope": " ".join(SCOPES),
        **data,
    }
    try:
        resp = requests.post(f"{_authority()}/token", data=payload, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise MicrosoftError("Microsoft injoignable. Réessayez dans un instant.") from exc
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code != 200:
        err = body.get("error", "")
        if err in ("invalid_grant", "interaction_required", "consent_required"):
            raise NotConnected(
                "La session Microsoft a expiré ou a été révoquée : reconnectez votre compte.",
                code="reconnect",
            )
        raise MicrosoftError("Échec d'authentification auprès de Microsoft.", code="token_error")
    return body


def exchange_code(code: str) -> dict:
    return _token_request({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": _require_configured()["REDIRECT_URI"],
    })


def token_fields(data: dict, *, previous_refresh: str = "") -> dict:
    """Champs ``MicrosoftAccount`` (chiffrés) à partir d'une réponse du endpoint /token."""
    refresh = data.get("refresh_token") or previous_refresh
    return {
        "access_token": encrypt(data["access_token"]),
        "refresh_token": encrypt(refresh),
        "expires_at": timezone.now() + timedelta(seconds=int(data.get("expires_in", 3600))),
        "scopes": data.get("scope", ""),
    }


def fetch_profile(access_token: str) -> dict:
    try:
        resp = requests.get(
            f"{GRAPH_URL}/me",
            params={"$select": "id,displayName,mail,userPrincipalName"},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise MicrosoftError("Microsoft injoignable. Réessayez dans un instant.") from exc
    if resp.status_code != 200:
        raise MicrosoftError("Impossible de lire le profil Microsoft.", code="profile_error")
    return resp.json()


# --- Client Graph ---------------------------------------------------------
_STATUS_MESSAGES = {
    400: "Requête refusée par Microsoft",
    403: "Accès refusé par Microsoft (autorisation manquante — reconnectez le compte "
         "ou demandez à l'administrateur Microsoft 365 d'accorder le consentement)",
    404: "Élément introuvable dans Microsoft 365",
    429: "Microsoft limite temporairement les requêtes — réessayez dans un instant",
}


def _graph_error(resp) -> MicrosoftError:
    try:
        err = resp.json().get("error", {})
    except (ValueError, AttributeError):
        err = {}
    code = str(err.get("code", "")) or "graph_error"
    status = resp.status_code if resp.status_code in _STATUS_MESSAGES else 502
    detail = _STATUS_MESSAGES.get(resp.status_code, "Erreur Microsoft Graph")
    message = str(err.get("message", ""))[:200]
    if message and resp.status_code in (400, 502, 503, 504):
        detail = f"{detail} : {message}"
    return MicrosoftError(detail, status=status, code=code)


# L'URL de session d'envoi est fournie par Microsoft (pré-authentifiée) : on refuse
# toute autre destination avant d'y envoyer des données.
_UPLOAD_HOSTS = ("office.com", "office365.com", "microsoft.com", "office.net", "outlook.com")


def upload_chunk(url: str, data: bytes, *, start: int, total: int) -> None:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not any(host == h or host.endswith("." + h) for h in _UPLOAD_HOSTS):
        raise MicrosoftError("Adresse d'envoi de pièce jointe inattendue.", status=502,
                             code="bad_upload_url")
    try:
        resp = requests.put(
            url, data=data, timeout=UPLOAD_TIMEOUT,
            headers={"Content-Type": "application/octet-stream",
                     "Content-Length": str(len(data)),
                     "Content-Range": f"bytes {start}-{start + len(data) - 1}/{total}"},
        )
    except requests.RequestException as exc:
        raise MicrosoftError("Microsoft injoignable. Réessayez dans un instant.") from exc
    if resp.status_code not in (200, 201, 202):
        raise _graph_error(resp)


class GraphClient:
    """Appels Graph au nom d'un ``MicrosoftAccount`` (rafraîchit le jeton au besoin)."""

    def __init__(self, account):
        _require_configured()
        self.account = account

    def _access_token(self, *, force_refresh: bool = False) -> str:
        acct = self.account
        if not force_refresh and acct.expires_at - timezone.now() > timedelta(seconds=90):
            token = decrypt(acct.access_token)
            if token:
                return token
        return self._refresh()

    def _refresh(self) -> str:
        acct = self.account
        refresh = decrypt(acct.refresh_token)
        if not refresh:
            acct.delete()
            raise NotConnected("Session Microsoft invalide : reconnectez votre compte.",
                               code="reconnect")
        try:
            data = _token_request({"grant_type": "refresh_token", "refresh_token": refresh})
        except NotConnected:
            acct.delete()  # consentement révoqué / mot de passe changé : reconnexion requise
            raise
        for field, value in token_fields(data, previous_refresh=refresh).items():
            setattr(acct, field, value)
        acct.save(update_fields=["access_token", "refresh_token", "expires_at", "scopes",
                                 "updated_at"])
        return data["access_token"]

    def request(self, method: str, path: str, *, params: dict | None = None,
                json: dict | None = None, headers: dict | None = None, raw: bool = False):
        """Appelle Graph. ``path`` commence par « / » (ex. ``/me/messages``)."""
        for attempt in (1, 2):
            token = self._access_token(force_refresh=attempt == 2)
            try:
                resp = requests.request(
                    method, f"{GRAPH_URL}{path}", params=params, json=json,
                    headers={"Authorization": f"Bearer {token}", **(headers or {})},
                    timeout=TIMEOUT,
                )
            except requests.RequestException as exc:
                raise MicrosoftError("Microsoft injoignable. Réessayez dans un instant.") from exc
            if resp.status_code == 401 and attempt == 1:
                continue  # jeton refusé : un seul nouvel essai après rafraîchissement
            break
        if resp.status_code == 401:
            self.account.delete()
            raise NotConnected("Session Microsoft refusée : reconnectez votre compte.",
                               code="reconnect")
        if resp.status_code >= 400:
            raise _graph_error(resp)
        if raw:
            return resp
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()
