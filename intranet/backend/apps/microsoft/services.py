"""Logique métier Outlook / Teams : connexion, courrier, agenda, réunions Teams.

Chaque fonction agit sur la boîte/l'agenda de l'utilisateur passé en paramètre
(jamais sur celle d'un autre). Les sorties sont normalisées pour le front.
"""
from __future__ import annotations

import base64
import mimetypes
import os
import re
import secrets
from datetime import UTC, datetime
from urllib.parse import quote

from django.core import signing

from apps.audit.models import AuditAction
from apps.audit.services import record

from . import graph
from .graph import GraphClient, MicrosoftError, NotConnected
from .models import MicrosoftAccount

STATE_SALT = "microsoft-oauth"
STATE_MAX_AGE = 600  # 10 min pour finir le parcours de connexion
NEXT_PAGES = {"outlook", "teams"}

FOLDER_ALIASES = ["inbox", "drafts", "sentitems", "archive", "junkemail", "deleteditems"]
PAGE_SIZE = 25
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024

_ID_RE = re.compile(r"^[A-Za-z0-9_\-=+]{1,512}$")
_MIME_RE = re.compile(r"^[\w.+-]+/[\w.+-]+$")

# Pièces jointes à l'envoi
MAX_FILES = 10
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 25 * 1024 * 1024
INLINE_LIMIT = 3_000_000  # en dessous : envoi direct ; au-dessus : session d'envoi par morceaux
CHUNK_BYTES = 320 * 1024 * 8  # Graph exige des multiples de 320 Kio

MESSAGE_LIST_FIELDS = "id,subject,from,receivedDateTime,isRead,hasAttachments,bodyPreview"
EVENT_FIELDS = ("id,subject,start,end,isAllDay,location,isOnlineMeeting,onlineMeeting,"
                "organizer,attendees,webLink,isCancelled,isOrganizer")


# --- Utilitaires ----------------------------------------------------------
def _safe_id(value: str) -> str:
    """Valide un identifiant Graph avant de l'insérer dans un chemin d'URL."""
    if not _ID_RE.match(value or ""):
        raise MicrosoftError("Identifiant invalide.", status=400, code="invalid_id")
    return quote(value, safe="")


def _addr(entry: dict | None) -> dict:
    ea = (entry or {}).get("emailAddress") or {}
    email = ea.get("address") or ""
    return {"name": ea.get("name") or email, "email": email}


def _iso_utc(graph_dt: dict | None) -> str | None:
    """``{"dateTime": "2026-12-14T09:00:00.0000000", "timeZone": "UTC"}`` → ISO 8601 UTC."""
    if not graph_dt or not graph_dt.get("dateTime"):
        return None
    return graph_dt["dateTime"][:19] + "Z"


