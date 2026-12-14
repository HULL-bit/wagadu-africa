"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { parseEmails } from "@/lib/microsoft";

export type ComposeMode =
  | { kind: "new" }
  | { kind: "reply"; messageId: string; subject: string; to: string; all: boolean };

/** Fenêtre de rédaction : nouveau message ou réponse (Outlook ajoute lui-même la citation). */
export function MailCompose({ mode, onClose, onSent }: {
  mode: ComposeMode;
  onClose: () => void;
  onSent: () => void;
}) {
  const reply = mode.kind === "reply" ? mode : null;
  const [to, setTo] = useState("");
  const [cc, setCc] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [showCc, setShowCc] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      setBusy(true);
      if (reply) {
        if (!body.trim()) return setError("Écrivez votre réponse.");
        await api(`/microsoft/mail/messages/${encodeURIComponent(reply.messageId)}/reply/`, {
          method: "POST",
          body: { body, reply_all: reply.all },
        });
      } else {
        const t = parseEmails(to);
        const c = parseEmails(cc);
        const bad = [...t.invalid, ...c.invalid];
        if (bad.length) return setError(`Adresse(s) invalide(s) : ${bad.join(", ")}`);
        if (!t.valid.length) return setError("Indiquez au moins un destinataire.");
        if (!subject.trim() && !window.confirm("Envoyer ce message sans objet ?")) return;
        await api("/microsoft/mail/send/", {
          method: "POST",
          body: { to: t.valid, cc: c.valid, subject, body },
        });
      }
      onSent();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Envoi impossible");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-30 bg-black/40 grid place-items-center p-4" role="dialog" aria-modal="true">
      <form onSubmit={submit} className="card w-full max-w-2xl space-y-3 max-h-[92vh] overflow-y-auto">
        <div className="flex items-center justify-between">
          <h2 className="font-display text-xl text-wagadu-brown">
            {reply ? (reply.all ? "Répondre à tous" : "Répondre") : "Nouveau message"}
          </h2>
          <button type="button" className="text-2xl leading-none opacity-60 hover:opacity-100"
            onClick={onClose} aria-label="Fermer">×</button>
        </div>

        {reply ? (
          <p className="text-sm opacity-70">
            À : <strong>{reply.to}</strong>{reply.all && " et les autres destinataires"} · Objet : {reply.subject}
          </p>
        ) : (
          <>
            <div>
              <label className="label" htmlFor="mc-to">À</label>
              <input id="mc-to" className="input" value={to} onChange={(e) => setTo(e.target.value)}
                placeholder="prenom.nom@wagadu-africa.org, …" autoFocus />
              {!showCc && (
                <button type="button" className="text-xs underline mt-1" onClick={() => setShowCc(true)}>
                  Ajouter des destinataires en copie
                </button>
              )}
            </div>
            {showCc && (
              <div>
                <label className="label" htmlFor="mc-cc">Cc</label>
                <input id="mc-cc" className="input" value={cc} onChange={(e) => setCc(e.target.value)} />
              </div>
            )}
            <div>
              <label className="label" htmlFor="mc-subject">Objet</label>
              <input id="mc-subject" className="input" value={subject} maxLength={255}
                onChange={(e) => setSubject(e.target.value)} />
            </div>
          </>
        )}

        <div>
          <label className="label" htmlFor="mc-body">Message</label>
          <textarea id="mc-body" className="input min-h-[14rem]" value={body}
            onChange={(e) => setBody(e.target.value)} autoFocus={!!reply} />
        </div>

        {error && <p role="alert" className="text-sm text-wagadu-terracotta">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-ghost" onClick={onClose}>Annuler</button>
          <button className="btn-primary" disabled={busy}>{busy ? "Envoi…" : "Envoyer"}</button>
        </div>
      </form>
    </div>
  );
}
