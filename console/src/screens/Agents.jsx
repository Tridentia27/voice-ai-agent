import { useEffect, useState } from "react";
import { ArrowRight, Plus, Sparkles, Stethoscope, Trash2, Webhook } from "lucide-react";
import { api } from "../api";
import { C } from "../theme";
import { formatCallerTime } from "../time";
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
              sub={`Version ${c.version} · published ${formatCallerTime(c.published_at)}`}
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

const AUTH_LABEL = { none: "No auth", basic: "Basic auth", bearer: "Bearer token" };

function NewSkillForm({ onCreated, onCancel }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [webhookUrl, setWebhookUrl] = useState("");
  const [authType, setAuthType] = useState("none");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [token, setToken] = useState("");
  const [params, setParams] = useState([{ name: "", description: "", required: true }]);
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);

  const updateParam = (i, field, val) =>
    setParams((ps) => ps.map((p, idx) => (idx === i ? { ...p, [field]: val } : p)));

  const submit = async () => {
    setError(null);
    if (!name.trim() || !description.trim() || !webhookUrl.trim()) return;
    setSaving(true);
    try {
      await api.createCustomSkill({
        name: name.trim(),
        description: description.trim(),
        webhook_url: webhookUrl.trim(),
        auth_type: authType,
        auth_username: username.trim(),
        auth_password: password,
        auth_token: token,
        params: params.filter((p) => p.name.trim()).map((p) => ({ ...p, name: p.name.trim() })),
      });
      onCreated();
    } catch (e) {
      setError(e.message || "Failed to create skill");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="px-5 py-4 space-y-3" style={{ background: C.mintPale }}>
      <div className="flex flex-wrap gap-3">
        <input
          placeholder="Skill name, e.g. check_lab_status"
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="text-sm px-3 py-2 rounded-lg flex-1 min-w-[160px] font-mono"
          style={{ border: `1px solid ${C.line}` }}
        />
        <input
          placeholder="Webhook URL"
          value={webhookUrl}
          onChange={(e) => setWebhookUrl(e.target.value)}
          className="text-sm px-3 py-2 rounded-lg flex-1 min-w-[200px]"
          style={{ border: `1px solid ${C.line}` }}
        />
      </div>
      <textarea
        placeholder="Description — this is what tells the agent when to use it"
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        rows={2}
        className="w-full text-sm px-3 py-2 rounded-lg"
        style={{ border: `1px solid ${C.line}` }}
      />
      <div className="flex flex-wrap items-center gap-3">
        <select
          value={authType}
          onChange={(e) => setAuthType(e.target.value)}
          className="text-sm px-3 py-2 rounded-lg"
          style={{ border: `1px solid ${C.line}` }}
        >
          {Object.entries(AUTH_LABEL).map(([k, l]) => (
            <option key={k} value={k}>
              {l}
            </option>
          ))}
        </select>
        {authType === "basic" && (
          <>
            <input
              placeholder="Username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="text-sm px-3 py-2 rounded-lg"
              style={{ border: `1px solid ${C.line}` }}
            />
            <input
              type="password"
              placeholder="Password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="text-sm px-3 py-2 rounded-lg"
              style={{ border: `1px solid ${C.line}` }}
            />
          </>
        )}
        {authType === "bearer" && (
          <input
            type="password"
            placeholder="Bearer token"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            className="text-sm px-3 py-2 rounded-lg flex-1 min-w-[160px]"
            style={{ border: `1px solid ${C.line}` }}
          />
        )}
      </div>
      <div>
        <div className="text-xs font-semibold uppercase tracking-wide mb-1.5" style={{ color: C.muted }}>
          Parameters the agent fills in
        </div>
        <div className="space-y-1.5">
          {params.map((p, i) => (
            <div key={i} className="flex flex-wrap items-center gap-2">
              <input
                placeholder="param name"
                value={p.name}
                onChange={(e) => updateParam(i, "name", e.target.value)}
                className="text-sm px-2 py-1.5 rounded-lg font-mono"
                style={{ border: `1px solid ${C.line}`, width: 140 }}
              />
              <input
                placeholder="description"
                value={p.description}
                onChange={(e) => updateParam(i, "description", e.target.value)}
                className="text-sm px-2 py-1.5 rounded-lg flex-1 min-w-[140px]"
                style={{ border: `1px solid ${C.line}` }}
              />
              <label className="flex items-center gap-1 text-xs" style={{ color: C.muted }}>
                <input type="checkbox" checked={p.required} onChange={(e) => updateParam(i, "required", e.target.checked)} />
                required
              </label>
              <button onClick={() => setParams((ps) => ps.filter((_, idx) => idx !== i))} style={{ color: C.rust }}>
                <Trash2 size={13} />
              </button>
            </div>
          ))}
        </div>
        <button
          onClick={() => setParams((ps) => [...ps, { name: "", description: "", required: true }])}
          className="text-xs font-semibold mt-1.5 flex items-center gap-1"
          style={{ color: C.inkSoft }}
        >
          <Plus size={12} /> Add parameter
        </button>
      </div>
      {error && (
        <div className="text-sm" style={{ color: C.rust }}>
          {error}
        </div>
      )}
      <div className="flex gap-2">
        <Btn small primary onClick={submit} disabled={!name.trim() || !description.trim() || !webhookUrl.trim() || saving}>
          {saving ? "Creating…" : "Create skill"}
        </Btn>
        <Btn small onClick={onCancel}>
          Cancel
        </Btn>
      </div>
    </div>
  );
}

