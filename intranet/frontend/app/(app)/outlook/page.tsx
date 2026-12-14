"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/useApi";
import { humanSize } from "@/lib/documents";
import {
  MailDetail,
  MailFolder,
  MailSummary,
  downloadAttachment,
  MAIL_TABS,
  isReconnectError,
  messagePath,
} from "@/lib/microsoft";
import { Icon } from "@/components/Icon";
import { SectionTabs } from "@/components/SectionTabs";
import { MicrosoftGate } from "@/components/microsoft/MicrosoftGate";
import { MailBody } from "@/components/microsoft/MailBody";
import { ComposeMode, MailCompose } from "@/components/microsoft/MailCompose";

export default function OutlookPage() {
  return (
    <div className="space-y-4">
      <SectionTabs tabs={MAIL_TABS} />
      <MicrosoftGate page="outlook" title="Boîte mail Outlook">
        {({ reloadStatus }) => <Mailbox onReconnect={reloadStatus} />}
      </MicrosoftGate>
    </div>
  );
}

const when = (iso: string) => {
  const d = new Date(iso);
  const today = new Date().toDateString() === d.toDateString();
  return today
    ? d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" });
};

function Mailbox({ onReconnect }: { onReconnect: () => void }) {
  const folders = useApi<MailFolder[]>("/microsoft/mail/folders/");
  const [folder, setFolder] = useState("inbox");
  const [input, setInput] = useState("");
  const [search, setSearch] = useState("");
  const [items, setItems] = useState<MailSummary[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [compose, setCompose] = useState<ComposeMode | null>(null);
  const [sentNotice, setSentNotice] = useState(false);
  const latest = useRef(0); // ignore les réponses obsolètes si on change de dossier vite

  const fail = useCallback((e: unknown) => {
    if (isReconnectError(e)) onReconnect();
    else setError(e instanceof Error ? e.message : "Erreur réseau");
  }, [onReconnect]);

  const load = useCallback(async (skip: number) => {
    const ticket = ++latest.current;
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({ folder });
      if (search) qs.set("q", search);
      else if (skip) qs.set("skip", String(skip));
      const r = await api<{ results: MailSummary[]; has_more: boolean }>(`/microsoft/mail/messages/?${qs}`);
      if (ticket !== latest.current) return;
      setItems((prev) => (skip ? [...prev, ...r.results] : r.results));
      setHasMore(r.has_more);
    } catch (e) {
      if (ticket === latest.current) fail(e);
    } finally {
      if (ticket === latest.current) setLoading(false);
    }
  }, [folder, search, fail]);

  useEffect(() => {
    setSelectedId(null);
    setItems([]);
    load(0);
  }, [load]);

  const current = folders.data?.find((f) => f.key === folder);

  return (
    <>
      {sentNotice && (
        <p role="status" className="rounded-xl px-4 py-2.5 text-sm bg-green-100 text-green-800">Message envoyé.</p>
      )}
      <div className="grid md:grid-cols-[12rem_21rem_1fr] gap-4 md:h-[76vh]">
        {/* Dossiers */}
        <nav className="card !p-2 md:overflow-y-auto flex md:block gap-1 overflow-x-auto">
          <button className="btn-primary w-full mb-2 text-sm shrink-0"
            onClick={() => { setSentNotice(false); setCompose({ kind: "new" }); }}>
            <Icon name="pencil" className="w-4 h-4" /> Nouveau
          </button>
          {(folders.data ?? [{ key: "inbox", name: "Boîte de réception", unread: 0, total: 0 }]).map((f) => (
            <button key={f.key} onClick={() => { setSearch(""); setInput(""); setFolder(f.key); }}
              className={`flex items-center justify-between gap-2 w-full text-left rounded-xl px-2.5 py-2 text-sm shrink-0 ${
                f.key === folder ? "bg-wagadu-gold/25 font-semibold" : "hover:bg-wagadu-sand/40"
              }`}>
              <span className="truncate">{f.name}</span>
              {f.unread > 0 && <span className="badge bg-wagadu-terracotta text-white">{f.unread}</span>}
            </button>
          ))}
        </nav>

        {/* Liste */}
        <div className={`card !p-0 flex flex-col overflow-hidden min-h-[24rem] ${selectedId ? "hidden md:flex" : ""}`}>
          <form className="p-2 border-b border-wagadu-sand flex gap-1"
            onSubmit={(e) => { e.preventDefault(); setSearch(input.trim()); }}>
            <input className="input !py-1.5 text-sm" placeholder="Rechercher dans le dossier…" value={input}
              onChange={(e) => setInput(e.target.value)} aria-label="Rechercher" />
            <button className="btn-ghost !px-3 !py-1.5" aria-label="Lancer la recherche"><Icon name="search" className="w-4 h-4" /></button>
          </form>
          <div className="flex-1 overflow-y-auto">
            {error && <p role="alert" className="p-3 text-sm text-wagadu-terracotta">{error}</p>}
            {!loading && !error && items.length === 0 && (
              <p className="p-4 text-sm opacity-60">{search ? "Aucun résultat." : "Dossier vide."}</p>
            )}
            {items.map((m) => (
              <button key={m.id} onClick={() => setSelectedId(m.id)}
                className={`block w-full text-left px-3 py-2.5 border-b border-wagadu-sand/60 ${
                  m.id === selectedId ? "bg-wagadu-gold/20" : "hover:bg-wagadu-sand/30"
                }`}>
                <span className="flex items-baseline justify-between gap-2">
                  <span className={`truncate text-[15px] ${m.is_read ? "" : "font-bold text-wagadu-brown"}`}>
                    {m.from_name || "(expéditeur inconnu)"}
                  </span>
                  <span className="text-[11px] opacity-60 shrink-0">{when(m.received)}</span>
                </span>
                <span className={`block truncate text-sm ${m.is_read ? "opacity-80" : "font-semibold"}`}>
                  {m.has_attachments && "📎 "}{m.subject}
                </span>
                <span className="block truncate text-xs opacity-60">{m.preview}</span>
              </button>
            ))}
            {loading && <p className="p-3 text-sm opacity-60">Chargement…</p>}
            {hasMore && !loading && (
              <button className="btn-ghost w-[calc(100%-1rem)] m-2 text-sm" onClick={() => load(items.length)}>
                Charger plus
              </button>
            )}
          </div>
          {current && !search && (
            <p className="px-3 py-1.5 text-[11px] opacity-50 border-t border-wagadu-sand">
              {current.total} message(s)
            </p>
          )}
        </div>

        {/* Lecture */}
        <div className={`card !p-0 overflow-hidden min-h-[24rem] ${selectedId ? "" : "hidden md:block"}`}>
          {selectedId ? (
            <Reader
              key={selectedId}
              id={selectedId}
              onBack={() => setSelectedId(null)}
              onError={fail}
              onRead={() => {
                setItems((prev) => prev.map((m) => (m.id === selectedId ? { ...m, is_read: true } : m)));
                folders.reload();
              }}
              onReply={setCompose}
              onDeleted={() => {
                setItems((prev) => prev.filter((m) => m.id !== selectedId));
                setSelectedId(null);
                folders.reload();
              }}
            />
          ) : (
            <p className="text-sm opacity-60 p-6">Sélectionnez un message.</p>
          )}
        </div>
      </div>

      {compose && (
        <MailCompose
          mode={compose}
          onClose={() => setCompose(null)}
          onSent={() => {
            setCompose(null);
            setSentNotice(true);
            folders.reload();
          }}
        />
      )}
    </>
  );
}

