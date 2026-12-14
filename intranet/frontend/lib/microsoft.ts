import { ApiError, tokenStore } from "./api";

const BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "/api/v1";

export interface MsStatus {
  configured: boolean;
  connected: boolean;
  email?: string;
  name?: string;
  connected_at?: string;
}

export interface Person {
  name: string;
  email: string;
}

export interface MailFolder {
  key: string;
  name: string;
  unread: number;
  total: number;
}

export interface MailSummary {
  id: string;
  subject: string;
  from_name: string;
  from_email: string;
  received: string;
  is_read: boolean;
  has_attachments: boolean;
  preview: string;
}

export interface MailAttachment {
  id: string;
  name: string;
  size: number;
  content_type: string;
  is_inline: boolean;
}

export interface MailDetail extends MailSummary {
  to: Person[];
  cc: Person[];
  body: string;
  body_type: "html" | "text";
  web_link: string;
  attachments: MailAttachment[];
}

export interface CalendarItem {
  id: string;
  subject: string;
  start: string;
  end: string;
  is_all_day: boolean;
  location: string;
  is_teams: boolean;
  join_url: string;
  organizer_name: string;
  organizer_email: string;
  is_organizer: boolean;
  attendee_count: number;
  web_link: string;
}

const EMAIL_RE = /^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+$/;

/** Découpe une saisie libre (virgules, points-virgules, espaces, retours à la ligne). */
export function parseEmails(raw: string): { valid: string[]; invalid: string[] } {
  const seen = new Set<string>();
  const valid: string[] = [];
  const invalid: string[] = [];
  for (const part of raw.split(/[\s,;]+/)) {
    const token = part.trim();
    if (!token) continue;
    const key = token.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    (EMAIL_RE.test(token) ? valid : invalid).push(token);
  }
  return { valid, invalid };
}

/** Message d'erreur de retour OAuth (`?ms_error=`) lisible par l'utilisateur. */
export function oauthErrorMessage(code: string | null): string | null {
  switch (code) {
    case null:
    case "":
      return null;
    case "denied":
      return "Connexion annulée : vous n'avez pas autorisé l'accès à Microsoft 365.";
    case "state":
      return "La connexion a expiré ou provient d'un autre navigateur. Réessayez.";
    default:
      return "La connexion à Microsoft 365 a échoué. Réessayez ou contactez l'administrateur.";
  }
}

/** Télécharge une pièce jointe (route protégée par jeton → passage par un blob). */
export async function downloadAttachment(messageId: string, att: MailAttachment) {
  const res = await fetch(
    `${BASE}/microsoft/mail/messages/${encodeURIComponent(messageId)}/attachments/${encodeURIComponent(att.id)}/`,
    { headers: { Authorization: `Bearer ${tokenStore.access}` } },
  );
  if (!res.ok) {
    let detail = "Pièce jointe indisponible";
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* corps non JSON */
    }
    throw new Error(detail);
  }
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = att.name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

/** Le compte Microsoft n'est plus lié (session révoquée / expirée) : il faut se reconnecter. */
export function isReconnectError(e: unknown): boolean {
  if (!(e instanceof ApiError)) return false;
  const code = (e.data as { code?: string } | null)?.code;
  return code === "reconnect" || code === "not_connected";
}

/** Chemin d'API pour un message (identifiant Graph : doit être encodé). */
export const messagePath = (id: string) => `/microsoft/mail/messages/${encodeURIComponent(id)}/`;