def _graph_utc(value: datetime) -> dict:
    return {"dateTime": value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": "UTC"}


# --- Compte & connexion ---------------------------------------------------
def get_account(user) -> MicrosoftAccount:
    if not graph.is_configured():
        raise graph.NotConfigured()
    try:
        return user.microsoft_account
    except MicrosoftAccount.DoesNotExist:
        raise NotConnected(
            "Connectez d'abord votre compte Microsoft 365.", code="not_connected"
        ) from None


def client_for(user) -> GraphClient:
    return GraphClient(get_account(user))


def build_state(user, next_page: str) -> tuple[str, str]:
    """Renvoie ``(state, nonce)``. Le nonce est aussi posé en cookie (anti-CSRF)."""
    nonce = secrets.token_urlsafe(24)
    page = next_page if next_page in NEXT_PAGES else "outlook"
    state = signing.dumps({"u": str(user.pk), "n": nonce, "next": page}, salt=STATE_SALT)
    return state, nonce


def read_state(state: str) -> dict:
    try:
        return signing.loads(state, salt=STATE_SALT, max_age=STATE_MAX_AGE)
    except signing.BadSignature as exc:
        raise MicrosoftError("Lien de connexion expiré ou invalide.", status=400,
                             code="bad_state") from exc


def connect_account(user, code: str) -> MicrosoftAccount:
    tokens = graph.exchange_code(code)
    profile = graph.fetch_profile(tokens["access_token"])
    email = profile.get("mail") or profile.get("userPrincipalName") or ""
    account, _ = MicrosoftAccount.objects.update_or_create(
        user=user,
        defaults={
            "ms_user_id": profile.get("id", ""),
            "email": email,
            "display_name": profile.get("displayName") or "",
            **graph.token_fields(tokens),
        },
    )
    record(action=AuditAction.LOGIN, module="microsoft", actor=user,
           message="Connexion du compte Microsoft 365 (Outlook / Teams)")
    return account


def disconnect_account(user) -> None:
    deleted, _ = MicrosoftAccount.objects.filter(user=user).delete()
    if deleted:
        record(action=AuditAction.LOGOUT, module="microsoft", actor=user,
               message="Déconnexion du compte Microsoft 365")


# --- Courrier (Outlook) ---------------------------------------------------
def list_folders(user) -> list[dict]:
    client = client_for(user)
    select = "id,displayName,unreadItemCount,totalItemCount"
    data = client.request("POST", "/$batch", json={"requests": [
        {"id": alias, "method": "GET", "url": f"/me/mailFolders/{alias}?$select={select}"}
        for alias in FOLDER_ALIASES
    ]})
    by_alias = {r["id"]: r for r in (data or {}).get("responses", []) if r.get("status") == 200}
    return [
        {
            "key": alias,
            "name": by_alias[alias]["body"].get("displayName", alias),
            "unread": by_alias[alias]["body"].get("unreadItemCount", 0),
            "total": by_alias[alias]["body"].get("totalItemCount", 0),
        }
        for alias in FOLDER_ALIASES if alias in by_alias
    ]


def _message_summary(m: dict) -> dict:
    sender = _addr(m.get("from"))
    return {
        "id": m["id"],
        "subject": m.get("subject") or "(sans objet)",
        "from_name": sender["name"],
        "from_email": sender["email"],
        "received": m.get("receivedDateTime"),
        "is_read": bool(m.get("isRead")),
        "has_attachments": bool(m.get("hasAttachments")),
        "preview": m.get("bodyPreview") or "",
    }


def list_messages(user, *, folder: str = "inbox", skip: int = 0, query: str = "") -> dict:
    client = client_for(user)
    params: dict = {"$top": PAGE_SIZE, "$select": MESSAGE_LIST_FIELDS}
    query = query.replace('"', " ").strip()
    if query:
        # $search est incompatible avec $orderby / $skip côté Graph.
        params["$search"] = f'"{query[:100]}"'
    else:
        params["$orderby"] = "receivedDateTime desc"
        params["$skip"] = max(0, skip)
    data = client.request("GET", f"/me/mailFolders/{_safe_id(folder)}/messages", params=params)
    return {
        "results": [_message_summary(m) for m in data.get("value", [])],
        "has_more": "@odata.nextLink" in data and not query,
    }


def get_message(user, message_id: str) -> dict:
    client = client_for(user)
    m = client.request(
        "GET", f"/me/messages/{_safe_id(message_id)}",
        params={"$expand": "attachments($select=id,name,size,contentType,isInline)"},
        headers={"Prefer": 'outlook.body-content-type="html"'},
    )
    body = m.get("body") or {}
    return {
        **_message_summary(m),
        "to": [_addr(r) for r in m.get("toRecipients", [])],
        "cc": [_addr(r) for r in m.get("ccRecipients", [])],
        "body": body.get("content", ""),
        "body_type": "html" if body.get("contentType", "").lower() == "html" else "text",
        "web_link": m.get("webLink", ""),
        "attachments": [
            {"id": a["id"], "name": a.get("name", "pièce jointe"), "size": a.get("size", 0),
             "content_type": a.get("contentType", ""), "is_inline": bool(a.get("isInline"))}
            for a in m.get("attachments", [])
        ],
    }


def set_read(user, message_id: str, is_read: bool) -> None:
    client_for(user).request("PATCH", f"/me/messages/{_safe_id(message_id)}",
                             json={"isRead": is_read})


def trash_message(user, message_id: str) -> None:
    # « move » vers Éléments supprimés (récupérable), jamais de suppression définitive.
    client_for(user).request("POST", f"/me/messages/{_safe_id(message_id)}/move",
                             json={"destinationId": "deleteditems"})


def _recipients(addresses: list[str]) -> list[dict]:
    return [{"emailAddress": {"address": a}} for a in addresses]


def prepare_attachments(files) -> list[dict]:
    """Valide et lit les fichiers téléversés (nombre, taille, nom, type MIME)."""
    files = list(files or [])
    if len(files) > MAX_FILES:
        raise MicrosoftError(f"{MAX_FILES} pièces jointes maximum.", status=400,
                             code="too_many_files")
    prepared, total = [], 0
    for f in files:
        name = os.path.basename((f.name or "").replace("\\", "/"))[:255] or "piece-jointe"
        if not f.size:
            raise MicrosoftError(f"La pièce jointe « {name} » est vide.", status=400,
                                 code="empty_file")
        if f.size > MAX_FILE_BYTES:
            raise MicrosoftError(f"« {name} » dépasse {MAX_FILE_BYTES // 1024 // 1024} Mo.",
                                 status=413, code="file_too_large")
        total += f.size
        if total > MAX_TOTAL_BYTES:
            raise MicrosoftError(
                f"Pièces jointes trop volumineuses (total {MAX_TOTAL_BYTES // 1024 // 1024} Mo "
                "maximum).", status=413, code="total_too_large")
        ctype = getattr(f, "content_type", "") or mimetypes.guess_type(name)[0] or ""
        prepared.append({
            "name": name,
            "content_type": ctype if _MIME_RE.match(ctype) else "application/octet-stream",
            "data": f.read(),
        })
    return prepared


def _attach_all(client: GraphClient, draft_id: str, attachments: list[dict]) -> None:
    mid = _safe_id(draft_id)
    for a in attachments:
        size = len(a["data"])
        if size < INLINE_LIMIT:
            client.request("POST", f"/me/messages/{mid}/attachments", json={
                "@odata.type": "#microsoft.graph.fileAttachment",
                "name": a["name"], "contentType": a["content_type"],
                "contentBytes": base64.b64encode(a["data"]).decode(),
            })
            continue
        session = client.request(
            "POST", f"/me/messages/{mid}/attachments/createUploadSession",
            json={"AttachmentItem": {"attachmentType": "file", "name": a["name"],
                                     "size": size, "contentType": a["content_type"]}})
        for start in range(0, size, CHUNK_BYTES):
            graph.upload_chunk(session["uploadUrl"], a["data"][start:start + CHUNK_BYTES],
                               start=start, total=size)


def _send_draft(client: GraphClient, draft: dict, attachments: list[dict]) -> None:
    """Ajoute les pièces jointes au brouillon puis l'envoie ; supprime le brouillon en cas d'échec."""
    mid = _safe_id(draft["id"])
    try:
        _attach_all(client, draft["id"], attachments)
        client.request("POST", f"/me/messages/{mid}/send")
    except Exception:
        try:
            client.request("DELETE", f"/me/messages/{mid}")  # ne pas laisser de brouillon orphelin
        except MicrosoftError:
            pass
        raise


def send_mail(user, *, to: list[str], cc: list[str], subject: str, body: str,
              attachments: list[dict] | None = None) -> None:
    client = client_for(user)
    message = {
        "subject": subject,
        "body": {"contentType": "Text", "content": body},
        "toRecipients": _recipients(to),
        "ccRecipients": _recipients(cc),
    }
    if attachments:
        _send_draft(client, client.request("POST", "/me/messages", json=message), attachments)
    else:
        client.request("POST", "/me/sendMail", json={"message": message, "saveToSentItems": True})
    extra = f", {len(attachments)} pièce(s) jointe(s)" if attachments else ""
    record(action=AuditAction.SEND, module="microsoft", actor=user,
           message=f"E-mail envoyé via Outlook ({len(to) + len(cc)} destinataire(s){extra})")


def reply_mail(user, message_id: str, *, body: str, reply_all: bool,
               attachments: list[dict] | None = None) -> None:
    client = client_for(user)
    mid = _safe_id(message_id)
    if attachments:
        # createReply fabrique un brouillon (avec la citation Outlook) auquel on joint les fichiers.
        draft = client.request("POST", f"/me/messages/{mid}/{'createReplyAll' if reply_all else 'createReply'}",
                               json={"comment": body})
        _send_draft(client, draft, attachments)
    else:
        client.request("POST", f"/me/messages/{mid}/{'replyAll' if reply_all else 'reply'}",
                       json={"comment": body})
    extra = f" avec {len(attachments)} pièce(s) jointe(s)" if attachments else ""
    record(action=AuditAction.SEND, module="microsoft", actor=user,
           message=f"Réponse envoyée via Outlook{extra}")


def get_attachment(user, message_id: str, attachment_id: str) -> tuple[str, str, bytes]:
    """Renvoie ``(nom, type MIME, contenu)`` d'une pièce jointe fichier (≤ 25 Mo)."""
    client = client_for(user)
    base = f"/me/messages/{_safe_id(message_id)}/attachments/{_safe_id(attachment_id)}"
    meta = client.request("GET", base, params={"$select": "name,contentType,size"})
    if meta.get("@odata.type") != "#microsoft.graph.fileAttachment":
        raise MicrosoftError("Seules les pièces jointes de type fichier sont téléchargeables.",
                             status=400, code="unsupported_attachment")
    if meta.get("size", 0) > MAX_ATTACHMENT_BYTES:
        raise MicrosoftError("Pièce jointe trop volumineuse (25 Mo maximum).", status=413,
                             code="too_large")
    resp = client.request("GET", f"{base}/$value", raw=True)
    return (meta.get("name") or "piece-jointe",
            meta.get("contentType") or "application/octet-stream", resp.content)


# --- Agenda & Teams -------------------------------------------------------
def _event_summary(e: dict) -> dict:
    online = e.get("onlineMeeting") or {}
    organizer = _addr(e.get("organizer"))
    return {
        "id": e["id"],
        "subject": e.get("subject") or "(sans titre)",
        "start": _iso_utc(e.get("start")),
        "end": _iso_utc(e.get("end")),
        "is_all_day": bool(e.get("isAllDay")),
        "location": (e.get("location") or {}).get("displayName", ""),
        "is_teams": bool(online.get("joinUrl")),
        "join_url": online.get("joinUrl", ""),
        "organizer_name": organizer["name"],
        "organizer_email": organizer["email"],
        "is_organizer": bool(e.get("isOrganizer")),
        "attendee_count": len(e.get("attendees", [])),
        "is_cancelled": bool(e.get("isCancelled")),
        "web_link": e.get("webLink", ""),
    }


def list_events(user, *, start: datetime, end: datetime) -> list[dict]:
    data = client_for(user).request(
        "GET", "/me/calendarView",
        params={
            "startDateTime": _graph_utc(start)["dateTime"] + "Z",
            "endDateTime": _graph_utc(end)["dateTime"] + "Z",
            "$select": EVENT_FIELDS, "$orderby": "start/dateTime", "$top": 100,
        },
        headers={"Prefer": 'outlook.timezone="UTC"'},
    )
    return [_event_summary(e) for e in data.get("value", []) if not e.get("isCancelled")]


def create_event(user, *, subject: str, body: str, start: datetime, end: datetime,
                 attendees: list[dict], teams: bool = True) -> dict:
    """Crée un évènement Outlook (avec lien Teams si demandé). Outlook envoie les invitations."""
    payload = {
        "subject": subject,
        "body": {"contentType": "Text", "content": body},
        "start": _graph_utc(start),
        "end": _graph_utc(end),
        "attendees": [
            {"emailAddress": {"address": a["email"], "name": a.get("name") or a["email"]},
             "type": "required"}
            for a in attendees
        ],
    }
    if teams:
        payload.update(isOnlineMeeting=True, onlineMeetingProvider="teamsForBusiness")
    event = client_for(user).request(
        "POST", "/me/events", json=payload, headers={"Prefer": 'outlook.timezone="UTC"'})
    summary = _event_summary(event)
    record(action=AuditAction.CREATE, module="microsoft", actor=user,
           message="Évènement Outlook créé" + (" avec lien Teams" if teams else ""))
    return summary


def cancel_event(user, event_id: str, comment: str = "") -> None:
    client = client_for(user)
    eid = _safe_id(event_id)
    try:
        client.request("POST", f"/me/events/{eid}/cancel", json={"comment": comment})
        return
    except MicrosoftError as exc:
        if exc.status_code == 404:
            return  # déjà supprimé côté Outlook
    # `cancel` est refusé sans participants ou si on n'est pas l'organisateur : on supprime.
    client.request("DELETE", f"/me/events/{eid}")


# --- Lien avec les réunions du Hub ---------------------------------------
def _attendee_for(user) -> dict:
    """Adresse à inviter : l'adresse Microsoft du collaborateur si connu, sinon son e-mail Hub."""
    account = getattr(user, "microsoft_account", None)
    return {"email": account.email if account else user.email,
            "name": user.get_full_name() or user.email}


def create_teams_for_meeting(meeting, actor):
    """Ajoute un lien Teams à une réunion du Hub (évènement Outlook de l'organisateur)."""
    from apps.meetings.models import MeetingStatus

    if meeting.teams_event_id:
        raise MicrosoftError("Cette réunion a déjà un lien Teams.", status=409, code="exists")
    if meeting.status in (MeetingStatus.CANCELLED, MeetingStatus.ENDED):
        raise MicrosoftError("La réunion est terminée ou annulée.", status=400, code="closed")

    participants = (meeting.meeting_participants.exclude(user=actor)
                    .select_related("user__microsoft_account"))
    description = meeting.description
    if meeting.agenda:
        description += f"\n\nOrdre du jour :\n{meeting.agenda}"
    description += "\n\n— Réunion planifiée depuis Wagadu Hub"
    event = create_event(
        actor, subject=meeting.title, body=description.strip(),
        start=meeting.start, end=meeting.end,
        attendees=[_attendee_for(p.user) for p in participants], teams=True,
    )
    if not event["join_url"]:
        cancel_event(actor, event["id"])
        raise MicrosoftError(
            "Microsoft n'a pas généré de lien Teams : vérifiez que Teams est activé "
            "sur votre licence Microsoft 365.", status=422, code="teams_unavailable")

    meeting.teams_event_id = event["id"]
    meeting.teams_join_url = event["join_url"]
    meeting.save(update_fields=["teams_event_id", "teams_join_url"])
    record(action=AuditAction.UPDATE, module="meetings", actor=actor, target=meeting,
           message="Lien Teams ajouté à la réunion")
    return meeting


def cancel_teams_for_meeting(meeting, actor=None, *, quiet: bool = False) -> None:
    """Supprime l'évènement Teams/Outlook lié. ``quiet`` : n'échoue jamais (annulation)."""
    if not meeting.teams_event_id:
        return
    owner = meeting.organizer
    try:
        if owner is None:
            raise NotConnected()
        cancel_event(owner, meeting.teams_event_id, comment="Réunion annulée depuis Wagadu Hub.")
    except MicrosoftError:
        if not quiet:
            raise
    meeting.teams_event_id = ""
    meeting.teams_join_url = ""
    meeting.save(update_fields=["teams_event_id", "teams_join_url"])
    if actor is not None:
        record(action=AuditAction.UPDATE, module="meetings", actor=actor, target=meeting,
               message="Lien Teams retiré de la réunion")
