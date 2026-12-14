import { describe, expect, it } from "vitest";
import { MAX_FILE_BYTES, MAX_FILES, MAX_TOTAL_BYTES, messagePath, oauthErrorMessage, parseEmails, validateAttachments } from "../microsoft";

describe("parseEmails()", () => {
  it("accepte virgules, points-virgules, espaces et retours à la ligne", () => {
    const r = parseEmails("a@ong.org, b@ong.org;c@ong.org\nd@ong.org e@ong.org");
    expect(r.valid).toEqual(["a@ong.org", "b@ong.org", "c@ong.org", "d@ong.org", "e@ong.org"]);
    expect(r.invalid).toEqual([]);
  });

  it("dédoublonne sans tenir compte de la casse", () => {
    expect(parseEmails("A@ong.org, a@ONG.org").valid).toEqual(["A@ong.org"]);
  });

  it("sépare les adresses invalides pour les signaler", () => {
    const r = parseEmails("ok@ong.org, pas-un-email, x@y");
    expect(r.valid).toEqual(["ok@ong.org"]);
    expect(r.invalid).toEqual(["pas-un-email", "x@y"]);
  });

  it("renvoie des listes vides pour une saisie vide", () => {
    expect(parseEmails("  , ; \n")).toEqual({ valid: [], invalid: [] });
  });
});

describe("oauthErrorMessage()", () => {
  it("ne dit rien sans erreur", () => {
    expect(oauthErrorMessage(null)).toBeNull();
    expect(oauthErrorMessage("")).toBeNull();
  });

  it("distingue refus, session invalide et échec générique", () => {
    expect(oauthErrorMessage("denied")).toMatch(/annulée/);
    expect(oauthErrorMessage("state")).toMatch(/expiré/);
    expect(oauthErrorMessage("n-importe-quoi")).toMatch(/échoué/);
  });
});

describe("messagePath()", () => {
  it("encode les identifiants Graph (=, +, /)", () => {
    expect(messagePath("AAMk=+/x")).toBe("/microsoft/mail/messages/AAMk%3D%2B%2Fx/");
  });
});

describe("validateAttachments()", () => {
  const f = (name: string, size: number) => ({ name, size });

  it("accepte une liste vide ou raisonnable", () => {
    expect(validateAttachments([])).toBeNull();
    expect(validateAttachments([f("a.pdf", 1000), f("b.docx", 5_000_000)])).toBeNull();
  });

  it("refuse un fichier vide ou trop gros, en nommant le fichier", () => {
    expect(validateAttachments([f("vide.txt", 0)])).toMatch(/vide\.txt.*vide/);
    expect(validateAttachments([f("scan.pdf", MAX_FILE_BYTES + 1)])).toMatch(/scan\.pdf.*dépasse/);
  });

  it("refuse trop de fichiers", () => {
    const many = Array.from({ length: MAX_FILES + 1 }, (_, i) => f(`f${i}`, 10));
    expect(validateAttachments(many)).toMatch(/maximum/);
  });

  it("refuse un total trop volumineux même si chaque fichier passe", () => {
    const each = Math.floor(MAX_TOTAL_BYTES / 2) + 1;
    expect(validateAttachments([f("a", each), f("b", each)])).toMatch(/au total/);
  });
});
