"use client";

import { useRef, useState } from "react";
import { api } from "@/lib/api";
import { humanSize } from "@/lib/documents";
import { MAX_FILES, parseEmails, validateAttachments } from "@/lib/microsoft";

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
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const picker = useRef<HTMLInputElement>(null);

  function addFiles(list: FileList | null) {
    if (!list) return;
    const known = new Set(files.map((f) => `${f.name}:${f.size}`));
    const next = [...files, ...Array.from(list).filter((f) => !known.has(`${f.name}:${f.size}`))];
    setError(validateAttachments(next));
    setFiles(next);
    if (picker.current) picker.current.value = ""; // permet de rechoisir le même fichier
  }

  function removeFile(index: number) {
    const next = files.filter((_, i) => i !== index);
    setError(validateAttachments(next));
    setFiles(next);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const fileError = validateAttachments(files);
    if (fileError) return setError(fileError);
    try {
      setBusy(true);
      if (reply) {
        if (!body.trim()) return setError("Écrivez votre réponse.");
        const path = `/microsoft/mail/messages/${encodeURIComponent(reply.messageId)}/reply/`;
        if (files.length) {
          const fd = new FormData();
          fd.append("body", body);
          fd.append("reply_all", String(reply.all));
          files.forEach((f) => fd.append("attachments", f));
          await api(path, { method: "POST", body: fd });
        } else {
          await api(path, { method: "POST", body: { body, reply_all: reply.all } });
        }
      } else {
        const t = parseEmails(to);
        const c = parseEmails(cc);
        const bad = [...t.invalid, ...c.invalid];
        if (bad.length) return setError(`Adresse(s) invalide(s) : ${bad.join(", ")}`);
        if (!t.valid.length) return setError("Indiquez au moins un destinataire.");
        if (!subject.trim() && !window.confirm("Envoyer ce message sans objet ?")) return;
        if (files.length) {
          const fd = new FormData();
          t.valid.forEach((a) => fd.append("to", a));
          c.valid.forEach((a) => fd.append("cc", a));
          fd.append("subject", subject);
          fd.append("body", body);
          files.forEach((f) => fd.append("attachments", f));
          await api("/microsoft/mail/send/", { method: "POST", body: fd });
        } else {
          await api("/microsoft/mail/send/", {
            method: "POST",
            body: { to: t.valid, cc: c.valid, subject, body },
          });
        }
      }
      onSent();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Envoi impossible");
    } finally {
      setBusy(false);
    }
  }

  const total = files.reduce((n, f) => n + f.size, 0);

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
          <textarea id="mc-body" className="input min-h-[12rem]" value={body}
            onChange={(e) => setBody(e.target.value)} autoFocus={!!reply} />
        </div>

        {/* Pièces jointes */}
        <div className="space-y-2">
          <input ref={picker} type="file" multiple className="hidden" onChange={(e) => addFiles(e.target.files)} />
          <button type="button" className="btn-ghost !px-3 !py-1.5 text-sm"
            onClick={() => picker.current?.click()} disabled={files.length >= MAX_FILES}>
            📎 Joindre des fichiers
          </button>
          {files.length > 0 && (
            <ul className="space-y-1">
              {files.map((f, i) => (
                <li key={`${f.name}:${f.size}`}
                  className="flex items-center justify-between gap-2 rounded-lg bg-wagadu-sand/40 px-3 py-1.5 text-sm">
                  <span className="truncate">{f.name} <span className="opacity-60">· {humanSize(f.size)}</span></span>
                  <button type="button" className="text-lg leading-none opacity-60 hover:opacity-100"
                    onClick={() => removeFile(i)} aria-label={`Retirer ${f.name}`}>×</button>
                </li>
              ))}
              <li className="text-xs opacity-60">{files.length} fichier(s) · {humanSize(total)}</li>
            </ul>
          )}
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
