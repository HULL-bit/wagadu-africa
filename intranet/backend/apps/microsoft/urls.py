from django.urls import path

from . import views

urlpatterns = [
    path("microsoft/status/", views.StatusView.as_view(), name="microsoft-status"),
    path("microsoft/connect/", views.ConnectView.as_view(), name="microsoft-connect"),
    path("microsoft/callback/", views.CallbackView.as_view(), name="microsoft-callback"),
    path("microsoft/disconnect/", views.DisconnectView.as_view(), name="microsoft-disconnect"),
    # Courrier
    path("microsoft/mail/folders/", views.FoldersView.as_view(), name="microsoft-folders"),
    path("microsoft/mail/messages/", views.MessagesView.as_view(), name="microsoft-messages"),
    path("microsoft/mail/messages/<str:message_id>/", views.MessageDetailView.as_view(),
         name="microsoft-message"),
    path("microsoft/mail/messages/<str:message_id>/reply/", views.ReplyView.as_view(),
         name="microsoft-reply"),
    path("microsoft/mail/messages/<str:message_id>/attachments/<str:attachment_id>/",
         views.AttachmentView.as_view(), name="microsoft-attachment"),
    path("microsoft/mail/send/", views.SendMailView.as_view(), name="microsoft-send"),
    # Agenda / Teams
    path("microsoft/calendar/", views.CalendarView.as_view(), name="microsoft-calendar"),
    path("microsoft/calendar/<str:event_id>/", views.CalendarEventView.as_view(),
         name="microsoft-event"),
]
