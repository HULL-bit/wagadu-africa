"""Tests de l'intégration Microsoft 365 — Microsoft Graph est remplacé par un faux transport."""
from __future__ import annotations

import datetime
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APIClient

from apps.audit.models import AuditLogEntry
from apps.meetings.models import Meeting, MeetingParticipant
from apps.microsoft import graph
from apps.microsoft.crypto import decrypt, encrypt
from apps.microsoft.models import MicrosoftAccount

pytestmark = pytest.mark.django_db

REDIRECT = "https://intranet.example.org/api/v1/microsoft/callback/"
MS_CONF = {"CLIENT_ID": "cid", "CLIENT_SECRET": "secret", "TENANT_ID": "tenant-guid",
           "REDIRECT_URI": REDIRECT}
API = "/api/v1/microsoft"


# --- Faux Microsoft -------------------------------------------------------
class FakeResponse:
    def __init__(self, status=200, json=None, content=b""):
        self.status_code = status
        self._json = json
        self.content = content if content else (b"{}" if json is not None else b"")

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


class FakeMicrosoft:
    """Remplace ``graph.requests`` : enregistre les appels, répond selon des routes déclarées."""

    RequestException = requests.RequestException

    def __init__(self):
        self.calls: list[dict] = []
        self.routes: list[tuple[str, str, FakeResponse]] = []

    def on(self, method, url_part, status=200, json=None, content=b""):
        self.routes.append((method, url_part, FakeResponse(status, json, content)))

    def _call(self, method, url, **kw):
        self.calls.append({"method": method, "url": url, **kw})
        for m, part, resp in self.routes:
            if m == method and part in url:
                return resp
        return FakeResponse(404, {"error": {"code": "NotFound", "message": "no route"}})

    def post(self, url, **kw):
        return self._call("POST", url, **kw)

    def get(self, url, **kw):
        return self._call("GET", url, **kw)

    def request(self, method, url, **kw):
        return self._call(method, url, **kw)

    def put(self, url, **kw):
        return self._call("PUT", url, **kw)

    def graph_calls(self):
        return [c for c in self.calls if "graph.microsoft.com" in c["url"]]


@pytest.fixture
def ms_settings(settings):
    settings.WAGADU = {**settings.WAGADU, "MICROSOFT": MS_CONF}


@pytest.fixture
def fake(monkeypatch, ms_settings):
    f = FakeMicrosoft()
    monkeypatch.setattr(graph, "requests", f)
    return f


def _connect(user, *, email=None, access="AT-1", expires_in=3600):
    return MicrosoftAccount.objects.create(
        user=user, ms_user_id="ms-1", email=email or user.email, display_name="Test",
        access_token=encrypt(access), refresh_token=encrypt("RT-1"),
        expires_at=timezone.now() + datetime.timedelta(seconds=expires_in),
    )


@pytest.fixture
def connected(employee, fake):
    return _connect(employee)


# --- Configuration & statut ----------------------------------------------
def test_status_when_not_configured(auth, employee):
    resp = auth(employee).get(f"{API}/status/")
    assert resp.status_code == 200
    assert resp.data == {"configured": False, "connected": False}
    assert auth(employee).get("/api/v1/integrations/status/").data["microsoft"]["configured"] is False


def test_endpoints_return_503_when_not_configured(auth, employee):
    assert auth(employee).get(f"{API}/mail/folders/").status_code == 503
    assert auth(employee).post(f"{API}/connect/", {}, format="json").status_code == 503


def test_requires_authentication(api, ms_settings):
    assert api.get(f"{API}/mail/folders/").status_code == 401
    assert api.get(f"{API}/status/").status_code == 401


def test_mail_requires_connected_account(auth, employee, fake):
    resp = auth(employee).get(f"{API}/mail/folders/")
    assert resp.status_code == 409
    assert resp.data["code"] == "not_connected"
    assert fake.graph_calls() == []


def test_status_connected(auth, employee, connected):
    data = auth(employee).get(f"{API}/status/").data
    assert data["configured"] and data["connected"]
    assert data["email"] == employee.email
    assert "access_token" not in data and "refresh_token" not in data


# --- Connexion OAuth ------------------------------------------------------
def _start_connect(auth, user, next_page="outlook"):
    resp = auth(user).post(f"{API}/connect/", {"next": next_page}, format="json")
    assert resp.status_code == 200
    qs = parse_qs(urlsplit(resp.data["url"]).query)
    return resp, qs


