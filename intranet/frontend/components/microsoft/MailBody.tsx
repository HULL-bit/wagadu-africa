"use client";

import { useMemo } from "react";

/**
 * Affiche le corps d'un e-mail reçu.
 *
 * Le HTML d'un mail est une entrée non fiable : il est isolé dans une iframe
 * `sandbox` (sans `allow-scripts` ni `allow-same-origin` → aucun script, aucun accès
 * au Hub, aux jetons ou aux cookies) avec une politique CSP qui bloque tout contenu
 * distant. Les images distantes (pixels espions) ne se chargent que sur demande.
 */
export function MailBody({ body, type, showImages }: {
  body: string;
  type: "html" | "text";
  showImages: boolean;
}) {
  const srcDoc = useMemo(() => {
    const images = showImages ? "img-src data: https: http:" : "img-src data:";
    return `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; ${images}; style-src 'unsafe-inline'; font-src data:; form-action 'none'; base-uri 'none'">
<base target="_blank">
<style>
  body{font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;margin:12px;color:#222;overflow-wrap:anywhere}
  img{max-width:100%;height:auto} table{max-width:100%} pre{white-space:pre-wrap}
  blockquote{margin:8px 0;padding-left:10px;border-left:3px solid #ddd;color:#555}
</style></head><body>${body}</body></html>`;
  }, [body, showImages]);

  if (type === "text") {
    return <div className="whitespace-pre-wrap break-words text-[15px] p-3">{body}</div>;
  }
  return (
    <iframe
      title="Contenu du message"
      sandbox="allow-popups allow-popups-to-escape-sandbox"
      referrerPolicy="no-referrer"
      srcDoc={srcDoc}
      className="w-full h-[55vh] bg-white rounded-lg border border-wagadu-sand"
    />
  );
}
