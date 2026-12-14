# Microsoft 365 — Outlook & Teams dans le Hub

Chaque collaborateur connecte **son compte professionnel Microsoft 365** au Hub
et retrouve, sans quitter l'intranet :

Les deux intégrations sont **regroupées dans les menus existants**, sous forme d'onglets :
menu **Courrier** → onglets *Registre du courrier* (courrier administratif) et *Boîte Outlook* ;
menu **Réunions** → onglets *Réunions du Hub* et *Réunions Teams*. Un collaborateur sans la
permission `mail.view` voit « Courrier » mener directement à sa boîte Outlook.

| Page | Fonctions |
|---|---|
| `/outlook` — *Boîte Outlook* | dossiers (réception, brouillons, envoyés, archives, indésirables, supprimés), recherche, lecture (HTML isolé), pièces jointes reçues, nouveau message **avec pièces jointes**, répondre / répondre à tous (avec pièces jointes), supprimer (→ éléments supprimés), ouvrir dans Outlook |
| `/teams` — *Réunions Teams* | réunions des 14 prochains jours, **Rejoindre dans Teams**, créer une réunion Teams (invitations envoyées par Outlook), annuler |
| `/meetings/[id]` — fiche d'une réunion du Hub | bouton **Ajouter un lien Teams** : crée l'évènement dans l'agenda Outlook de l'organisateur, invite les participants, affiche le lien aux invités. L'annulation de la réunion annule aussi l'évènement Outlook |

Jitsi reste disponible : une réunion peut avoir un lien Jitsi, un lien Teams, ou les deux.

> **Pourquoi pas une simple « fenêtre » Outlook / Teams ?** `outlook.office.com` et
> `teams.microsoft.com` interdisent d'être affichés dans une autre page
> (`X-Frame-Options` / `frame-ancestors`). L'intégration passe donc par l'API officielle
> **Microsoft Graph**, avec une interface native du Hub. Pour tout le reste, le bouton
> « Ouvrir dans Outlook » renvoie vers l'application Microsoft.

## Mise en service (une seule fois, par un administrateur Microsoft 365)