def test_connect_builds_consent_url_and_sets_nonce_cookie(auth, employee, ms_settings):
    resp, qs = _start_connect(auth, employee)
    url = urlsplit(resp.data["url"])
    assert url.netloc == "login.microsoftonline.com"
    assert url.path == "/tenant-guid/oauth2/v2.0/authorize"
    assert qs["client_id"] == ["cid"] and qs["redirect_uri"] == [REDIRECT]
    assert qs["login_hint"] == [employee.email]
    scopes = qs["scope"][0].split()
    assert {"offline_access", "Mail.ReadWrite", "Mail.Send", "Calendars.ReadWrite"} <= set(scopes)
    cookie = resp.cookies["ms_oauth_nonce"]
    assert cookie.value and cookie["httponly"] and cookie["samesite"] == "Lax"


def _callback(state, nonce, **extra):
    browser = APIClient()  # navigation depuis Microsoft : aucun jeton JWT, seulement le cookie
    if nonce is not None:
        browser.cookies["ms_oauth_nonce"] = nonce
    return browser.get(f"{API}/callback/", {"state": state, **extra})


def test_callback_links_account_and_encrypts_tokens(auth, employee, fake):
    fake.on("POST", "/oauth2/v2.0/token", json={
        "access_token": "AT-secret", "refresh_token": "RT-secret", "expires_in": 3600,
        "scope": "Mail.ReadWrite"})
    fake.on("GET", "/v1.0/me", json={
        "id": "ms-42", "displayName": "Awa Diop", "mail": "awa@wagadu-africa.org"})
    resp, qs = _start_connect(auth, employee, "teams")
    cb = _callback(qs["state"][0], resp.cookies["ms_oauth_nonce"].value, code="the-code")

    assert cb.status_code == 302
    assert cb["Location"] == "https://intranet.example.org/teams?ms_connected=1"
    acct = MicrosoftAccount.objects.get(user=employee)
    assert acct.email == "awa@wagadu-africa.org" and acct.ms_user_id == "ms-42"
    # jamais en clair en base
    assert "AT-secret" not in acct.access_token and "RT-secret" not in acct.refresh_token
    assert decrypt(acct.access_token) == "AT-secret"
    token_call = fake.calls[0]
    assert token_call["data"]["code"] == "the-code" and token_call["data"]["client_secret"] == "secret"
    assert AuditLogEntry.objects.filter(module="microsoft", actor=employee).exists()


@pytest.mark.parametrize("cookie", [None, "wrong-nonce"])
def test_callback_rejects_missing_or_mismatching_nonce(auth, employee, fake, cookie):
    _, qs = _start_connect(auth, employee)
    cb = _callback(qs["state"][0], cookie, code="the-code")
    assert cb.status_code == 302 and "ms_error=state" in cb["Location"]
    assert not MicrosoftAccount.objects.exists()
    assert fake.calls == []  # le code n'est même pas échangé


def test_callback_rejects_tampered_state(employee, fake):
    cb = _callback("not.a.valid.state", "x", code="c")
    assert "ms_error=state" in cb["Location"]
    assert not MicrosoftAccount.objects.exists()


def test_callback_handles_user_denial(auth, employee, fake):
    resp, qs = _start_connect(auth, employee)
    cb = _callback(qs["state"][0], resp.cookies["ms_oauth_nonce"].value, error="access_denied",
                   error_description="<script>")
    assert cb["Location"].endswith("/outlook?ms_error=denied")
    assert "script" not in cb["Location"]  # le message Microsoft n'est jamais répercuté
    assert not MicrosoftAccount.objects.exists()


def test_callback_failed_exchange(auth, employee, fake):
    fake.on("POST", "/oauth2/v2.0/token", status=400, json={"error": "invalid_request"})
    resp, qs = _start_connect(auth, employee)
    cb = _callback(qs["state"][0], resp.cookies["ms_oauth_nonce"].value, code="bad")
    assert cb["Location"].endswith("/outlook?ms_error=failed")
    assert not MicrosoftAccount.objects.exists()


def test_disconnect_removes_account(auth, employee, connected):
    assert auth(employee).post(f"{API}/disconnect/", {}, format="json").status_code == 204
    assert not MicrosoftAccount.objects.filter(user=employee).exists()