function CustomSkillsManager({ skills, onChange }) {
  const [adding, setAdding] = useState(false);

  const remove = async (id) => {
    await api.deleteCustomSkill(id);
    onChange();
  };

  return (
    <Card>
      <CardHead
        title="Custom skills"
        sub="Webhook-backed tools any agent can be given — the server POSTs the agent's arguments to your URL and speaks back the response."
        right={<Pill>{skills.length}</Pill>}
      />
      {skills.length > 0 && (
        <div>
          {skills.map((s) => (
            <div
              key={s.id}
              className="px-5 py-3 flex flex-wrap items-center gap-3"
              style={{ borderTop: `1px solid ${C.line}` }}
            >
              <Webhook size={14} style={{ color: C.muted }} />
              <code className="text-sm font-semibold" style={{ color: C.text }}>
                {s.name}
              </code>
              <span className="text-sm flex-1 min-w-[160px]" style={{ color: C.muted }}>
                {s.description}
              </span>
              <Pill tone={s.auth_type === "none" ? "neutral" : "warn"}>{AUTH_LABEL[s.auth_type]}</Pill>
              <button onClick={() => remove(s.id)} className="p-1 rounded" style={{ color: C.rust }} title="Delete skill">
                <Trash2 size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
      {adding ? (
        <NewSkillForm
          onCreated={() => {
            setAdding(false);
            onChange();
          }}
          onCancel={() => setAdding(false)}
        />
      ) : (
        <div className="px-5 py-3">
          <Btn small icon={Plus} onClick={() => setAdding(true)}>
            New skill
          </Btn>
        </div>
      )}
    </Card>
  );
}

function NewAgentForm({ onCreated, onCancel }) {
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [instructions, setInstructions] = useState("");
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    setError(null);
    if (!id.trim() || !name.trim() || !instructions.trim()) return;
    setSaving(true);
    try {
      await api.createCustomAgent({
        id: id.trim(),
        name: name.trim(),
        description: description.trim(),
        instructions: instructions.trim(),
      });
      onCreated();
    } catch (e) {
      setError(e.message || "Failed to create agent");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="px-5 py-4 space-y-3" style={{ background: C.mintPale }}>
      <div className="flex flex-wrap gap-3">
        <input
          placeholder="id, e.g. lab_liaison"
          value={id}
          onChange={(e) => setId(e.target.value)}
          className="text-sm px-3 py-2 rounded-lg font-mono"
          style={{ border: `1px solid ${C.line}`, width: 180 }}
        />
        <input
          placeholder="Display name, e.g. Lab Liaison agent"
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="text-sm px-3 py-2 rounded-lg flex-1 min-w-[160px]"
          style={{ border: `1px solid ${C.line}` }}
        />
      </div>
      <input
        placeholder="Short description (shown in Agent Studio)"
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        className="w-full text-sm px-3 py-2 rounded-lg"
        style={{ border: `1px solid ${C.line}` }}
      />
      <textarea
        placeholder="System prompt / instructions for this agent"
        value={instructions}
        onChange={(e) => setInstructions(e.target.value)}
        rows={5}
        className="w-full text-sm px-3 py-2 rounded-lg font-mono"
        style={{ border: `1px solid ${C.line}` }}
      />
      {error && (
        <div className="text-sm" style={{ color: C.rust }}>
          {error}
        </div>
      )}
      <div className="flex gap-2">
        <Btn small primary onClick={submit} disabled={!id.trim() || !name.trim() || !instructions.trim() || saving}>
          {saving ? "Creating…" : "Create agent"}
        </Btn>
        <Btn small onClick={onCancel}>
          Cancel
        </Btn>
      </div>
    </div>
  );
}

function CustomAgentsManager({ customAgents, onChange }) {
  const [adding, setAdding] = useState(false);

  const remove = async (id) => {
    await api.deleteCustomAgent(id);
    onChange();
  };

  return (
    <Card>
      <CardHead
        title="Custom agents"
        sub="New agents made of a prompt plus whichever custom skills and handoffs you wire up below."
        right={<Pill>{customAgents.length}</Pill>}
      />
      {customAgents.length > 0 && (
        <div>
          {customAgents.map((a) => (
            <div
              key={a.id}
              className="px-5 py-3 flex flex-wrap items-center gap-3"
              style={{ borderTop: `1px solid ${C.line}` }}
            >
              <span className="text-sm font-semibold" style={{ color: C.text }}>
                {a.name}
              </span>
              <code className="text-xs" style={{ color: C.muted }}>
                {a.id}
              </code>
              <span className="text-sm flex-1 min-w-[160px]" style={{ color: C.muted }}>
                {a.description}
              </span>
              <button onClick={() => remove(a.id)} className="p-1 rounded" style={{ color: C.rust }} title="Delete agent">
                <Trash2 size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
      {adding ? (
        <NewAgentForm
          onCreated={() => {
            setAdding(false);
            onChange();
          }}
          onCancel={() => setAdding(false)}
        />
      ) : (
        <div className="px-5 py-3">
          <Btn small icon={Plus} onClick={() => setAdding(true)}>
            New agent
          </Btn>
        </div>
      )}
    </Card>
  );
}

function AddSkillControl({ agent, allSkills, onChange }) {
  const linkedIds = new Set(agent.skills.filter((s) => s.custom).map((s) => s.skill_id));
  const available = allSkills.filter((s) => !linkedIds.has(s.id));
  const [selected, setSelected] = useState("");

  if (available.length === 0) return null;

  const link = async () => {
    if (!selected) return;
    await api.linkSkill(agent.id, Number(selected));
    setSelected("");
    onChange();
  };

  return (
    <div className="flex items-center gap-2 mt-2">
      <select
        value={selected}
        onChange={(e) => setSelected(e.target.value)}
        className="text-xs px-2 py-1.5 rounded-lg flex-1"
        style={{ border: `1px solid ${C.line}` }}
      >
        <option value="">Give this agent a custom skill…</option>
        {available.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </select>
      <Btn small onClick={link} disabled={!selected}>
        Add
      </Btn>
    </div>
  );
}

function AddHandoffControl({ agent, allAgents, onChange }) {
  const linkedTo = new Set(agent.handoffs.map((h) => h.to));
  const available = allAgents.filter((a) => a.id !== agent.id && !linkedTo.has(a.id));
  const [target, setTarget] = useState("");
  const [condition, setCondition] = useState("");

  if (available.length === 0) return null;

  const link = async () => {
    if (!target || !condition.trim()) return;
    await api.linkHandoff(agent.id, target, condition.trim());
    setTarget("");
    setCondition("");
    onChange();
  };

  return (
    <div className="flex flex-wrap items-center gap-2 mt-2">
      <select
        value={target}
        onChange={(e) => setTarget(e.target.value)}
        className="text-xs px-2 py-1.5 rounded-lg"
        style={{ border: `1px solid ${C.line}` }}
      >
        <option value="">Hand off to…</option>
        {available.map((a) => (
          <option key={a.id} value={a.id}>
            {a.name}
          </option>
        ))}
      </select>
      <input
        placeholder="When should this happen?"
        value={condition}
        onChange={(e) => setCondition(e.target.value)}
        className="text-xs px-2 py-1.5 rounded-lg flex-1 min-w-[140px]"
        style={{ border: `1px solid ${C.line}` }}
      />
      <Btn small onClick={link} disabled={!target || !condition.trim()}>
        Add
      </Btn>
    </div>
  );
}

function AgentCard({ agent, byId, allSkills, allAgents, onChange }) {
  const unlinkHandoff = async (toId) => {
    await api.unlinkHandoff(agent.id, toId);
    onChange();
  };
  const unlinkSkill = async (skillId) => {
    await api.unlinkSkill(agent.id, skillId);
    onChange();
  };

  return (
    <Card>
      <CardHead
        title={agent.name}
        sub={agent.description}
        right={
          <div className="flex items-center gap-1.5">
            {agent.entry_point && <Pill tone="good">Entry point</Pill>}
            {agent.custom && <Pill tone="warn">Custom</Pill>}
          </div>
        }
      />
      <div className="px-5 py-3" style={{ borderBottom: `1px solid ${C.line}` }}>
        <div className="text-xs font-semibold uppercase tracking-wide mb-2" style={{ color: C.muted }}>
          Hands off to
        </div>
        {agent.handoffs.length === 0 && (
          <div className="text-sm italic" style={{ color: C.muted }}>
            No handoffs yet.
          </div>
        )}
        <div className="space-y-1.5">
          {agent.handoffs.map((h, i) => (
            <div key={i} className="flex items-start gap-2 text-sm">
              <ArrowRight size={15} className="mt-0.5 shrink-0" style={{ color: C.teal }} />
              <div className="flex-1">
                <span className="font-medium" style={{ color: C.text }}>
                  {byId[h.to]?.name || h.to}
                </span>{" "}
                <span style={{ color: C.muted }}>
                  via <code className="text-xs">{h.via}</code> — {h.condition}
                </span>
              </div>
              {h.custom && (
                <button onClick={() => unlinkHandoff(h.to)} style={{ color: C.rust }} title="Remove handoff">
                  <Trash2 size={13} />
                </button>
              )}
            </div>
          ))}
        </div>
        <AddHandoffControl agent={agent} allAgents={allAgents} onChange={onChange} />
      </div>
      <div className="p-5">
        <div className="text-xs font-semibold uppercase tracking-wide mb-2" style={{ color: C.muted }}>
          Skills ({agent.skills.length})
        </div>
        {agent.skills.length === 0 ? (
          <div className="text-sm italic" style={{ color: C.muted }}>
            No tools yet.
          </div>
        ) : (
          <div className="space-y-2.5">
            {agent.skills.map((s) => (
              <div key={s.name} className="flex items-start gap-2">
                <div className="flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <code className="text-xs font-semibold px-1.5 py-0.5 rounded" style={{ background: C.mint, color: C.inkSoft }}>
                      {s.name}
                    </code>
                    {s.skill_group && (
                      <span className="flex items-center gap-1 text-xs font-medium" style={{ color: C.amberInk }}>
                        <Sparkles size={12} /> {s.skill_group}
                      </span>
                    )}
                    {s.custom && (
                      <span className="flex items-center gap-1 text-xs font-medium" style={{ color: C.inkSoft }}>
                        <Webhook size={12} /> webhook
                      </span>
                    )}
                  </div>
                  <p className="text-sm mt-0.5" style={{ color: C.muted }}>
                    {s.description}
                  </p>
                  {s.detail && (
                    <p className="text-xs mt-0.5 italic" style={{ color: C.muted }}>
                      {s.detail}
                    </p>
                  )}
                </div>
                {s.custom && (
                  <button onClick={() => unlinkSkill(s.skill_id)} style={{ color: C.rust }} title="Remove skill from this agent">
                    <Trash2 size={13} />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
        <AddSkillControl agent={agent} allSkills={allSkills} onChange={onChange} />
      </div>
    </Card>
  );
}

function AgentStudio() {
  const [agents, setAgents] = useState(null);
  const [customSkills, setCustomSkills] = useState([]);
  const [customAgents, setCustomAgents] = useState([]);

  const load = () => {
    api.getAgentCatalog().then(setAgents);
    api.listCustomSkills().then(setCustomSkills);
    api.listCustomAgents().then(setCustomAgents);
  };

  useEffect(load, []);

  if (agents === null) return <div className="text-sm" style={{ color: C.muted }}>Loading…</div>;

  const byId = Object.fromEntries(agents.map((a) => [a.id, a]));

  return (
    <div className="space-y-4">
      <div
        className="px-5 py-3 rounded-xl text-sm"
        style={{ background: C.mintPale, border: `1px solid ${C.line}`, color: C.inkSoft }}
      >
        Every agent this practice runs — built-in and custom — how a call hands off between them,
        and the skills each one has. Create a webhook-backed skill or a brand-new agent below, then
        wire them onto any agent card. Built-in prompts still live in the Prompts tab; built-in
        booking rules in Booking rules.
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <CustomSkillsManager skills={customSkills} onChange={load} />
        <CustomAgentsManager customAgents={customAgents} onChange={load} />
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        {agents.map((a) => (
          <AgentCard key={a.id} agent={a} byId={byId} allSkills={customSkills} allAgents={agents} onChange={load} />
        ))}
      </div>
    </div>
  );
}

export default function Agents() {
  const [tab, setTab] = useState("booking");
  const tabs = [
    ["booking", "Booking rules"],
    ["prompts", "Prompts"],
    ["studio", "Agent Studio"],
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
      {tab === "studio" && <AgentStudio />}
    </div>
  );
}