1. **Entra ID** (<https://entra.microsoft.com>) → *Applications* → *Inscriptions d'applications* →
   **Nouvelle inscription**
   - Nom : `Wagadu Hub`
   - Types de comptes pris en charge : **Comptes dans cet annuaire organisationnel uniquement** (locataire unique)
   - URI de redirection → plateforme **Web** :
     `https://intranet.wagadu-africa.org/api/v1/microsoft/callback/`
     (identique, au caractère près, à `MS_REDIRECT_URI`)
2. **Autorisations de l'API** → *Ajouter une autorisation* → *Microsoft Graph* →
   **Autorisations déléguées** : `User.Read`, `Mail.ReadWrite`, `Mail.Send`,
   `Calendars.ReadWrite`, `offline_access`, `openid`, `profile`.
   Cliquer **Accorder le consentement administrateur** : sinon, selon la configuration du
   tenant, chaque collaborateur verra un écran « approbation de l'administrateur requise ».
3. **Certificats & secrets** → *Nouveau secret client* → copier la **Valeur** (affichée une seule fois).
   Les secrets expirent (24 mois maximum) : prévoir un rappel de renouvellement.
4. Dans **Vue d'ensemble**, noter l'*ID d'application (client)* et l'*ID de l'annuaire (locataire)*.
5. Dans `infra/.env` du serveur :
   ```
   MS_CLIENT_ID=<ID d'application>
   MS_CLIENT_SECRET=<valeur du secret>
   MS_TENANT_ID=<ID de l'annuaire>
   MS_REDIRECT_URI=https://intranet.wagadu-africa.org/api/v1/microsoft/callback/
   ```
6. Redémarrer : `docker compose -f infra/docker-compose.yml up -d backend`
   (les migrations s'appliquent au démarrage).

Tant que ces variables sont vides, les pages affichent « Microsoft 365 n'est pas encore activé »
et l'API répond `503` — comme pour Rocket.Chat et Jitsi.

Prérequis côté licences : une boîte **Exchange Online** par collaborateur, et **Teams** activé sur
sa licence pour créer des réunions Teams (sinon le Hub l'indique et n'enregistre rien).

## Utilisation

Chaque collaborateur ouvre *Mails Outlook* ou *Réunions Teams* et clique **Se connecter avec
Microsoft 365** (une fois). Il peut se déconnecter à tout moment depuis la même page.
Les participants d'une réunion du Hub sont invités sur leur **adresse Microsoft connectée** si
elle est connue, sinon sur leur e-mail du Hub : l'e-mail du Hub doit donc être l'adresse
professionnelle Microsoft de la personne.

## Architecture

```
Navigateur ──JWT Hub──► Django /api/v1/microsoft/* ──jeton Microsoft de l'utilisateur──► Microsoft Graph
                              │
                       MicrosoftAccount (jetons chiffrés)
```

| Élément | Détail |
|---|---|
| App `apps/microsoft` | `graph.py` (OAuth2 + client Graph, rafraîchissement automatique), `services.py` (courrier, agenda, réunions Teams), `views.py`, `crypto.py` |
| Modèle `MicrosoftAccount` | un par utilisateur : adresse, jetons d'accès/rafraîchissement **chiffrés** (Fernet, clé dérivée de `DJANGO_SECRET_KEY`) |
| Champs `Meeting.teams_join_url` / `teams_event_id` | lien Teams et évènement Outlook associés (migration `meetings/0002`) |
| Flux d'autorisation | code d'autorisation OAuth2 ; `state` signé + nonce en cookie `HttpOnly` pour lier le retour à votre navigateur |
| Permissions Graph | **déléguées uniquement** : le Hub n'accède qu'à la boîte et à l'agenda de la personne connectée, jamais à ceux des autres |

### API (`/api/v1/microsoft/`)

`status/` · `connect/` · `callback/` · `disconnect/` ·
`mail/folders/` · `mail/messages/?folder=&q=&skip=` · `mail/messages/{id}/` (GET, PATCH `is_read`, DELETE) ·
`mail/messages/{id}/reply/` · `mail/messages/{id}/attachments/{aid}/` · `mail/send/` ·
(`mail/send/` et `…/reply/` acceptent du JSON, ou du `multipart/form-data` avec des fichiers dans `attachments`) ·
`calendar/?start=&end=` (GET, POST) · `calendar/{id}/` (DELETE) ·
`meetings/{id}/teams/` (POST ajoute, DELETE retire — organisateur uniquement)

Erreurs : JSON `{"detail", "code"}` ; `409 not_connected` / `409 reconnect` (compte à
(re)connecter), `503 not_configured`, `429` (limitation Microsoft), `502` (Microsoft indisponible).

## Sécurité

- **Contenu des mails non fiable** : le HTML est affiché dans une iframe `sandbox` sans script ni
  accès au Hub, avec une CSP qui bloque tout contenu distant ; les images distantes (pixels
  espions) ne se chargent que sur clic.
- Jetons chiffrés au repos, jamais renvoyés au navigateur ni écrits dans les journaux.
  Changer `DJANGO_SECRET_KEY` les invalide : chacun doit simplement se reconnecter.
- Consentement révoqué / mot de passe changé / session expirée → le compte est délié
  automatiquement et l'utilisateur est invité à se reconnecter.
- Journal d'audit : connexion/déconnexion, envois, création d'évènements et de liens Teams —
  **sans** contenu ni adresses des messages.
- Identifiants Graph validés avant d'être placés dans une URL ; téléchargement de pièces
  jointes limité à 25 Mo et aux fichiers.

## Limites actuelles

- Pièces jointes à l'envoi : 10 fichiers maximum, 20 Mo par fichier, 25 Mo au total. En dessous de
  3 Mo un fichier est joint directement ; au-delà, il est envoyé par morceaux (session d'envoi Graph).
  Le message passe par un brouillon Outlook, supprimé automatiquement si l'envoi échoue.
- Pas de transfert de message ; les images incluses dans le corps (`cid:`) ne s'affichent pas.
- Dossiers : les six dossiers standard uniquement (pas les sous-dossiers personnalisés).
- Pas de notification de nouveau mail (la liste se rafraîchit à l'ouverture / au changement de dossier).
- Teams : réunions uniquement ; la messagerie Teams (chats, canaux) n'est pas intégrée.
- L'application mobile Flutter n'intègre pas encore ces écrans.