# --- Jetons ---------------------------------------------------------------
def test_expired_access_token_is_refreshed(auth, employee, fake):
    acct = _connect(employee, access="OLD", expires_in=-10)
    fake.on("POST", "/oauth2/v2.0/token", json={
        "access_token": "NEW", "refresh_token": "RT-2", "expires_in": 3600})
    fake.on("POST", "/$batch", json={"responses": []})
    assert auth(employee).get(f"{API}/mail/folders/").status_code == 200

    assert fake.calls[0]["data"]["grant_type"] == "refresh_token"
    assert fake.calls[0]["data"]["refresh_token"] == "RT-1"
    assert fake.graph_calls()[0]["headers"]["Authorization"] == "Bearer NEW"
    acct.refresh_from_db()
    assert decrypt(acct.access_token) == "NEW" and decrypt(acct.refresh_token) == "RT-2"


def test_revoked_refresh_token_disconnects_account(auth, employee, fake):
    _connect(employee, expires_in=-10)
    fake.on("POST", "/oauth2/v2.0/token", status=400, json={"error": "invalid_grant"})
    resp = auth(employee).get(f"{API}/mail/folders/")
    assert resp.status_code == 409 and resp.data["code"] == "reconnect"
    assert not MicrosoftAccount.objects.filter(user=employee).exists()


def test_each_user_only_uses_their_own_token(auth, employee, chef, fake):
    _connect(employee, access="TOKEN-EMPLOYEE")
    _connect(chef, access="TOKEN-CHEF")
    fake.on("GET", "/me/mailFolders/inbox/messages", json={"value": []})
    auth(employee).get(f"{API}/mail/messages/")
    auth(chef).get(f"{API}/mail/messages/")
    tokens = [c["headers"]["Authorization"] for c in fake.graph_calls()]
    assert tokens == ["Bearer TOKEN-EMPLOYEE", "Bearer TOKEN-CHEF"]


# --- Courrier -------------------------------------------------------------
def test_list_folders_uses_one_batch_call(auth, employee, connected, fake):
    fake.on("POST", "/$batch", json={"responses": [
        {"id": "inbox", "status": 200,
         "body": {"displayName": "Boîte de réception", "unreadItemCount": 3, "totalItemCount": 40}},
        {"id": "archive", "status": 404, "body": {}},
        {"id": "sentitems", "status": 200,
         "body": {"displayName": "Éléments envoyés", "unreadItemCount": 0, "totalItemCount": 9}},
    ]})
    resp = auth(employee).get(f"{API}/mail/folders/")
    assert [f["key"] for f in resp.data] == ["inbox", "sentitems"]
    assert resp.data[0] == {"key": "inbox", "name": "Boîte de réception", "unread": 3, "total": 40}
    assert len(fake.graph_calls()) == 1


def test_list_messages_normalizes_and_paginates(auth, employee, connected, fake):
    fake.on("GET", "/me/mailFolders/inbox/messages", json={
        "@odata.nextLink": "https://graph.microsoft.com/next",
        "value": [{
            "id": "m1", "subject": "Courrier du préfet", "isRead": False, "hasAttachments": True,
            "receivedDateTime": "2026-12-14T08:00:00Z", "bodyPreview": "Bonjour",
            "from": {"emailAddress": {"name": "Préfecture", "address": "pref@gouv.sn"}},
        }, {"id": "m2", "from": None}]})
    resp = auth(employee).get(f"{API}/mail/messages/", {"skip": "25"})
    assert resp.data["has_more"] is True
    first = resp.data["results"][0]
    assert first["from_email"] == "pref@gouv.sn" and first["is_read"] is False
    assert resp.data["results"][1]["subject"] == "(sans objet)"
    params = fake.graph_calls()[0]["params"]
    assert params["$skip"] == 25 and params["$orderby"] == "receivedDateTime desc"


def test_search_does_not_combine_search_with_orderby(auth, employee, connected, fake):
    fake.on("GET", "/messages", json={"value": []})
    auth(employee).get(f'{API}/mail/messages/', {"q": 'rapport "annuel"'})
    params = fake.graph_calls()[0]["params"]
    assert params["$search"] == '"rapport  annuel"'  # guillemets internes neutralisés
    assert "$orderby" not in params and "$skip" not in params


@pytest.mark.parametrize("folder", ["../me/drive", "inbox/../x", "a b", "x" * 600])
def test_folder_param_cannot_inject_graph_path(auth, employee, connected, fake, folder):
    resp = auth(employee).get(f"{API}/mail/messages/", {"folder": folder})
    assert resp.status_code == 400
    assert fake.graph_calls() == []


