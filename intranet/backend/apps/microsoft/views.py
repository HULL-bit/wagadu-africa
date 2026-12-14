from __future__ import annotations

import hmac

from django.http import HttpResponse, HttpResponseRedirect
from django.utils.http import content_disposition_header
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import graph, services
from .graph import MicrosoftError
from .models import MicrosoftAccount
from .serializers import (
    CalendarRangeSerializer,
    ConnectSerializer,
    EventCreateSerializer,
    MessageUpdateSerializer,
    ReplySerializer,
    SendMailSerializer,
)

NONCE_COOKIE = "ms_oauth_nonce"
COOKIE_PATH = "/api/v1/microsoft/"


class _Base(APIView):
    permission_classes = [IsAuthenticated]


# --- Connexion ------------------------------------------------------------
class StatusView(_Base):
    def get(self, request):
        data = {"configured": graph.is_configured(), "connected": False}
        if data["configured"]:
            try:
                acct = request.user.microsoft_account
            except MicrosoftAccount.DoesNotExist:
                acct = None
            if acct:
                data.update(connected=True, email=acct.email, name=acct.display_name,
                            connected_at=acct.connected_at)
        return Response(data)


class ConnectView(_Base):
    """Renvoie l'URL de consentement Microsoft ; le navigateur y est ensuite redirigé."""

    throttle_scope = "auth"

    def post(self, request):
        ser = ConnectSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        state, nonce = services.build_state(request.user, ser.validated_data["next"])
        url = graph.build_authorize_url(state=state, login_hint=request.user.email)
        resp = Response({"url": url})
        # Le callback arrive par navigation (sans jeton JWT) : le nonce en cookie lie
        # la réponse Microsoft au navigateur qui a lancé la connexion.
        resp.set_cookie(NONCE_COOKIE, nonce, max_age=services.STATE_MAX_AGE, httponly=True,
                        secure=request.is_secure(), samesite="Lax", path=COOKIE_PATH)
        return resp


class CallbackView(APIView):
    """Retour de Microsoft : échange le code, lie le compte, revient sur l'interface."""

    permission_classes = [AllowAny]
    authentication_classes: list = []

    def get(self, request):
        from apps.accounts.models import User

        base = graph.frontend_base()

        def back(page: str, **query):
            qs = "&".join(f"{k}={v}" for k, v in query.items())
            resp = HttpResponseRedirect(f"{base}/{page}?{qs}")
            resp.delete_cookie(NONCE_COOKIE, path=COOKIE_PATH)
            return resp

        try:
            payload = services.read_state(request.GET.get("state", ""))
        except MicrosoftError:
            return back("outlook", ms_error="state")
        page = payload.get("next", "outlook")

        cookie = request.COOKIES.get(NONCE_COOKIE, "")
        if not cookie or not hmac.compare_digest(cookie, payload.get("n", "")):
            return back(page, ms_error="state")
        if request.GET.get("error"):
            denied = request.GET["error"] == "access_denied"
            return back(page, ms_error="denied" if denied else "failed")

        user = User.objects.filter(pk=payload.get("u"), is_active=True).first()
        code = request.GET.get("code")
        if not user or not code:
            return back(page, ms_error="failed")
        try:
            services.connect_account(user, code)
        except MicrosoftError:
            return back(page, ms_error="failed")
        return back(page, ms_connected=1)


class DisconnectView(_Base):
    def post(self, request):
        services.disconnect_account(request.user)
        return Response(status=204)


# --- Courrier -------------------------------------------------------------
class FoldersView(_Base):
    def get(self, request):
        return Response(services.list_folders(request.user))


class MessagesView(_Base):
    def get(self, request):
        try:
            skip = int(request.query_params.get("skip", 0))
        except ValueError:
            skip = 0
        return Response(services.list_messages(
            request.user,
            folder=request.query_params.get("folder", "inbox"),
            skip=skip,
            query=request.query_params.get("q", ""),
        ))


class MessageDetailView(_Base):
    def get(self, request, message_id):
        return Response(services.get_message(request.user, message_id))

    def patch(self, request, message_id):
        ser = MessageUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.set_read(request.user, message_id, ser.validated_data["is_read"])
        return Response(status=204)

    def delete(self, request, message_id):
        services.trash_message(request.user, message_id)
        return Response(status=204)


class SendMailView(_Base):
    throttle_scope = "auth"

    def post(self, request):
        ser = SendMailSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        attachments = services.prepare_attachments(request.FILES.getlist("attachments"))
        services.send_mail(request.user, **ser.validated_data, attachments=attachments)
        return Response(status=204)


class ReplyView(_Base):
    throttle_scope = "auth"

    def post(self, request, message_id):
        ser = ReplySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        attachments = services.prepare_attachments(request.FILES.getlist("attachments"))
        services.reply_mail(request.user, message_id, body=ser.validated_data["body"],
                            reply_all=ser.validated_data["reply_all"], attachments=attachments)
        return Response(status=204)


class AttachmentView(_Base):
    def get(self, request, message_id, attachment_id):
        name, content_type, content = services.get_attachment(
            request.user, message_id, attachment_id)
        resp = HttpResponse(content, content_type=content_type)
        resp["Content-Disposition"] = content_disposition_header(True, name)
        resp["Cache-Control"] = "private, no-store"
        return resp


# --- Agenda & Teams -------------------------------------------------------
class CalendarView(_Base):
    def get(self, request):
        ser = CalendarRangeSerializer(data=request.query_params)
        ser.is_valid(raise_exception=True)
        return Response(services.list_events(request.user, **ser.validated_data))

    def post(self, request):
        ser = EventCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        v = ser.validated_data
        event = services.create_event(
            request.user, subject=v["subject"], body=v["body"], start=v["start"], end=v["end"],
            attendees=[{"email": e} for e in v["attendees"]], teams=v["teams"],
        )
        return Response(event, status=201)


class CalendarEventView(_Base):
    def delete(self, request, event_id):
        services.cancel_event(request.user, event_id)
        return Response(status=204)
