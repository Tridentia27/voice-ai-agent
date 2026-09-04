import { useEffect, useState } from "react";
import { Stethoscope } from "lucide-react";
import { api } from "../api";
import { C } from "../theme";
import { Btn, Card, CardHead, Pill, Toggle } from "../components/primitives";

function BookingRules() {
  const [types, setTypes] = useState([]);

  useEffect(() => {
    api.listAppointmentTypes().then(setTypes);
  }, []);

  const toggle = async (code, current) => {
    setTypes((ts) => ts.map((t) => (t.code === code ? { ...t, agent_may_book: current ? 0 : 1 } : t)));
    await api.setAppointmentTypeBookable(code, !current);
  };

  const enabledCount = types.filter((t) => t.agent_may_book).length;

  return (
    <Card>
      <CardHead
        title="What the agent is allowed to book"
        sub="Mapped to the practice's appointment types. Disabled types are structurally excluded from the agent's tools — not just prompt-discouraged."
        right={<Pill>{enabledCount} of {types.length} enabled</Pill>}
      />
      <div className="overflow-x-auto">
        <table className="w-full text-sm" style={{ minWidth: 640 }}>
          <thead>
            <tr style={{ background: C.mintPale }}>
              {["Agent books", "Code", "Appointment type", "Minutes", "Provider", "Urgent slot"].map((h) => (
                <th
                  key={h}
                  className="px-5 py-2.5 text-left text-xs font-semibold uppercase tracking-wide"
                  style={{ color: C.muted }}
                >
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {types.map((t) => (
              <tr key={t.code} style={{ borderTop: `1px solid ${C.line}` }}>
                <td className="px-5 py-3">
                  <Toggle on={!!t.agent_may_book} onChange={() => toggle(t.code, t.agent_may_book)} />
                </td>
                <td className="px-5 py-3 tabular-nums" style={{ color: C.muted }}>
                  {t.code}
                </td>
                <td className="px-5 py-3 font-medium" style={{ color: C.text }}>
                  {t.name}
                </td>
                <td className="px-5 py-3 tabular-nums">{t.minutes}</td>
                <td className="px-5 py-3" style={{ color: C.muted }}>
                  {t.provider_class}
                </td>
                <td className="px-5 py-3">{!!t.is_urgent_slot && <Pill tone="warn">Reserved</Pill>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div
        className="px-5 py-3 text-sm flex items-center gap-2"
        style={{ background: C.mint, borderTop: `1px solid ${C.line}`, color: C.inkSoft }}
      >
        <Stethoscope size={15} />
        Anything switched off is still answered and handed to the transcript — it just is not booked
        automatically. Takes effect on the next call, no restart needed.
      </div>
    </Card>
  );
}

function PromptEditor() {
  const [configs, setConfigs] = useState([]);
  const [drafts, setDrafts] = useState({});
  const [saving, setSaving] = useState(null);

  const load = () =>
    api.listAgentConfigs().then((rows) => {
      setConfigs(rows);
      setDrafts(Object.fromEntries(rows.map((r) => [r.role, r.instructions])));
    });

  useEffect(() => {
    load();
  }, []);

  const publish = async (role) => {
    setSaving(role);
    await api.publishAgentConfig(role, drafts[role]);
    await load();
    setSaving(null);
  };

  const ROLE_LABEL = { front_desk: "Front Desk agent", scheduler: "Scheduler agent" };

  return (
    <div className="space-y-4">
      {configs.map((c) => {
        const dirty = drafts[c.role] !== c.instructions;
        return (
          <Card key={c.role}>
            <CardHead
              title={ROLE_LABEL[c.role] || c.role}
              sub={`Version ${c.version} · published ${new Date(c.published_at).toLocaleString()}`}
              right={
                <Btn primary={dirty} disabled={!dirty || saving === c.role} onClick={() => publish(c.role)}>
                  {saving === c.role ? "Publishing…" : "Publish changes"}
                </Btn>
              }
            />
            <div className="p-5">
              <textarea
                className="w-full text-sm p-3 rounded-lg font-mono"
                rows={16}
                style={{ border: `1px solid ${C.line}`, color: C.text }}
                value={drafts[c.role] ?? ""}
                onChange={(e) => setDrafts((d) => ({ ...d, [c.role]: e.target.value }))}
              />
              <p className="text-xs mt-2" style={{ color: C.muted }}>
                This is the system prompt the {ROLE_LABEL[c.role] || c.role} loads at the start of every
                new call. Publishing takes effect on the next call — no restart needed.
              </p>
            </div>
          </Card>
        );
      })}
    </div>
  );
}

export default function Agents() {
  const [tab, setTab] = useState("booking");
  const tabs = [
    ["booking", "Booking rules"],
    ["prompts", "Prompts"],
  ];
  return (
    <div className="space-y-4">
      <div className="flex gap-1 overflow-x-auto">
        {tabs.map(([k, l]) => (
          <button
            key={k}
            onClick={() => setTab(k)}
            className="text-sm px-3 py-2 rounded-lg whitespace-nowrap font-medium"
            style={{ background: tab === k ? C.mint : "transparent", color: tab === k ? C.ink : C.muted }}
          >
            {l}
          </button>
        ))}
      </div>
      {tab === "booking" && <BookingRules />}
      {tab === "prompts" && <PromptEditor />}
    </div>
  );
}
