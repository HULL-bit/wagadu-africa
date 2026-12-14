"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { CalendarItem, MEETING_TABS, isReconnectError, parseEmails } from "@/lib/microsoft";
import { Icon } from "@/components/Icon";
import { SectionTabs } from "@/components/SectionTabs";
import { MicrosoftGate } from "@/components/microsoft/MicrosoftGate";

export default function TeamsPage() {
  return (
    <div className="space-y-4">
      <SectionTabs tabs={MEETING_TABS} />
      <MicrosoftGate page="teams" title="Réunions Teams">
        {({ reloadStatus }) => <Meetings onReconnect={reloadStatus} />}
      </MicrosoftGate>
    </div>
  );
}

const DURATIONS = [15, 30, 45, 60, 90, 120];
const RANGE_DAYS = 14;

const dayLabel = (iso: string) =>
  new Date(iso).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
const hour = (iso: string) =>
  new Date(iso).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });

/** Valeur initiale du champ datetime-local : prochaine heure pleine, en heure locale. */
function nextHourLocal(): string {
  const d = new Date();
  d.setHours(d.getHours() + 1, 0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:00`;
}

function Meetings({ onReconnect }: { onReconnect: () => void }) {
  const [events, setEvents] = useState<CalendarItem[] | null>(null);
  const [onlyTeams, setOnlyTeams] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<CalendarItem | null>(null);
  const [showForm, setShowForm] = useState(false);

  const fail = useCallback((e: unknown) => {
    if (isReconnectError(e)) onReconnect();
    else setError(e instanceof Error ? e.message : "Erreur réseau");
  }, [onReconnect]);

  const load = useCallback(async () => {
    setError(null);
    const start = new Date();
    start.setHours(0, 0, 0, 0);
    const end = new Date(start.getTime() + RANGE_DAYS * 86_400_000);
    try {
      const qs = new URLSearchParams({ start: start.toISOString(), end: end.toISOString() });
      setEvents(await api<CalendarItem[]>(`/microsoft/calendar/?${qs}`));
    } catch (e) {
      fail(e);
      setEvents([]);
    }
  }, [fail]);

  useEffect(() => {
    load();
  }, [load]);

  const byDay = useMemo(() => {
    const groups = new Map<string, CalendarItem[]>();
    for (const ev of events ?? []) {
      if (onlyTeams && !ev.is_teams) continue;
      const key = new Date(ev.start).toDateString(); // regroupe par jour local
      groups.set(key, [...(groups.get(key) ?? []), ev]);
    }
    return [...groups.values()];
  }, [events, onlyTeams]);

  async function cancel(ev: CalendarItem) {
    if (!window.confirm(`Annuler « ${ev.subject} » ? Les participants seront prévenus par Outlook.`)) return;
    try {
      await api(`/microsoft/calendar/${encodeURIComponent(ev.id)}/`, { method: "DELETE" });
      load();
    } catch (e) {
      fail(e);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={onlyTeams} onChange={(e) => setOnlyTeams(e.target.checked)} />
          Uniquement les réunions Teams
        </label>
        <button className="btn-primary" onClick={() => { setCreated(null); setShowForm((v) => !v); }}>
          <Icon name="video" className="w-4 h-4" /> {showForm ? "Fermer" : "Nouvelle réunion Teams"}
        </button>
      </div>

      {created && (
        <div role="status" className="rounded-xl px-4 py-3 text-sm bg-green-100 text-green-800 space-y-1">
          <p>Réunion « {created.subject} » créée. Les invitations partent depuis Outlook.</p>
          {created.join_url && (
            <a className="underline font-semibold" href={created.join_url} target="_blank" rel="noopener noreferrer">
              Ouvrir le lien Teams
            </a>
          )}
        </div>
      )}

      {showForm && (
        <NewMeeting
          onCancel={() => setShowForm(false)}
          onError={fail}
          onCreated={(ev) => { setShowForm(false); setCreated(ev); load(); }}
        />
      )}

      {error && <p role="alert" className="text-sm text-wagadu-terracotta">{error}</p>}
      {events === null && <p className="text-sm opacity-60">Chargement…</p>}
      {events !== null && byDay.length === 0 && !error && (
        <div className="card text-sm opacity-70">
          Aucune {onlyTeams ? "réunion Teams" : "réunion"} dans les {RANGE_DAYS} prochains jours.
        </div>
      )}

      {byDay.map((day) => (
        <section key={day[0].id} className="card">
          <p className="label capitalize">{dayLabel(day[0].start)}</p>
          <ul className="divide-y divide-wagadu-sand">
            {day.map((ev) => (
              <li key={ev.id} className="py-2.5 flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <p className="font-medium text-wagadu-brown break-words">{ev.subject}</p>
                  <p className="text-xs opacity-70">
                    {ev.is_all_day ? "Toute la journée" : `${hour(ev.start)} – ${hour(ev.end)}`}
                    {ev.location && ` · ${ev.location}`}
                    {ev.attendee_count > 0 && ` · ${ev.attendee_count} invité(s)`}
                    {!ev.is_organizer && ev.organizer_name && ` · par ${ev.organizer_name}`}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  {ev.is_teams && (
                    <a className="btn-primary !px-3 !py-1.5 text-sm" href={ev.join_url}
                      target="_blank" rel="noopener noreferrer">Rejoindre dans Teams</a>
                  )}
                  {ev.web_link && (
                    <a className="btn-ghost !px-3 !py-1.5 text-sm" href={ev.web_link}
                      target="_blank" rel="noopener noreferrer">Outlook</a>
                  )}
                  {ev.is_organizer && (
                    <button className="btn-ghost !px-3 !py-1.5 text-sm" onClick={() => cancel(ev)}>Annuler</button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

function NewMeeting({ onCancel, onCreated, onError }: {
  onCancel: () => void;
  onCreated: (ev: CalendarItem) => void;
  onError: (e: unknown) => void;
}) {
  const [subject, setSubject] = useState("");
  const [start, setStart] = useState(nextHourLocal);
  const [minutes, setMinutes] = useState(60);
  const [attendees, setAttendees] = useState("");
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const emails = parseEmails(attendees);
    if (emails.invalid.length) return setError(`Adresse(s) invalide(s) : ${emails.invalid.join(", ")}`);
    const from = new Date(start);
    if (Number.isNaN(from.getTime())) return setError("Date de début invalide.");
    setBusy(true);
    try {
      const ev = await api<CalendarItem>("/microsoft/calendar/", {
        method: "POST",
        body: {
          subject,
          body,
          start: from.toISOString(),
          end: new Date(from.getTime() + minutes * 60_000).toISOString(),
          attendees: emails.valid,
          teams: true,
        },
      });
      onCreated(ev);
    } catch (err) {
      if (isReconnectError(err)) onError(err);
      else setError(err instanceof Error ? err.message : "Création impossible");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="card space-y-3 max-w-2xl">
      <div>
        <label className="label" htmlFor="tm-subject">Titre</label>
        <input id="tm-subject" className="input" required maxLength={255} value={subject}
          onChange={(e) => setSubject(e.target.value)} autoFocus />
      </div>
      <div className="grid sm:grid-cols-2 gap-3">
        <div>
          <label className="label" htmlFor="tm-start">Début</label>
          <input id="tm-start" type="datetime-local" className="input" required value={start}
            onChange={(e) => setStart(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="tm-duration">Durée</label>
          <select id="tm-duration" className="input" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
            {DURATIONS.map((d) => (
              <option key={d} value={d}>{d >= 60 ? `${d / 60} h${d % 60 ? ` ${d % 60}` : ""}` : `${d} min`}</option>
            ))}
          </select>
        </div>
      </div>
      <div>
        <label className="label" htmlFor="tm-attendees">Participants (adresses e-mail)</label>
        <textarea id="tm-attendees" className="input min-h-[4.5rem]" value={attendees}
          onChange={(e) => setAttendees(e.target.value)}
          placeholder="awa@wagadu-africa.org, partenaire@exemple.org" />
        <p className="text-xs opacity-60 mt-1">Les invités externes reçoivent le lien Teams par e-mail.</p>
      </div>
      <div>
        <label className="label" htmlFor="tm-body">Description (facultatif)</label>
        <textarea id="tm-body" className="input min-h-[4.5rem]" value={body} onChange={(e) => setBody(e.target.value)} />
      </div>
      {error && <p role="alert" className="text-sm text-wagadu-terracotta">{error}</p>}
      <div className="flex gap-2">
        <button className="btn-primary" disabled={busy}>{busy ? "Création…" : "Créer la réunion"}</button>
        <button type="button" className="btn-ghost" onClick={onCancel}>Annuler</button>
      </div>
    </form>
  );
}
