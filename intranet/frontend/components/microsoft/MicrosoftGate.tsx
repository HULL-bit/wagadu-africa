"use client";

import { ReactNode, useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { MsStatus, oauthErrorMessage } from "@/lib/microsoft";
import { Icon } from "@/components/Icon";

interface Props {
  /** Page à rouvrir après le consentement Microsoft. */
  page: "outlook" | "teams";
  title: string;
  /** Rendu une fois le compte connecté. `reloadStatus` : à appeler si Microsoft demande de se reconnecter. */
  children: (ctx: { status: MsStatus; reloadStatus: () => void }) => ReactNode;
}

/**
 * Porte d'entrée commune Outlook / Teams : intégration non configurée → explication ;
 * compte non lié → bouton de connexion Microsoft ; compte lié → contenu de la page.
 */
export function MicrosoftGate({ page, title, children }: Props) {
  const [status, setStatus] = useState<MsStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const reloadStatus = useCallback(async () => {
    try {
      setStatus(await api<MsStatus>("/microsoft/status/"));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Erreur réseau");
    }
  }, []);

  // Retour du consentement Microsoft : ?ms_connected=1 ou ?ms_error=…
  useEffect(() => {
    const qs = new URLSearchParams(window.location.search);
    if (qs.has("ms_connected")) {
      setNotice({ kind: "ok", text: "Compte Microsoft 365 connecté." });
    } else if (qs.has("ms_error")) {
      const text = oauthErrorMessage(qs.get("ms_error"));
      if (text) setNotice({ kind: "error", text });
    }
    if (qs.has("ms_connected") || qs.has("ms_error")) {
      window.history.replaceState(null, "", window.location.pathname);
    }
    reloadStatus();
  }, [reloadStatus]);

  async function connect() {
    setBusy(true);
    try {
      const { url } = await api<{ url: string }>("/microsoft/connect/", {
        method: "POST",
        body: { next: page },
      });
      window.location.href = url;
    } catch (e) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : "Connexion impossible" });
      setBusy(false);
    }
  }

  async function disconnect() {
    if (!window.confirm("Déconnecter votre compte Microsoft 365 du Hub ? Vos mails et réunions Outlook ne sont pas supprimés.")) return;
    await api("/microsoft/disconnect/", { method: "POST", body: {} });
    setNotice(null);
    reloadStatus();
  }

  const banner = notice && (
    <p
      role={notice.kind === "error" ? "alert" : "status"}
      className={`rounded-xl px-4 py-2.5 text-sm ${
        notice.kind === "ok"
          ? "bg-green-100 text-green-800"
          : "bg-wagadu-terracotta/15 text-wagadu-terracotta"
      }`}
    >
      {notice.text}
    </p>
  );

  if (error) return <p className="text-sm text-wagadu-terracotta">{error}</p>;
  if (!status) return <p className="text-sm opacity-60">Chargement…</p>;

  if (!status.configured) {
    return (
      <div className="space-y-4 max-w-2xl">
        <h1 className="font-display text-2xl text-wagadu-brown">{title}</h1>
        <div className="card space-y-2">
          <p className="font-semibold text-wagadu-brown">Microsoft 365 n&apos;est pas encore activé sur le Hub</p>
          <p className="text-sm opacity-80">
            Un administrateur doit enregistrer l&apos;application du Hub dans Microsoft Entra ID
            et renseigner ses identifiants dans la configuration du serveur
            (voir <code className="font-mono text-xs">docs/microsoft365.md</code>).
            Une fois fait, vous pourrez connecter votre compte professionnel ici.
          </p>
        </div>
      </div>
    );
  }

  if (!status.connected) {
    return (
      <div className="space-y-4 max-w-2xl">
        <h1 className="font-display text-2xl text-wagadu-brown">{title}</h1>
        {banner}
        <div className="card space-y-3">
          <p className="font-semibold text-wagadu-brown">Connectez votre compte professionnel Microsoft 365</p>
          <p className="text-sm opacity-80">
            Vous retrouverez ici votre boîte Outlook et vos réunions Teams, sans quitter le Hub.
            Microsoft vous demandera de vous connecter puis d&apos;autoriser le Hub à&nbsp;:
          </p>
          <ul className="text-sm list-disc pl-5 space-y-0.5 opacity-80">
            <li>lire, classer et envoyer des e-mails en votre nom ;</li>
            <li>lire et créer des évènements et réunions Teams dans votre agenda.</li>
          </ul>
          <p className="text-xs opacity-60">
            L&apos;accès se limite à <strong>votre</strong> compte. Vous pouvez le retirer à tout moment.
          </p>
          <button className="btn-primary" onClick={connect} disabled={busy}>
            <Icon name="mail" className="w-4 h-4" /> {busy ? "Redirection…" : "Se connecter avec Microsoft 365"}
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <h1 className="font-display text-2xl text-wagadu-brown">{title}</h1>
        <p className="text-xs opacity-70 flex items-center gap-2">
          <span className="truncate max-w-[16rem]">{status.email}</span>
          <button className="underline hover:text-wagadu-terracotta" onClick={disconnect}>Déconnecter</button>
        </p>
      </div>
      {banner}
      {children({ status, reloadStatus })}
    </div>
  );
}
