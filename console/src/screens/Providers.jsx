import { useEffect, useState } from "react";
import { Calendar, CalendarCheck, Info, Plus, Trash2 } from "lucide-react";
import { api } from "../api";
import { C } from "../theme";
import { Btn, Callout, Card, CardHead } from "../components/primitives";

const CREDENTIALS = ["DDS", "RDH"];
const CREDENTIAL_LABEL = { DDS: "DDS — Dentist", RDH: "RDH — Hygienist" };

function AddProviderForm({ onAdded }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [credential, setCredential] = useState("DDS");
  const [specialization, setSpecialization] = useState("");
  const [email, setEmail] = useState("");
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    if (!name.trim()) return;
    setSaving(true);
    await api.createProvider({ name: name.trim(), credential, specialization: specialization.trim(), email: email.trim() });
    setName("");
    setSpecialization("");
    setEmail("");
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
  const [drafts, setDrafts] = useState({});
  const [banner, setBanner] = useState(null);

  const load = () =>
    api.listProviders().then((rows) => {
      setProviders(rows);
      setDrafts(Object.fromEntries(rows.map((r) => [r.id, { name: r.name, specialization: r.specialization || "", email: r.email || "" }])));
    });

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
    return d && (d.name !== p.name || d.specialization !== (p.specialization || "") || d.email !== (p.email || ""));
  };

  const save = async (p) => {
    const d = drafts[p.id];
    await api.updateProvider(p.id, { name: d.name, specialization: d.specialization });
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

  return (
    <div className="space-y-4">
      <Callout tone="amber" icon={Info}>
        Each dentist connects their own Google Calendar once. When the voice agent books an
        appointment with them, it adds the event directly to their calendar — separate from the
        mock-PMS appointment record. The agent also uses each provider's specialization to route
        callers to the right specialist during a call.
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
            const d = drafts[p.id] || { name: "", specialization: "", email: "" };
            return (
              <div
                key={p.id}
                className="px-5 py-4 flex flex-wrap items-center gap-3"
                style={{ borderTop: `1px solid ${C.line}` }}
              >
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
                  <a href={p.email ? api.connectProviderCalendarUrl(p.id) : undefined}>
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
            );
          })}
        </div>
      </Card>
    </div>
  );
}