def test_get_message_returns_html_body_and_attachments(auth, employee, connected, fake):
    # l'identifiant Graph est encodé dans le chemin : « = » → %3D
    fake.on("GET", "/me/messages/AAMk-id_1%3D", json={
        "id": "AAMk-id_1=", "subject": "Convention", "isRead": True,
        "from": {"emailAddress": {"name": "Bailleur", "address": "b@bailleur.org"}},
        "toRecipients": [{"emailAddress": {"name": "Moi", "address": "moi@wagadu-africa.org"}}],
        "ccRecipients": [], "webLink": "https://outlook.office.com/mail/x",
        "body": {"contentType": "html", "content": "<p>Voir PJ</p>"},
        "attachments": [{"id": "att1", "name": "convention.pdf", "size": 1234,
                         "contentType": "application/pdf", "isInline": False}]})
    resp = auth(employee).get(f"{API}/mail/messages/AAMk-id_1=/")
    assert resp.status_code == 200
    assert resp.data["body_type"] == "html" and resp.data["body"] == "<p>Voir PJ</p>"
    assert resp.data["attachments"][0]["name"] == "convention.pdf"
    assert resp.data["to"][0]["email"] == "moi@wagadu-africa.org"
    assert 'body-content-type="html"' in fake.graph_calls()[0]["headers"]["Prefer"]


def test_mark_read_and_trash(auth, employee, connected, fake):
    fake.on("PATCH", "/me/messages/m1", status=200, json={"id": "m1"})
    fake.on("POST", "/me/messages/m1/move", status=201, json={"id": "m1"})
    assert auth(employee).patch(f"{API}/mail/messages/m1/", {"is_read": True},
                                format="json").status_code == 204
    assert auth(employee).delete(f"{API}/mail/messages/m1/").status_code == 204
    calls = fake.graph_calls()
    assert calls[0]["json"] == {"isRead": True}
    # corbeille récupérable : déplacement, pas de suppression définitive
    assert calls[1]["method"] == "POST" and calls[1]["json"] == {"destinationId": "deleteditems"}
    assert not any(c["method"] == "DELETE" for c in calls)


def test_send_mail(auth, employee, connected, fake):
    fake.on("POST", "/me/sendMail", status=202)
    resp = auth(employee).post(f"{API}/mail/send/", {
        "to": ["a@ong.org"], "cc": ["b@ong.org"], "subject": "Bonjour", "body": "Salut"},
        format="json")
    assert resp.status_code == 204
    payload = fake.graph_calls()[0]["json"]
    assert payload["saveToSentItems"] is True
    assert payload["message"]["toRecipients"] == [{"emailAddress": {"address": "a@ong.org"}}]
    assert payload["message"]["body"] == {"contentType": "Text", "content": "Salut"}
    entry = AuditLogEntry.objects.filter(module="microsoft", action="send").get()
    assert "Salut" not in entry.message and "a@ong.org" not in entry.message  # pas de contenu en audit


@pytest.mark.parametrize("payload", [
    {"to": [], "subject": "x"}, {"to": ["pas-un-email"], "subject": "x"}, {"subject": "x"},
])
def test_send_mail_validates_recipients(auth, employee, connected, fake, payload):
    assert auth(employee).post(f"{API}/mail/send/", payload, format="json").status_code == 400
    assert fake.graph_calls() == []


def test_reply_and_reply_all(auth, employee, connected, fake):
    fake.on("POST", "/reply", status=202)
    fake.on("POST", "/replyAll", status=202)
    c = auth(employee)
    assert c.post(f"{API}/mail/messages/m9/reply/", {"body": "Merci"}, format="json").status_code == 204
    assert c.post(f"{API}/mail/messages/m9/reply/", {"body": "Merci", "reply_all": True},
                  format="json").status_code == 204
    urls = [x["url"] for x in fake.graph_calls()]
    assert urls[0].endswith("/me/messages/m9/reply") and urls[1].endswith("/me/messages/m9/replyAll")


def test_download_attachment(auth, employee, connected, fake):
    fake.on("GET", "/attachments/a1/$value", content=b"%PDF-1.4 contenu")
    fake.on("GET", "/attachments/a1", json={
        "@odata.type": "#microsoft.graph.fileAttachment", "name": "Rapport é.pdf",
        "contentType": "application/pdf", "size": 16})
    resp = auth(employee).get(f"{API}/mail/messages/m1/attachments/a1/")
    assert resp.status_code == 200 and resp.content == b"%PDF-1.4 contenu"
    assert resp["Content-Type"] == "application/pdf"
    assert resp["Content-Disposition"].startswith("attachment;")
    assert resp["Cache-Control"] == "private, no-store"


