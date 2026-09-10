import { useEffect, useState } from "react";
import { Calendar, CalendarCheck, ChevronDown, ChevronUp, Info, Plus, Trash2 } from "lucide-react";
import { api } from "../api";
import { C } from "../theme";
import { formatCallerTime, formatPracticeLocal } from "../time";
import { Btn, Callout, Card, CardHead, Pill } from "../components/primitives";

const CREDENTIALS = ["DDS", "RDH"];
const CREDENTIAL_LABEL = { DDS: "DDS — Dentist", RDH: "RDH — Hygienist" };

// Appointment/block start & end times are practice-local business hours (never converted); when
// something was actually booked (created_at) is a real server-clock event, shown in caller time.
const fmtSlot = (iso) => (iso ? formatPracticeLocal(iso) : "—");
const fmtBookedAt = (iso) => (iso ? formatCallerTime(iso) : "—");

// <input type="datetime-local"> wants "YYYY-MM-DDTHH:mm" in local time, no timezone suffix —
// toISOString() would convert to UTC and shift the displayed time, so build it from local parts.
const toLocalInputValue = (d) => {
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

function RecentBookings({ providerId }) {
  const [appointments, setAppointments] = useState(null);

  useEffect(() => {
    api.listProviderAppointments(providerId).then(setAppointments);
  }, [providerId]);

  if (appointments === null) return <div className="text-xs" style={{ color: C.muted }}>Loading…</div>;
  if (appointments.length === 0)
    return (
      <div className="text-xs italic" style={{ color: C.muted }}>
        No appointments booked yet.
      </div>
    );

  return (
    <div className="space-y-1.5">
      {appointments.map((a) => (
        <div key={a.id} className="flex flex-wrap items-center gap-x-2 text-xs">
          <span className="font-medium" style={{ color: C.ink }}>
            {a.first_name} {a.last_name}
          </span>
          <span style={{ color: C.muted }}>· {a.appt_type_name}</span>
          <span style={{ color: C.muted }}>· {fmtSlot(a.start_at)}</span>
          {a.status !== "scheduled" && <Pill tone={a.status === "cancelled" ? "bad" : "neutral"}>{a.status}</Pill>}
          <span className="ml-auto" style={{ color: C.muted }}>
            booked {fmtBookedAt(a.created_at)}
          </span>
        </div>
      ))}
    </div>
  );
}

function AvailabilityBlocks({ providerId }) {
  const [blocks, setBlocks] = useState(null);
  const [adding, setAdding] = useState(false);
  const [kind, setKind] = useState("unavailable");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [reason, setReason] = useState("");

  const load = () => api.listProviderBlocks(providerId).then(setBlocks);
  useEffect(load, [providerId]);

  const submit = async () => {
    if (!start || !end) return;
    await api.createProviderBlock(providerId, {
      kind,
      start_at: start,
      end_at: end,
      reason: reason.trim(),
    });
    setStart("");
    setEnd("");
    setReason("");
    setAdding(false);
    load();
  };

  const remove = async (blockId) => {
    await api.deleteProviderBlock(providerId, blockId);
    load();
  };

  if (blocks === null) return <div className="text-xs" style={{ color: C.muted }}>Loading…</div>;

  return (
    <div className="space-y-2">
      {blocks.length === 0 && !adding && (
        <div className="text-xs italic" style={{ color: C.muted }}>
          Using the default Mon–Fri, 8am–5pm schedule. Add a block below to open up extra time (like
          a Saturday) or close off time the calendar shouldn't offer (like a lunch break).
        </div>
      )}
      {blocks.map((b) => (
        <div key={b.id} className="flex flex-wrap items-center gap-2 text-xs">
          <Pill tone={b.kind === "unavailable" ? "bad" : "good"}>
            {b.kind === "unavailable" ? "Blocked" : "Open"}
          </Pill>
          <span style={{ color: C.ink }}>
            {fmtSlot(b.start_at)} – {fmtSlot(b.end_at)}
          </span>
          {b.reason && <span style={{ color: C.muted }}>· {b.reason}</span>}
          <button onClick={() => remove(b.id)} className="ml-auto p-1 rounded" style={{ color: C.rust }} title="Remove">
            <Trash2 size={13} />
          </button>
        </div>
      ))}
      {adding ? (
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <select
            value={kind}
            onChange={(e) => setKind(e.target.value)}
            className="text-xs px-2 py-1.5 rounded-lg"
            style={{ border: `1px solid ${C.line}` }}
          >
            <option value="unavailable">Block this time</option>
            <option value="available">Open extra time</option>
          </select>
          <input
            type="datetime-local"
            value={start}
            onChange={(e) => setStart(e.target.value)}
            className="text-xs px-2 py-1.5 rounded-lg"
            style={{ border: `1px solid ${C.line}` }}
          />
          <span style={{ color: C.muted }}>to</span>
          <input
            type="datetime-local"
            value={end}
            onChange={(e) => setEnd(e.target.value)}
            className="text-xs px-2 py-1.5 rounded-lg"
            style={{ border: `1px solid ${C.line}` }}
          />
          <input
            placeholder="Reason (optional)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            className="text-xs px-2 py-1.5 rounded-lg flex-1 min-w-[120px]"
            style={{ border: `1px solid ${C.line}` }}
          />
          <Btn small primary onClick={submit} disabled={!start || !end}>
            Save
          </Btn>
          <Btn small onClick={() => setAdding(false)}>
            Cancel
          </Btn>
        </div>
      ) : (
        <Btn
          small
          icon={Plus}
          onClick={() => {
            const now = new Date();
            setStart(toLocalInputValue(now));
            setEnd(toLocalInputValue(new Date(now.getTime() + 60 * 60 * 1000)));
            setAdding(true);
          }}
        >
          Add override
        </Btn>
      )}
    </div>
  );
}

const PENDING_STATUS_TONE = {
  pending: "warn",
  confirmed: "good",
  declined: "bad",
  slot_taken: "bad",
  expired: "muted",
};

function PendingApprovals({ providerId }) {
  const [requests, setRequests] = useState(null);

  const load = () => api.listPendingRequests(providerId).then(setRequests);
  useEffect(load, [providerId]);

  const dismiss = async (requestId) => {
    await api.dismissPendingRequest(providerId, requestId);
    load();
  };

  if (requests === null) return <div className="text-xs" style={{ color: C.muted }}>Loading…</div>;
  if (requests.length === 0)
    return (
      <div className="text-xs italic" style={{ color: C.muted }}>
        No SMS approval requests yet — these appear for appointment types this provider must
        personally confirm (see Booking rules).
      </div>
    );

  return (
    <div className="space-y-1.5">
      {requests.map((r) => (
        <div key={r.id} className="flex flex-wrap items-center gap-x-2 text-xs">
          <span className="font-medium" style={{ color: C.ink }}>
            {r.first_name} {r.last_name}
          </span>
          <span style={{ color: C.muted }}>· {r.appt_type_name}</span>
          <span style={{ color: C.muted }}>· {fmtSlot(r.slot_id.split("|")[1])}</span>
          <Pill tone={PENDING_STATUS_TONE[r.status] || "neutral"}>{r.status}</Pill>
          <span className="font-mono" style={{ color: C.muted }}>
            code {r.short_code}
          </span>
          {r.status === "pending" && (
            <button
              onClick={() => dismiss(r.id)}
              className="ml-auto p-1 rounded"
              style={{ color: C.rust }}
              title="Dismiss this request without confirming or declining it"
            >
              <Trash2 size={13} />
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

function ProviderDetails({ providerId }) {
  return (
    <div className="grid gap-4 sm:grid-cols-3 mt-3 pt-3" style={{ borderTop: `1px dashed ${C.line}` }}>
      <div>
        <div className="text-xs font-semibold uppercase tracking-wide mb-2" style={{ color: C.muted }}>
          Recent bookings
        </div>
        <RecentBookings providerId={providerId} />
      </div>
      <div>
        <div className="text-xs font-semibold uppercase tracking-wide mb-2" style={{ color: C.muted }}>
          Availability overrides
        </div>
        <AvailabilityBlocks providerId={providerId} />
      </div>
      <div>
        <div className="text-xs font-semibold uppercase tracking-wide mb-2" style={{ color: C.muted }}>
          SMS approval requests
        </div>
        <PendingApprovals providerId={providerId} />
      </div>
    </div>
  );
}

function AddProviderForm({ onAdded }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [credential, setCredential] = useState("DDS");
  const [specialization, setSpecialization] = useState("");
  const [email, setEmail] = useState("");
  const [mobilePhone, setMobilePhone] = useState("");
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    if (!name.trim()) return;
    setSaving(true);
    await api.createProvider({
      name: name.trim(),
      credential,
      specialization: specialization.trim(),
      email: email.trim(),
      mobile_phone: mobilePhone.trim(),
    });
    setName("");
    setSpecialization("");
    setEmail("");
    setMobilePhone("");
    setSaving(false);
    setOpen(false);
    onAdded();
  };

  if (!open) {
    return (
      <div className="px-5 py-3">
        <Btn small icon={Plus} onClick={() => setOpen(true)}>
          Add provider
        </Btn>
      </div>
    );
  }

  return (
    <div className="px-5 py-4 space-y-3" style={{ background: C.mintPale }}>
      <div className="flex flex-wrap gap-3">
        <input
          placeholder="Full name (e.g. Dr. Patel)"
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="text-sm px-3 py-2 rounded-lg flex-1 min-w-[160px]"
          style={{ border: `1px solid ${C.line}` }}
        />
        <select
          value={credential}
          onChange={(e) => setCredential(e.target.value)}
          className="text-sm px-3 py-2 rounded-lg"
          style={{ border: `1px solid ${C.line}` }}
        >
          {CREDENTIALS.map((c) => (
            <option key={c} value={c}>
              {CREDENTIAL_LABEL[c]}
            </option>
          ))}
        </select>
        <input
          placeholder="Specialization (e.g. Orthodontics)"
          value={specialization}
          onChange={(e) => setSpecialization(e.target.value)}
          className="text-sm px-3 py-2 rounded-lg flex-1 min-w-[160px]"
          style={{ border: `1px solid ${C.line}` }}
        />
        <input
          type="email"
          placeholder="Email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className="text-sm px-3 py-2 rounded-lg flex-1 min-w-[160px]"
          style={{ border: `1px solid ${C.line}` }}
        />
        <input
          type="tel"
          placeholder="Mobile phone, e.g. +15551234567"
          value={mobilePhone}
          onChange={(e) => setMobilePhone(e.target.value)}
          className="text-sm px-3 py-2 rounded-lg flex-1 min-w-[160px]"
          style={{ border: `1px solid ${C.line}` }}
        />
      </div>
      <div className="flex gap-2">
        <Btn small primary onClick={submit} disabled={!name.trim() || saving}>
          {saving ? "Adding…" : "Add"}
        </Btn>
        <Btn small onClick={() => setOpen(false)}>
          Cancel
        </Btn>
      </div>
    </div>
  );
}

export default function Providers() {
  const [providers, setProviders] = useState([]);
  const [apptTypes, setApptTypes] = useState([]);
  const [drafts, setDrafts] = useState({});
  const [banner, setBanner] = useState(null);
  const [expanded, setExpanded] = useState(() => new Set());

  const load = () => {
    api.listProviders().then((rows) => {
      setProviders(rows);
      setDrafts(
        Object.fromEntries(
          rows.map((r) => [
            r.id,
            {
              name: r.name,
              specialization: r.specialization || "",
              email: r.email || "",
              mobile_phone: r.mobile_phone || "",
            },
          ])
        )
      );
    });
    api.listAppointmentTypes().then(setApptTypes);
  };

  // What a provider can actually be booked for by the agent: appointment types whose required
  // credential matches theirs, and that the agent is allowed to book at all (agent_may_book).
  // This is the exact rule compute_slots uses — shown here so it's never a silent surprise like
  // "no slots" for a provider whose credential just doesn't match the appointment type.
  const bookableFor = (provider) =>
    apptTypes.filter((t) => t.provider_class === provider.credential && t.agent_may_book);

  useEffect(() => {
    load();
    // The OAuth callback redirects back here with a query param — surface it, then clean the URL.
    const params = new URLSearchParams(window.location.search);
    if (params.get("calendar_connected")) {
      setBanner({ tone: "good", text: "Calendar connected." });
      load();
    } else if (params.get("calendar_error")) {
      setBanner({ tone: "bad", text: `Calendar connection failed: ${params.get("calendar_error")}` });
    }
    if (params.toString()) window.history.replaceState({}, "", window.location.pathname);
  }, []);

  const isDirty = (p) => {
    const d = drafts[p.id];
    return (
      d &&
      (d.name !== p.name ||
        d.specialization !== (p.specialization || "") ||
        d.email !== (p.email || "") ||
        d.mobile_phone !== (p.mobile_phone || ""))
    );
  };

  const save = async (p) => {
    const d = drafts[p.id];
    await api.updateProvider(p.id, { name: d.name, specialization: d.specialization, mobile_phone: d.mobile_phone });
    if (d.email !== (p.email || "")) await api.setProviderEmail(p.id, d.email);
    await load();
  };

  const remove = async (id) => {
    await api.deleteProvider(id);
    await load();
  };

  const disconnect = async (id) => {
    await api.disconnectProviderCalendar(id);
    await load();
  };

  const toggleExpanded = (id) => {
    setExpanded((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  return (
    <div className="space-y-4">
      <Callout tone="amber" icon={Info}>
        Each dentist connects their own Google Calendar once. When the voice agent books an
        appointment with them, it adds the event directly to their calendar — separate from the
        mock-PMS appointment record. The agent also uses each provider's specialization to route
        callers to the right specialist during a call. A provider's credential (DDS/RDH) also
        determines which appointment types they're eligible for at all — see "Books" below each
        provider — an open calendar doesn't help if no appointment type requires their credential.
        For appointment types marked "not agent-bookable" in Booking rules, the agent texts the
        provider's mobile number for approval instead of booking directly — add a mobile phone
        below so those requests have somewhere to go.
      </Callout>
      {banner && (
        <div
          className="px-4 py-2.5 rounded-lg text-sm"
          style={{
            background: banner.tone === "good" ? C.okBg : C.rustSoft,
            color: banner.tone === "good" ? C.okFg : C.rust,
          }}
        >
          {banner.text}
        </div>
      )}
      <Card>
        <CardHead title="Providers" sub="Dentists and hygienists the agent can book with" />
        <AddProviderForm onAdded={load} />
        <div>
          {providers.map((p) => {
            const d = drafts[p.id] || { name: "", specialization: "", email: "", mobile_phone: "" };
            const bookable = bookableFor(p);
            return (
              <div key={p.id} className="px-5 py-4" style={{ borderTop: `1px solid ${C.line}` }}>
              <div className="flex flex-wrap items-center gap-3">
                <input
                  value={d.name}
                  onChange={(e) => setDrafts((s) => ({ ...s, [p.id]: { ...s[p.id], name: e.target.value } }))}
                  className="text-sm px-3 py-2 rounded-lg font-medium"
                  style={{ border: `1px solid ${C.line}`, width: 150, color: C.text }}
                />
                <span className="text-xs px-2 py-1 rounded" style={{ background: C.mint, color: C.inkSoft }}>
                  {p.credential}
                </span>
                <input
                  placeholder="Specialization"
                  value={d.specialization}
                  onChange={(e) =>
                    setDrafts((s) => ({ ...s, [p.id]: { ...s[p.id], specialization: e.target.value } }))
                  }
                  className="text-sm px-3 py-2 rounded-lg"
                  style={{ border: `1px solid ${C.line}`, width: 170 }}
                />
                <input
                  type="email"
                  placeholder="dentist@example.com"
                  value={d.email}
                  onChange={(e) => setDrafts((s) => ({ ...s, [p.id]: { ...s[p.id], email: e.target.value } }))}
                  className="text-sm px-3 py-2 rounded-lg flex-1 min-w-[180px]"
                  style={{ border: `1px solid ${C.line}` }}
                />
                <input
                  type="tel"
                  placeholder="+15551234567"
                  value={d.mobile_phone}
                  onChange={(e) => setDrafts((s) => ({ ...s, [p.id]: { ...s[p.id], mobile_phone: e.target.value } }))}
                  className="text-sm px-3 py-2 rounded-lg"
                  style={{ border: `1px solid ${C.line}`, width: 150 }}
                  title="Mobile phone — where SMS appointment approval requests are sent"
                />
                <Btn small onClick={() => save(p)} disabled={!isDirty(p)}>
                  Save
                </Btn>
                {p.calendar_connected ? (
                  <div className="flex items-center gap-2">
                    <span className="flex items-center gap-1.5 text-xs font-semibold" style={{ color: C.okFg }}>
                      <CalendarCheck size={14} /> Connected
                    </span>
                    <Btn small onClick={() => disconnect(p.id)}>
                      Disconnect
                    </Btn>
                  </div>
                ) : (
                  <a
                    href={p.email ? api.connectProviderCalendarUrl(p.id) : undefined}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <Btn small icon={Calendar} disabled={!p.email}>
                      Connect Calendar
                    </Btn>
                  </a>
                )}
                <button
                  onClick={() => remove(p.id)}
                  className="p-1.5 rounded-lg"
                  style={{ color: C.rust }}
                  title="Remove provider"
                >
                  <Trash2 size={15} />
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 mt-2.5 pl-1">
                <span className="text-xs" style={{ color: C.muted }}>
                  Books:
                </span>
                {bookable.length === 0 ? (
                  <span className="text-xs italic" style={{ color: C.muted }}>
                    nothing — no bookable appointment type requires {p.credential}
                  </span>
                ) : (
                  bookable.map((t) => (
                    <Pill key={t.code} tone="neutral">
                      {t.name}
                    </Pill>
                  ))
                )}
                <button
                  onClick={() => toggleExpanded(p.id)}
                  className="ml-auto flex items-center gap-1 text-xs font-semibold"
                  style={{ color: C.inkSoft }}
                >
                  Schedule & availability
                  {expanded.has(p.id) ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
                </button>
              </div>
              {expanded.has(p.id) && <ProviderDetails providerId={p.id} />}
              </div>
            );
          })}
        </div>
      </Card>
    </div>
  );
}