function Reader({ id, onBack, onError, onRead, onReply, onDeleted }: {
  id: string;
  onBack: () => void;
  onError: (e: unknown) => void;
  onRead: () => void;
  onReply: (m: ComposeMode) => void;
  onDeleted: () => void;
}) {
  const { data: m, error, loading } = useApi<MailDetail>(messagePath(id));
  const [images, setImages] = useState(false);
  const [dlError, setDlError] = useState<string | null>(null);

  // Marque comme lu à l'ouverture (une seule fois).
  const marked = useRef(false);
  useEffect(() => {
    if (m && m.id === id && !m.is_read && !marked.current) {
      marked.current = true;
      api(messagePath(id), { method: "PATCH", body: { is_read: true } })
        .then(onRead)
        .catch(onError);
    }
  }, [m, id, onRead, onError]);

  if (error) return <p role="alert" className="p-4 text-sm text-wagadu-terracotta">{error}</p>;
  if (loading || !m || m.id !== id) return <p className="p-4 text-sm opacity-60">Chargement…</p>;

  const files = m.attachments.filter((a) => !a.is_inline);
  const people = (list: { name: string; email: string }[]) =>
    list.map((p) => (p.name && p.name !== p.email ? `${p.name} <${p.email}>` : p.email)).join(", ");

  async function remove() {
    if (!window.confirm("Placer ce message dans les éléments supprimés ?")) return;
    try {
      await api(messagePath(id), { method: "DELETE" });
      onDeleted();
    } catch (e) {
      onError(e);
    }
  }

  async function download(a: MailDetail["attachments"][number]) {
    setDlError(null);
    try {
      await downloadAttachment(id, a);
    } catch (e) {
      setDlError(e instanceof Error ? e.message : "Téléchargement impossible");
    }
  }

  const reply = (all: boolean) =>
    onReply({ kind: "reply", messageId: id, subject: m.subject, to: m.from_name || m.from_email, all });

  return (
    <div className="flex flex-col h-full md:max-h-[76vh] overflow-y-auto">
      <div className="p-4 border-b border-wagadu-sand space-y-2">
        <button className="md:hidden text-sm underline" onClick={onBack}>← Retour à la liste</button>
        <h2 className="font-display text-xl text-wagadu-brown break-words">{m.subject}</h2>
        <p className="text-sm">
          <strong>{m.from_name}</strong> <span className="opacity-60">&lt;{m.from_email}&gt;</span>
        </p>
        <p className="text-xs opacity-70">
          À : {people(m.to) || "—"}{m.cc.length > 0 && <> · Cc : {people(m.cc)}</>}
          {" · "}{new Date(m.received).toLocaleString("fr-FR")}
        </p>
        <div className="flex flex-wrap gap-2 pt-1">
          <button className="btn-primary !px-3 !py-1.5 text-sm" onClick={() => reply(false)}>Répondre</button>
          {(m.to.length + m.cc.length > 1) && (
            <button className="btn-ghost !px-3 !py-1.5 text-sm" onClick={() => reply(true)}>Répondre à tous</button>
          )}
          <button className="btn-ghost !px-3 !py-1.5 text-sm" onClick={remove}>Supprimer</button>
          {m.web_link && (
            <a className="btn-ghost !px-3 !py-1.5 text-sm" href={m.web_link} target="_blank" rel="noopener noreferrer">
              Ouvrir dans Outlook
            </a>
          )}
        </div>
      </div>

      {files.length > 0 && (
        <div className="px-4 py-2 border-b border-wagadu-sand flex flex-wrap gap-2 items-center">
          {files.map((a) => (
            <button key={a.id} className="badge bg-wagadu-sand hover:bg-wagadu-gold/40 gap-1"
              onClick={() => download(a)} title="Télécharger">
              📎 {a.name} <span className="opacity-60 font-normal">{humanSize(a.size)}</span>
            </button>
          ))}
          {dlError && <span role="alert" className="text-xs text-wagadu-terracotta">{dlError}</span>}
        </div>
      )}

      {m.body_type === "html" && !images && (
        <div className="px-4 py-1.5 bg-wagadu-sand/40 text-xs flex items-center gap-2">
          Les images distantes sont masquées pour protéger votre vie privée.
          <button className="underline" onClick={() => setImages(true)}>Afficher les images</button>
        </div>
      )}
      <div className="p-2 flex-1">
        <MailBody body={m.body} type={m.body_type} showImages={images} />
      </div>
    </div>
  );
}