@pytest.mark.parametrize("meta,status", [
    ({"@odata.type": "#microsoft.graph.itemAttachment", "name": "x", "size": 1}, 400),
    ({"@odata.type": "#microsoft.graph.fileAttachment", "name": "x", "size": 26 * 1024 * 1024}, 413),
])
def test_download_attachment_refuses_unsupported_or_huge(auth, employee, connected, fake, meta, status):
    fake.on("GET", "/attachments/a1", json=meta)
    assert auth(employee).get(f"{API}/mail/messages/m1/attachments/a1/").status_code == status
    assert len(fake.graph_calls()) == 1  # le contenu n'est jamais téléchargé


# --- Pièces jointes à l'envoi --------------------------------------------
UPLOAD_URL = "https://outlook.office.com/api/gv1.0/AttachmentSessions('abc')?authtoken=x"


def _file(name="lettre.pdf", size=100, ctype="application/pdf"):
    return SimpleUploadedFile(name, b"x" * size, content_type=ctype)


def _post_mail(client, files, **extra):
    return client.post(f"{API}/mail/send/", {
        "to": ["a@ong.org"], "subject": "Courrier", "body": "Ci-joint", "attachments": files,
        **extra}, format="multipart")


def _calls(fake, method=None, part=""):
    return [c for c in fake.graph_calls()
            if (method is None or c["method"] == method) and part in c["url"]]


def test_send_with_small_attachment_uses_draft_flow(auth, employee, connected, fake):
    fake.on("POST", "/me/messages/d1/attachments", status=201, json={"id": "att"})
    fake.on("POST", "/me/messages/d1/send", status=202)
    fake.on("POST", "/me/messages", status=201, json={"id": "d1"})
    resp = _post_mail(auth(employee), [_file("lettre é.pdf", 500)])
    assert resp.status_code == 204, resp.data

    urls = [c["url"].replace("https://graph.microsoft.com/v1.0", "") for c in fake.graph_calls()]
    assert urls == ["/me/messages", "/me/messages/d1/attachments", "/me/messages/d1/send"]
    assert not _calls(fake, part="/sendMail")  # le brouillon est envoyé, pas sendMail
    att = fake.graph_calls()[1]["json"]
    assert att["@odata.type"] == "#microsoft.graph.fileAttachment"
    assert att["name"] == "lettre é.pdf" and att["contentType"] == "application/pdf"
    import base64
    assert base64.b64decode(att["contentBytes"]) == b"x" * 500
    draft = fake.graph_calls()[0]["json"]
    assert draft["toRecipients"] == [{"emailAddress": {"address": "a@ong.org"}}]
    entry = AuditLogEntry.objects.filter(module="microsoft", action="send").get()
    assert "1 pièce(s) jointe(s)" in entry.message and "lettre" not in entry.message


def test_send_without_attachment_still_uses_sendmail(auth, employee, connected, fake):
    fake.on("POST", "/me/sendMail", status=202)
    resp = _post_mail(auth(employee), [])
    assert resp.status_code == 204
    assert [c["url"].rsplit("/", 1)[-1] for c in fake.graph_calls()] == ["sendMail"]


def test_large_attachment_uses_upload_session_in_chunks(auth, employee, connected, fake):
    from apps.microsoft.services import CHUNK_BYTES, INLINE_LIMIT

    size = INLINE_LIMIT + 1000  # trop gros pour l'envoi direct, et > 1 morceau
    assert size > CHUNK_BYTES
    fake.on("POST", "/createUploadSession", json={"uploadUrl": UPLOAD_URL})
    fake.on("POST", "/me/messages/d1/send", status=202)
    fake.on("POST", "/me/messages", status=201, json={"id": "d1"})
    fake.on("PUT", "outlook.office.com", status=200, json={})
    resp = _post_mail(auth(employee), [_file("scan.pdf", size)])
    assert resp.status_code == 204, resp.data

    session = _calls(fake, part="createUploadSession")[0]["json"]["AttachmentItem"]
    assert session == {"attachmentType": "file", "name": "scan.pdf", "size": size,
                       "contentType": "application/pdf"}
    puts = [c for c in fake.calls if c["method"] == "PUT"]
    assert [c["headers"]["Content-Range"] for c in puts] == [
        f"bytes 0-{CHUNK_BYTES - 1}/{size}", f"bytes {CHUNK_BYTES}-{size - 1}/{size}"]
    assert all("Authorization" not in c["headers"] for c in puts)  # URL pré-authentifiée
    assert sum(len(c["data"]) for c in puts) == size
    assert not _calls(fake, part="/attachments") or all(
        "createUploadSession" in c["url"] for c in _calls(fake, part="/attachments"))


