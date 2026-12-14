from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class MicrosoftAccount(models.Model):
    """Compte Microsoft 365 (Outlook / Teams) lié à un utilisateur du Hub.

    Autorisation OAuth2 *déléguée* : le Hub n'agit que dans la boîte et
    l'agenda de la personne qui a donné son consentement.
    Les jetons sont chiffrés (voir ``crypto.py``).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="microsoft_account"
    )
    ms_user_id = models.CharField(max_length=64)
    email = models.CharField(max_length=254, help_text=_("Adresse professionnelle Microsoft 365."))
    display_name = models.CharField(max_length=255, blank=True)
    access_token = models.TextField(help_text=_("Chiffré."))
    refresh_token = models.TextField(help_text=_("Chiffré."))
    expires_at = models.DateTimeField()
    scopes = models.TextField(blank=True)
    connected_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("compte Microsoft 365")

    def __str__(self) -> str:
        return f"{self.user} ↔ {self.email}"
