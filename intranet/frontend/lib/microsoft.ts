import type { Tab } from "@/components/SectionTabs";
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

/** Onglets : Outlook et Teams sont regroupés avec le courrier / les réunions du Hub. */
export const MAIL_TABS: Tab[] = [
  { href: "/mail", label: "Registre du courrier", perm: "mail.view" },
  { href: "/outlook", label: "Boîte Outlook" },
];
export const MEETING_TABS: Tab[] = [
  { href: "/meetings", label: "Réunions du Hub" },
  { href: "/teams", label: "Réunions Teams" },
];

// Mêmes limites que le serveur (apps/microsoft/services.py).
export const MAX_FILES = 10;
export const MAX_FILE_BYTES = 20 * 1024 * 1024;
export const MAX_TOTAL_BYTES = 25 * 1024 * 1024;

const mo = (n: number) => `${Math.round(n / 1024 / 1024)} Mo`;

/** Vérifie les pièces jointes avant l'envoi ; renvoie un message d'erreur ou null. */
export function validateAttachments(files: { name: string; size: number }[]): string | null {
  if (files.length > MAX_FILES) return `${MAX_FILES} pièces jointes maximum.`;
  let total = 0;
  for (const f of files) {
    if (f.size === 0) return `« ${f.name} » est vide.`;
    if (f.size > MAX_FILE_BYTES) return `« ${f.name} » dépasse ${mo(MAX_FILE_BYTES)}.`;
    total += f.size;
  }
  if (total > MAX_TOTAL_BYTES) return `Pièces jointes trop volumineuses (${mo(MAX_TOTAL_BYTES)} au total maximum).`;
  return null;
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