def test_upload_url_must_belong_to_microsoft(auth, employee, connected, fake):
    from apps.microsoft.services import INLINE_LIMIT

    fake.on("POST", "/createUploadSession", json={"uploadUrl": "https://evil.example.org/x"})
    fake.on("DELETE", "/me/messages/d1", status=204)
    fake.on("POST", "/me/messages", status=201, json={"id": "d1"})
    resp = _post_mail(auth(employee), [_file("gros.pdf", INLINE_LIMIT + 10)])
    assert resp.status_code == 502 and resp.data["code"] == "bad_upload_url"
    assert not [c for c in fake.calls if c["method"] == "PUT"]  # aucune donnée envoyée


def test_failed_send_deletes_the_orphan_draft(auth, employee, connected, fake):
    fake.on("POST", "/me/messages/d1/attachments", status=500, json={"error": {"code": "boom"}})
    fake.on("DELETE", "/me/messages/d1", status=204)
    fake.on("POST", "/me/messages", status=201, json={"id": "d1"})
    resp = _post_mail(auth(employee), [_file()])
    assert resp.status_code == 502
    assert [c["method"] for c in fake.graph_calls()][-1] == "DELETE"
    assert not _calls(fake, part="/send")  # jamais envoyé à moitié


@pytest.mark.parametrize("files,status,code", [
    ([_file(f"f{i}.txt", 10) for i in range(11)], 400, "too_many_files"),
    ([SimpleUploadedFile("vide.txt", b"")], 400, "empty_file"),
    ([_file("énorme.bin", 21 * 1024 * 1024)], 413, "file_too_large"),
    ([_file(f"g{i}.bin", 9 * 1024 * 1024) for i in range(3)], 413, "total_too_large"),
])
def test_attachment_limits(auth, employee, connected, fake, files, status, code):
    resp = _post_mail(auth(employee), files)
    assert resp.status_code == status and resp.data["code"] == code
    assert fake.graph_calls() == []  # rien n'est envoyé à Microsoft


def test_attachment_filename_and_type_are_sanitized(auth, employee, connected, fake):
    fake.on("POST", "/me/messages/d1/attachments", status=201, json={})
    fake.on("POST", "/me/messages/d1/send", status=202)
    fake.on("POST", "/me/messages", status=201, json={"id": "d1"})
    bad = SimpleUploadedFile("../../etc/passwd.txt", b"abc", content_type="pas-un-type-mime")
    assert _post_mail(auth(employee), [bad]).status_code == 204
    att = _calls(fake, part="/attachments")[0]["json"]
    assert att["name"] == "passwd.txt" and att["contentType"] == "application/octet-stream"


def test_reply_with_attachment_creates_a_reply_draft(auth, employee, connected, fake):
    fake.on("POST", "/me/messages/m9/createReplyAll", status=201, json={"id": "r1"})
    fake.on("POST", "/me/messages/r1/attachments", status=201, json={})
    fake.on("POST", "/me/messages/r1/send", status=202)
    resp = auth(employee).post(f"{API}/mail/messages/m9/reply/", {
        "body": "Voir PJ", "reply_all": "true", "attachments": [_file()]}, format="multipart")
    assert resp.status_code == 204, resp.data
    calls = fake.graph_calls()
    assert calls[0]["url"].endswith("/me/messages/m9/createReplyAll")
    assert calls[0]["json"] == {"comment": "Voir PJ"}
    assert calls[-1]["url"].endswith("/me/messages/r1/send")


def test_reply_without_attachment_is_unchanged(auth, employee, connected, fake):
    fake.on("POST", "/replyAll", status=202)
    resp = auth(employee).post(f"{API}/mail/messages/m9/reply/", {
        "body": "ok", "reply_all": True}, format="json")
    assert resp.status_code == 204
    assert fake.graph_calls()[0]["url"].endswith("/me/messages/m9/replyAll")


# --- Erreurs Graph --------------------------------------------------------
@pytest.mark.parametrize("graph_status,expected", [(403, 403), (404, 404), (429, 429), (500, 502)])
def test_graph_errors_are_mapped(auth, employee, connected, fake, graph_status, expected):
    fake.on("GET", "/me/mailFolders/inbox/messages", status=graph_status,
            json={"error": {"code": "ErrorX", "message": "boom"}})
    resp = auth(employee).get(f"{API}/mail/messages/")
    assert resp.status_code == expected
    assert resp.data["code"] == "ErrorX"


def test_network_failure_is_a_502(auth, employee, connected, fake, monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(fake, "request", boom)
    resp = auth(employee).get(f"{API}/mail/messages/")
    assert resp.status_code == 502


def test_token_rejected_twice_disconnects(auth, employee, connected, fake):
    fake.on("POST", "/oauth2/v2.0/token", json={"access_token": "N", "expires_in": 3600})
    fake.on("GET", "/me/mailFolders/inbox/messages", status=401, json={"error": {"code": "x"}})
    resp = auth(employee).get(f"{API}/mail/messages/")
    assert resp.status_code == 409
    assert not MicrosoftAccount.objects.filter(user=employee).exists()


# --- Agenda / Teams -------------------------------------------------------
EVENT = {
    "id": "ev1", "subject": "Comité", "isAllDay": False, "isCancelled": False,
    "isOrganizer": True, "webLink": "https://outlook.office.com/calendar/x",
    "start": {"dateTime": "2026-12-15T09:00:00.0000000", "timeZone": "UTC"},
    "end": {"dateTime": "2026-12-15T10:00:00.0000000", "timeZone": "UTC"},
    "location": {"displayName": "Salle 2"},
    "organizer": {"emailAddress": {"name": "Moi", "address": "moi@x.org"}},
    "attendees": [{}, {}],
    "isOnlineMeeting": True,
    "onlineMeeting": {"joinUrl": "https://teams.microsoft.com/l/meetup-join/abc"},
}


def test_calendar_lists_teams_events_in_utc(auth, employee, connected, fake):
    fake.on("GET", "/me/calendarView", json={"value": [
        EVENT, {**EVENT, "id": "ev2", "isCancelled": True},
        {**EVENT, "id": "ev3", "onlineMeeting": None, "isOnlineMeeting": False}]})
    resp = auth(employee).get(f"{API}/calendar/", {
        "start": "2026-12-14T00:00:00Z", "end": "2026-12-21T00:00:00Z"})
    assert [e["id"] for e in resp.data] == ["ev1", "ev3"]  # l'évènement annulé est masqué
    assert resp.data[0]["is_teams"] is True and resp.data[1]["is_teams"] is False
    assert resp.data[0]["start"] == "2026-12-15T09:00:00Z"
    assert resp.data[0]["join_url"].startswith("https://teams.microsoft.com/")
    call = fake.graph_calls()[0]
    assert call["params"]["startDateTime"] == "2026-12-14T00:00:00Z"
    assert 'outlook.timezone="UTC"' in call["headers"]["Prefer"]


def test_calendar_rejects_bad_ranges(auth, employee, connected, fake):
    c = auth(employee)
    assert c.get(f"{API}/calendar/", {"start": "2026-12-20T00:00:00Z",
                                      "end": "2026-12-14T00:00:00Z"}).status_code == 400
    assert c.get(f"{API}/calendar/", {"start": "2026-01-01T00:00:00Z",
                                      "end": "2026-12-14T00:00:00Z"}).status_code == 400
    assert c.get(f"{API}/calendar/").status_code == 400
    assert fake.graph_calls() == []


def test_create_teams_event(auth, employee, connected, fake):
    fake.on("POST", "/me/events", status=201, json=EVENT)
    resp = auth(employee).post(f"{API}/calendar/", {
        "subject": "Comité", "start": "2026-12-15T09:00:00+01:00",
        "end": "2026-12-15T10:00:00+01:00", "attendees": ["x@y.org"]}, format="json")
    assert resp.status_code == 201 and resp.data["join_url"]
    payload = fake.graph_calls()[0]["json"]
    assert payload["isOnlineMeeting"] is True
    assert payload["onlineMeetingProvider"] == "teamsForBusiness"
    assert payload["start"] == {"dateTime": "2026-12-15T08:00:00", "timeZone": "UTC"}  # +01:00 → UTC
    assert payload["attendees"][0]["emailAddress"]["address"] == "x@y.org"


def test_cancel_event_falls_back_to_delete(auth, employee, connected, fake):
    fake.on("POST", "/me/events/ev1/cancel", status=403, json={"error": {"code": "ErrorAccessDenied"}})
    fake.on("DELETE", "/me/events/ev1", status=204)
    assert auth(employee).delete(f"{API}/calendar/ev1/").status_code == 204
    assert [c["method"] for c in fake.graph_calls()] == ["POST", "DELETE"]


# --- Lien avec les réunions du Hub ---------------------------------------
def _meeting(organizer, *participants):
    m = Meeting.objects.create(
        title="Revue projet", description="Point mensuel", agenda="1. Budget",
        organizer=organizer, start=timezone.now() + datetime.timedelta(hours=2),
        end=timezone.now() + datetime.timedelta(hours=3))
    MeetingParticipant.objects.create(meeting=m, user=organizer, is_organizer=True)
    for p in participants:
        MeetingParticipant.objects.create(meeting=m, user=p)
    return m


def test_meeting_gets_teams_link_and_invites_participants(auth, employee, chef, connected, fake):
    _connect(chef, email="chef@wagadu-africa.org")  # adresse Microsoft ≠ adresse Hub
    fake.on("POST", "/me/events", status=201, json=EVENT)
    m = _meeting(employee, chef)

    resp = auth(employee).post(f"/api/v1/meetings/{m.id}/teams/", {}, format="json")
    assert resp.status_code == 200
    assert resp.data["teams_join_url"] == EVENT["onlineMeeting"]["joinUrl"]
    m.refresh_from_db()
    assert m.teams_event_id == "ev1"
    payload = fake.graph_calls()[0]["json"]
    assert [a["emailAddress"]["address"] for a in payload["attendees"]] == ["chef@wagadu-africa.org"]
    assert "Ordre du jour" in payload["body"]["content"] and payload["subject"] == "Revue projet"

    # idempotence : un second appel ne crée pas de doublon
    again = auth(employee).post(f"/api/v1/meetings/{m.id}/teams/", {}, format="json")
    assert again.status_code == 409
    assert len([c for c in fake.graph_calls() if c["url"].endswith("/me/events")]) == 1


def test_only_organizer_can_manage_teams_link(auth, employee, chef, connected, fake):
    _connect(chef)
    m = _meeting(employee, chef)
    assert auth(chef).post(f"/api/v1/meetings/{m.id}/teams/", {}, format="json").status_code == 403
    assert fake.graph_calls() == []


def test_meeting_teams_requires_connected_organizer(auth, employee, fake):
    m = _meeting(employee)
    resp = auth(employee).post(f"/api/v1/meetings/{m.id}/teams/", {}, format="json")
    assert resp.status_code == 409 and resp.data["code"] == "not_connected"


def test_meeting_without_teams_license_cleans_up_event(auth, employee, connected, fake):
    fake.on("POST", "/me/events", status=201, json={**EVENT, "onlineMeeting": None})
    fake.on("POST", "/me/events/ev1/cancel", status=202)
    m = _meeting(employee)
    resp = auth(employee).post(f"/api/v1/meetings/{m.id}/teams/", {}, format="json")
    assert resp.status_code == 422 and resp.data["code"] == "teams_unavailable"
    m.refresh_from_db()
    assert m.teams_event_id == "" and m.teams_join_url == ""
    assert fake.graph_calls()[-1]["url"].endswith("/me/events/ev1/cancel")


def test_remove_teams_link(auth, employee, connected, fake):
    fake.on("POST", "/me/events/ev1/cancel", status=202)
    m = _meeting(employee)
    m.teams_event_id, m.teams_join_url = "ev1", "https://teams.microsoft.com/l/x"
    m.save()
    resp = auth(employee).delete(f"/api/v1/meetings/{m.id}/teams/")
    assert resp.status_code == 200 and resp.data["teams_join_url"] == ""
    m.refresh_from_db()
    assert m.teams_event_id == ""


def test_cancelling_meeting_cancels_outlook_event_even_if_microsoft_fails(
        auth, employee, connected, fake):
    fake.on("POST", "/me/events/ev1/cancel", status=500, json={"error": {"code": "x"}})
    fake.on("DELETE", "/me/events/ev1", status=500, json={"error": {"code": "x"}})
    m = _meeting(employee)
    m.teams_event_id, m.teams_join_url = "ev1", "https://teams.microsoft.com/l/x"
    m.save()
    assert auth(employee).delete(f"/api/v1/meetings/{m.id}/").status_code == 204
    m.refresh_from_db()
    assert m.status == "cancelled"  # l'annulation Hub n'est jamais bloquée par Microsoft
    assert m.teams_event_id == ""


def test_join_exposes_teams_link(auth, employee, connected):
    m = _meeting(employee)
    m.teams_join_url = "https://teams.microsoft.com/l/x"
    m.save()
    assert auth(employee).get(f"/api/v1/meetings/{m.id}/join/").data["teams_join_url"] == m.teams_join_url


def test_crypto_roundtrip_and_tamper():
    token = encrypt("hello")
    assert token != "hello" and decrypt(token) == "hello"
    assert decrypt("garbage") is None
