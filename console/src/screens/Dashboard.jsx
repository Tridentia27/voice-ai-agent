import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Clock, Info, PhoneIncoming, Search, TrendingUp, X } from "lucide-react";
import { api } from "../api";
import { AGENT_LABEL, AGENT_TONE, C } from "../theme";
import { formatPracticeLocal } from "../time";
import { Btn, Card, CardHead, Pill } from "../components/primitives";

const OUTCOME_TONE = {
  booked: "good",
  rescheduled: "good",
  escalated: "warn",
  callback: "warn",
  answered: "neutral",
  cancelled: "muted",
  abandoned: "muted",
};

const OUTCOME_LABEL = {
  booked: "Booked",
  rescheduled: "Rescheduled",
  escalated: "Escalated",
  callback: "Callback",
  answered: "Answered",
  cancelled: "Cancelled",
  abandoned: "Abandoned",
};

const REASON_LABEL = {
  booking_reschedule: "Booking & reschedule",
  new_patient_intake: "New patient intake",
  insurance_cost: "Insurance & cost",
  emergency_same_day: "Emergency / same-day",
  billing_other: "Billing & other",
};

const REASON_TONE = {
  booking_reschedule: "neutral",
  new_patient_intake: "neutral",
  insurance_cost: "neutral",
  emergency_same_day: "bad",
  billing_other: "warn",
};

// Business-hours window the "calls by hour" chart shows — matches the practice's actual staffed
// hours rather than plotting 24 mostly-empty bars for the overnight hours no one calls in.
const CHART_HOURS = Array.from({ length: 12 }, (_, i) => i + 7); // 7am - 6pm

const fmtTimeOnly = (iso) => formatPracticeLocal(iso, { month: undefined, day: undefined });
const fmtFullDate = (iso) => formatPracticeLocal(iso, { year: "numeric", hour12: true });
const fmtHeaderDate = (isoDate) =>
  formatPracticeLocal(`${isoDate}T00:00:00`, { weekday: "long", day: "numeric", month: "long", year: "numeric", hour: undefined, minute: undefined });

function money(n) {
  return `$${Math.round(n).toLocaleString()}`;
}

function fmtDuration(seconds) {
  if (seconds == null) return "—";
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  return `${m}m ${String(s).padStart(2, "0")}s`;
}

// started_at is a naive practice-local wall-clock string (see formatPracticeLocal above) — diffing
// it against Date.now() directly (a real UTC instant) would be off by the Pacific/UTC offset.
// Encode "now" the same artificial way (Pacific wall-clock, read as if it were UTC) so both sides
// of the subtraction use the same trick and the offset cancels out.
function practiceNowAsUtcMs() {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).formatToParts(new Date());
  const get = (type) => Number(parts.find((p) => p.type === type)?.value ?? 0);
  return Date.UTC(get("year"), get("month") - 1, get("day"), get("hour") % 24, get("minute"), get("second"));
}

function fmtAgo(iso) {
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  if (!m) return "";
  const [y, mo, d, h, mi] = m.slice(1).map(Number);
  const eventMs = Date.UTC(y, mo - 1, d, h, mi);
  const mins = Math.max(0, Math.round((practiceNowAsUtcMs() - eventMs) / 60000));
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.floor(mins / 60);
  return `${hrs} hr ${mins % 60} min ago`;
}

function CallDetailModal({ conversationId, onClose, onResolve }) {
  const [detail, setDetail] = useState(null);
  const [showRaw, setShowRaw] = useState(false);

  const triageByTurnSeq = useMemo(() => {
    if (!detail) return {};
    // Best-effort alignment: show a triage marker right after the turn whose text matches.
    const map = {};
    for (const t of detail.triage_events) {
      const turn = detail.turns.find((tt) => tt.text.includes(t.utterance.slice(0, 20)));
      if (turn) map[turn.seq] = t;
    }
    return map;
  }, [detail]);

  useEffect(() => {
    let cancelled = false;
    const load = () => api.getConversation(conversationId).then((d) => !cancelled && setDetail(d));
    load();
    const id = setInterval(load, 4000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [conversationId]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(13,59,62,0.45)" }}
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl max-h-[85vh] rounded-2xl overflow-hidden flex flex-col"
        style={{ background: C.white }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-5 py-4 flex items-start justify-between gap-3" style={{ borderBottom: `1px solid ${C.line}` }}>
          <div>
            <h2 className="text-base font-semibold" style={{ color: C.ink }}>
              {conversationId}
            </h2>
            {detail && (
              <p className="text-xs mt-0.5" style={{ color: C.muted }}>
                {fmtFullDate(detail.started_at)}
                {detail.ended_at ? ` – ${fmtTimeOnly(detail.ended_at)}` : ""}
              </p>
            )}
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {detail?.outcome && <Pill tone={OUTCOME_TONE[detail.outcome] || "neutral"}>{OUTCOME_LABEL[detail.outcome] || detail.outcome}</Pill>}
            {detail?.needs_human && !detail.resolved_at && (
              <Btn small primary onClick={() => onResolve(conversationId)}>
                Mark handled
              </Btn>
            )}
            {detail?.needs_human && detail?.resolved_at && <Pill tone="good">Handled</Pill>}
            <button onClick={onClose} className="p-1.5 rounded-lg focus:outline-none" style={{ color: C.muted }}>
              <X size={18} />
            </button>
          </div>
        </div>

        <div className="overflow-y-auto flex-1 px-5 py-4 space-y-3">
          {!detail && (
            <div className="text-sm" style={{ color: C.muted }}>
              Loading…
            </div>
          )}
          {detail?.turns.length === 0 && (
            <div className="text-sm" style={{ color: C.muted }}>
              No transcript recorded.
            </div>
          )}
          {detail?.turns.map((t) => (
            <div key={t.id}>
              <div className={t.speaker === "agent" ? "flex justify-start" : "flex justify-end"}>
                <div
                  className="max-w-[85%] rounded-xl px-3 py-2 text-sm whitespace-pre-line"
                  style={{ background: t.speaker === "agent" ? C.mint : C.mintPale, border: `1px solid ${C.line}`, color: C.text }}
                >
                  <div className="text-[10px] font-semibold mb-0.5 uppercase tracking-wide" style={{ color: t.speaker === "agent" ? C.teal : C.muted }}>
                    {t.speaker === "agent" ? AGENT_LABEL[t.agent] || t.agent : "Patient"}
                  </div>
                  {t.text}
                </div>
              </div>
              {triageByTurnSeq[t.seq] && (
                <div
                  className="flex items-center gap-2 text-xs px-3 py-1.5 rounded-lg mt-2"
                  style={{
                    background: triageByTurnSeq[t.seq].level === "EMERGENT" ? C.rustSoft : C.amberSoft,
                    color: triageByTurnSeq[t.seq].level === "EMERGENT" ? C.rust : C.amberInk,
                  }}
                >
                  <AlertTriangle size={13} />
                  <strong>Triage: {triageByTurnSeq[t.seq].level}</strong>
                  <span>
                    · {triageByTurnSeq[t.seq].decided_by}
                    {triageByTurnSeq[t.seq].matched_rule && triageByTurnSeq[t.seq].matched_rule !== "llm"
                      ? ` (${triageByTurnSeq[t.seq].matched_rule})`
                      : ""}
                  </span>
                </div>
              )}
            </div>
          ))}
        </div>

        {detail && detail.actions.length > 0 && (
          <div className="px-5 py-4" style={{ borderTop: `1px solid ${C.line}`, background: C.mintPale }}>
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-xs font-semibold uppercase tracking-wide" style={{ color: C.muted }}>
                What the agent did
              </h3>
              <button onClick={() => setShowRaw((v) => !v)} className="text-xs underline" style={{ color: C.muted }}>
                {showRaw ? "Hide raw trace" : "Show raw trace"}
              </button>
            </div>
            <div className="space-y-2.5">
              {detail.actions.map((a) => (
                <div key={a.id} className="flex gap-2">
                  <div
                    className="mt-0.5 w-4 h-4 rounded-full flex items-center justify-center shrink-0"
                    style={{ background: a.result_status === "ok" ? C.okBg : C.rustSoft }}
                  >
                    {a.result_status === "ok" ? <Check size={10} style={{ color: C.okFg }} /> : <AlertTriangle size={10} style={{ color: C.rust }} />}
                  </div>
                  <div className="min-w-0">
                    <div className="text-xs leading-snug" style={{ color: C.text }}>
                      {a.detail}
                    </div>
                    {showRaw && (
                      <pre
                        className="text-xs mt-1 p-2 rounded overflow-x-auto"
                        style={{ background: C.white, border: `1px solid ${C.line}`, color: C.muted }}
                      >
                        {JSON.stringify(JSON.parse(a.args || "{}"), null, 2)}
                      </pre>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {detail && detail.visit_codes && detail.visit_codes.length > 0 && (
          <div className="px-5 py-4" style={{ borderTop: `1px solid ${C.line}` }}>
            <h3 className="text-xs font-semibold uppercase tracking-wide mb-3" style={{ color: C.muted }}>
              Coded procedures
            </h3>
            <div className="space-y-2">
              {detail.visit_codes.map((vc, i) => (
                <div key={i} className="flex items-start gap-2 text-xs">
                  <Pill tone={vc.is_primary ? "good" : "neutral"}>{vc.code}</Pill>
                  <div className="min-w-0">
                    <div style={{ color: C.text }}>{vc.description}</div>
                    <div style={{ color: C.muted }}>{vc.rationale}</div>
                  </div>
                </div>
              ))}
            </div>
            <p className="text-[11px] mt-3" style={{ color: C.muted }}>
              {detail.visit_codes.some((vc) => !vc.is_primary)
                ? "Secondary codes are pulled from the transcript automatically — informational only, not a diagnosis."
                : ""}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

const todayIso = () => new Date().toISOString().slice(0, 10);
const isoDaysAgo = (n) => {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return d.toISOString().slice(0, 10);
};

const RANGE_PRESETS = [
  { key: "today", label: "Today", from: todayIso, to: todayIso },
  { key: "7d", label: "Last 7 days", from: () => isoDaysAgo(6), to: todayIso },
  { key: "30d", label: "Last 30 days", from: () => isoDaysAgo(29), to: todayIso },
  { key: "90d", label: "Last 3 months", from: () => isoDaysAgo(89), to: todayIso },
];

export default function Dashboard() {
  const [preset, setPreset] = useState("today");
  const [range, setRange] = useState(() => ({ from: todayIso(), to: todayIso() }));
  const [data, setData] = useState(null);
  const [openCallId, setOpenCallId] = useState(null);
  const [search, setSearch] = useState("");
  const [agentFilter, setAgentFilter] = useState("all");
  const [sort, setSort] = useState({ key: "started_at", dir: "desc" });
  const [handoffPage, setHandoffPage] = useState(0);

  const applyPreset = (key) => {
    const p = RANGE_PRESETS.find((r) => r.key === key);
    setPreset(key);
    setRange({ from: p.from(), to: p.to() });
  };

  const applyCustomRange = (field, value) => {
    setPreset("custom");
    setRange((r) => ({ ...r, [field]: value }));
  };

  useEffect(() => {
    let cancelled = false;
    const load = () => api.getDashboard(range.from, range.to).then((d) => !cancelled && setData(d));
    load();
    const id = setInterval(load, 8000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [range.from, range.to]);

  useEffect(() => {
    setHandoffPage(0);
  }, [range.from, range.to]);

  const HANDOFF_PAGE_SIZE = 5;
  const handoffPageCount = data ? Math.max(1, Math.ceil(data.callback_queue.length / HANDOFF_PAGE_SIZE)) : 1;
  const clampedHandoffPage = Math.min(handoffPage, handoffPageCount - 1);
  const pagedHandoffs = data
    ? data.callback_queue.slice(clampedHandoffPage * HANDOFF_PAGE_SIZE, (clampedHandoffPage + 1) * HANDOFF_PAGE_SIZE)
    : [];

  const maxHourCount = useMemo(() => (data ? Math.max(1, ...CHART_HOURS.map((h) => data.calls_by_hour[h])) : 1), [data]);
  const peakHour = useMemo(() => {
    if (!data) return null;
    let best = CHART_HOURS[0];
    for (const h of CHART_HOURS) if (data.calls_by_hour[h] > data.calls_by_hour[best]) best = h;
    return data.calls_by_hour[best] > 0 ? { hour: best, count: data.calls_by_hour[best] } : null;
  }, [data]);

  const handleResolve = async (id) => {
    await api.resolveConversation(id);
    setData((d) => ({
      ...d,
      recent_calls: d.recent_calls.map((c) => (c.id === id ? { ...c, resolved: true } : c)),
      callback_queue: d.callback_queue.filter((c) => c.id !== id),
    }));
  };

  const filteredCalls = useMemo(() => {
    if (!data) return [];
    let rows = data.recent_calls;
    if (agentFilter !== "all") {
      rows = rows.filter((c) => c.agent === agentFilter);
    }
    if (search.trim()) {
      const q = search.trim().toLowerCase();
      rows = rows.filter(
        (c) => c.from.toLowerCase().includes(q) || c.caption.toLowerCase().includes(q) || (c.summary || "").toLowerCase().includes(q)
      );
    }
    const sorted = [...rows].sort((a, b) => {
      const av = a[sort.key] ?? "";
      const bv = b[sort.key] ?? "";
      const cmp = av < bv ? -1 : av > bv ? 1 : 0;
      return sort.dir === "asc" ? cmp : -cmp;
    });
    return sorted;
  }, [data, search, agentFilter, sort]);

  const toggleSort = (key) => setSort((s) => (s.key === key ? { key, dir: s.dir === "asc" ? "desc" : "asc" } : { key, dir: "desc" }));

  if (!data) return null;

  const ct = data.chair_time;
  const isSingleDay = data.date_from === data.date_to;
  const isToday = isSingleDay && data.date_from === todayIso();
  const periodLabel = isSingleDay
    ? fmtHeaderDate(data.date_from)
    : `${formatPracticeLocal(`${data.date_from}T00:00:00`, { day: "numeric", month: "short", year: "numeric", hour: undefined, minute: undefined })} – ${formatPracticeLocal(`${data.date_to}T00:00:00`, { day: "numeric", month: "short", year: "numeric", hour: undefined, minute: undefined })}`;

  return (
    <div className="space-y-5">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl font-semibold tracking-tight" style={{ color: C.ink }}>
              Meridian Dental Brookline
            </h1>
            <Pill tone="neutral">Live</Pill>
          </div>
          <p className="text-sm mt-1" style={{ color: C.muted }}>
            {periodLabel} · SquawkVoice handled {data.calls_answered} calls {isToday ? "today" : "in this period"}.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {RANGE_PRESETS.map((p) => (
            <button
              key={p.key}
              onClick={() => applyPreset(p.key)}
              className="text-sm px-3 py-2 rounded-lg focus:outline-none"
              style={{
                border: `1px solid ${preset === p.key ? C.ink : C.line}`,
                background: preset === p.key ? C.ink : C.white,
                color: preset === p.key ? C.white : C.text,
                fontWeight: preset === p.key ? 600 : 400,
              }}
            >
              {p.label}
            </button>
          ))}
          <div className="flex items-center gap-1.5">
            <input
              type="date"
              value={range.from}
              max={range.to}
              onChange={(e) => applyCustomRange("from", e.target.value)}
              className="text-sm px-2.5 py-2 rounded-lg focus:outline-none focus:ring-2"
              style={{ border: `1px solid ${preset === "custom" ? C.ink : C.line}`, background: C.white, color: C.text, outlineColor: C.teal }}
            />
            <span className="text-sm" style={{ color: C.muted }}>
              –
            </span>
            <input
              type="date"
              value={range.to}
              min={range.from}
              max={todayIso()}
              onChange={(e) => applyCustomRange("to", e.target.value)}
              className="text-sm px-2.5 py-2 rounded-lg focus:outline-none focus:ring-2"
              style={{ border: `1px solid ${preset === "custom" ? C.ink : C.line}`, background: C.white, color: C.text, outlineColor: C.teal }}
            />
          </div>
        </div>
      </div>

      <div className="flex flex-wrap gap-4">
        <div className="rounded-xl px-4 py-4 flex-1 min-w-[200px]" style={{ background: C.white, border: `1px solid ${C.line}` }}>
          <div className="text-xs font-semibold tracking-wide uppercase" style={{ color: C.muted }}>
            Calls answered
          </div>
          <div className="mt-2 text-3xl font-semibold tabular-nums" style={{ color: C.ink }}>
            {data.calls_answered}
          </div>
          <div className="text-xs mt-1" style={{ color: C.muted }}>
            {data.new_patients} new patients today
          </div>
        </div>
        <div className="rounded-xl px-4 py-4 flex-1 min-w-[200px]" style={{ background: C.white, border: `1px solid ${C.line}` }}>
          <div className="text-xs font-semibold tracking-wide uppercase" style={{ color: C.muted }}>
            Appointments booked
          </div>
          <div className="mt-2 text-3xl font-semibold tabular-nums" style={{ color: C.ink }}>
            {data.appointments_booked}
          </div>
          <div className="text-xs mt-1" style={{ color: C.muted }}>
            Booked or rescheduled today
          </div>
        </div>
        <div
          className="rounded-xl px-4 py-4 flex-1 min-w-[200px]"
          style={{ background: data.needs_human_open > 0 ? C.amberSoft : C.white, border: `1px solid ${data.needs_human_open > 0 ? "#F0DCA8" : C.line}` }}
        >
          <div className="text-xs font-semibold tracking-wide uppercase flex items-center gap-1.5" style={{ color: data.needs_human_open > 0 ? C.amberInk : C.muted }}>
            {data.needs_human_open > 0 && <AlertTriangle size={12} />}
            Wanted a human
          </div>
          <div className="mt-2 text-3xl font-semibold tabular-nums" style={{ color: data.needs_human_open > 0 ? C.amberInk : C.ink }}>
            {data.needs_human_total}
          </div>
          <div className="text-xs mt-1" style={{ color: data.needs_human_open > 0 ? C.amberText : C.muted }}>
            {data.needs_human_open} still open
            {data.oldest_waiting_minutes != null ? ` · oldest waiting ${data.oldest_waiting_minutes} min` : ""}
          </div>
        </div>
      </div>

      {data.callback_queue.length > 0 && (
        <Card style={{ borderLeft: `4px solid ${C.rust}`, background: C.rustSoft }}>
          <div className="px-5 py-3.5 flex items-center justify-between gap-3 flex-wrap">
            <div className="flex items-center gap-2">
              <PhoneIncoming size={16} style={{ color: C.rust }} />
              <h2 className="text-base font-semibold" style={{ color: C.ink }}>
                Pending
              </h2>
              <Pill tone="bad">{data.callback_queue.length} open</Pill>
            </div>
            <span className="text-xs" style={{ color: C.rust }}>
              Waiting on a callback or a provider's confirmation — newest first.
            </span>
          </div>
          <div>
            {pagedHandoffs.map((h, i) => (
              <div key={h.id} className="px-5 py-3.5 flex items-start justify-between gap-4" style={{ borderTop: i ? `1px solid #F0D5CE` : "none", background: C.white }}>
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-sm font-semibold" style={{ color: C.text }}>
                      {h.patient_name || h.from}
                    </span>
                    <Pill tone={h.kind === "pending_approval" ? "warn" : "bad"}>
                      {h.kind === "pending_approval" ? "Awaiting provider" : "Callback needed"}
                    </Pill>
                    {h.reason_category && <Pill tone={REASON_TONE[h.reason_category]}>{REASON_LABEL[h.reason_category]}</Pill>}
                  </div>
                  <div className="text-xs mt-0.5" style={{ color: C.muted }}>
                    {fmtTimeOnly(h.started_at)} · {fmtAgo(h.started_at)}
                  </div>
                  <p className="text-sm mt-1.5" style={{ color: C.text }}>
                    {h.description || h.handoff_notes || h.summary || "No notes captured for this handoff."}
                  </p>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <Btn small onClick={() => setOpenCallId(h.id)}>
                    Open call
                  </Btn>
                  <Btn small primary onClick={() => handleResolve(h.id)}>
                    Mark handled
                  </Btn>
                </div>
              </div>
            ))}
          </div>
          {handoffPageCount > 1 && (
            <div
              className="px-5 py-2.5 flex items-center justify-between gap-3"
              style={{ borderTop: "1px solid #F0D5CE", background: C.white }}
            >
              <span className="text-xs" style={{ color: C.muted }}>
                Page {clampedHandoffPage + 1} of {handoffPageCount}
              </span>
              <div className="flex items-center gap-2">
                <Btn small onClick={() => setHandoffPage((p) => Math.max(0, p - 1))} disabled={clampedHandoffPage === 0}>
                  Previous
                </Btn>
                <Btn
                  small
                  onClick={() => setHandoffPage((p) => Math.min(handoffPageCount - 1, p + 1))}
                  disabled={clampedHandoffPage === handoffPageCount - 1}
                >
                  Next
                </Btn>
              </div>
            </div>
          )}
        </Card>
      )}

      <Card style={{ border: `1px dashed ${C.line}`, background: C.mintPale }}>
        <div className="px-5 py-4 flex items-start gap-3 flex-wrap justify-between">
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-xs font-semibold uppercase tracking-wide" style={{ color: C.muted }}>
                Estimated incremental recovery
              </span>
              <span
                className="text-[10px] font-semibold px-2 py-0.5 rounded-full inline-flex items-center gap-1"
                style={{ border: `1px solid ${C.line}`, color: C.muted }}
              >
                <Info size={10} /> Industry benchmark estimate
              </span>
            </div>
            <div className="mt-1.5 flex items-baseline gap-2">
              <span className="text-2xl font-semibold tabular-nums" style={{ color: C.ink }}>
                {money(ct.benchmark_incremental_value)}
              </span>
              <span className="text-xs" style={{ color: C.muted }}>
                / month · {ct.benchmark_incremental_minutes} min
              </span>
            </div>
          </div>
          <p className="text-xs max-w-md" style={{ color: C.muted }}>
            Applies a commonly-cited no-show-rate improvement (15% baseline → 8% AI-assisted) to today's real completed
            chair time. Not a measured figure — treat separately from the production numbers above.
          </p>
        </div>
      </Card>

      <div className="grid gap-5" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)" }}>
        <Card>
          <CardHead
            title="Calls answered by hour"
            sub={peakHour ? `Peak ${peakHour.hour === 12 ? 12 : peakHour.hour % 12}${peakHour.hour >= 12 ? "pm" : "am"} · ${peakHour.count} calls` : "No calls yet"}
          />
          <div className="px-5 py-5 flex items-end gap-2" style={{ height: 160 }}>
            {CHART_HOURS.map((h) => {
              const count = data.calls_by_hour[h];
              const heightPct = (count / maxHourCount) * 100;
              const isPeak = count === maxHourCount && count > 0;
              return (
                <div key={h} className="flex-1 flex flex-col items-center justify-end gap-1.5 h-full">
                  <span className="text-[10px] font-medium" style={{ color: C.muted }}>
                    {count || ""}
                  </span>
                  <div
                    className="w-full rounded-t"
                    style={{
                      height: count ? `${Math.max(heightPct, 6)}%` : "2px",
                      background: isPeak ? C.ink : count ? C.mint : C.line,
                      minHeight: 2,
                    }}
                    title={`${count} call${count === 1 ? "" : "s"}`}
                  />
                  <span className="text-[10px]" style={{ color: C.muted }}>
                    {h === 12 ? "12p" : h > 12 ? `${h - 12}p` : `${h}a`}
                  </span>
                </div>
              );
            })}
          </div>
        </Card>

        <Card>
          <CardHead title="Why patients called" sub={`${data.reason_breakdown.reduce((s, r) => s + r.count, 0)} calls classified`} />
          <div className="px-5 py-4 space-y-3">
            {data.reason_breakdown.every((r) => r.count === 0) ? (
              <div className="text-sm" style={{ color: C.muted }}>
                No tagged calls in this period yet.
              </div>
            ) : (
              data.reason_breakdown.map((r) => (
                <div key={r.category}>
                  <div className="flex items-center justify-between text-sm mb-1">
                    <span style={{ color: C.text }}>{REASON_LABEL[r.category]}</span>
                    <span className="tabular-nums font-medium" style={{ color: C.ink }}>
                      {r.pct}%
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full overflow-hidden" style={{ background: C.line }}>
                    <div
                      className="h-full rounded-full"
                      style={{ width: `${r.pct}%`, background: r.category === "emergency_same_day" ? C.rust : C.ink }}
                    />
                  </div>
                </div>
              ))
            )}
          </div>
        </Card>
      </div>

      <Card>
        <div className="px-5 py-4 flex items-center justify-between gap-3 flex-wrap" style={{ borderBottom: `1px solid ${C.line}` }}>
          <div>
            <h2 className="text-base font-semibold" style={{ color: C.ink }}>
              Call history
            </h2>
            <p className="text-xs mt-0.5" style={{ color: C.muted }}>
              {isToday ? "Today" : isSingleDay ? "Selected day" : "Selected range"} · {periodLabel}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div className="relative">
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2" style={{ color: C.muted }} />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search calls"
                className="text-sm pl-8 pr-3 py-1.5 rounded-lg focus:outline-none focus:ring-2 w-40"
                style={{ border: `1px solid ${C.line}`, background: C.white, color: C.text, outlineColor: C.teal }}
              />
            </div>
            <select
              value={agentFilter}
              onChange={(e) => setAgentFilter(e.target.value)}
              className="text-sm px-2.5 py-1.5 rounded-lg focus:outline-none"
              style={{ border: `1px solid ${C.line}`, background: C.white, color: C.text }}
            >
              <option value="all">All agents</option>
              <option value="front_desk">Front Desk</option>
              <option value="scheduler">Scheduler</option>
              <option value="emergency_transfer">Emergency Transfer</option>
            </select>
          </div>
        </div>

        {filteredCalls.length === 0 ? (
          <div className="px-5 py-10 text-sm text-center" style={{ color: C.muted }}>
            No calls match.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm" style={{ borderCollapse: "collapse" }}>
              <thead>
                <tr>
                  {[
                    ["from", "From"],
                    ["to", "To"],
                    [null, "Direction"],
                    ["started_at", "Date"],
                    [null, "Duration"],
                    [null, "Description"],
                  ].map(([key, label]) => (
                    <th
                      key={label}
                      onClick={key ? () => toggleSort(key) : undefined}
                      className="text-left px-5 py-2.5 text-[11px] font-semibold uppercase tracking-wide whitespace-nowrap"
                      style={{ color: C.muted, cursor: key ? "pointer" : "default", borderBottom: `1px solid ${C.line}` }}
                    >
                      {label}
                      {key && sort.key === key ? (sort.dir === "asc" ? " ↑" : " ↓") : ""}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {filteredCalls.map((c) => (
                  <tr
                    key={c.id}
                    onClick={() => setOpenCallId(c.id)}
                    className="cursor-pointer"
                    style={{ borderBottom: `1px solid ${C.line}` }}
                  >
                    <td className="px-5 py-3 align-top">
                      <div className="font-semibold" style={{ color: C.text }}>
                        {c.from}
                      </div>
                      <div className="text-xs mt-0.5" style={{ color: C.muted }}>
                        {c.caption}
                      </div>
                    </td>
                    <td className="px-5 py-3 align-top whitespace-nowrap" style={{ color: C.text }}>
                      {c.to}
                    </td>
                    <td className="px-5 py-3 align-top whitespace-nowrap" style={{ color: C.text }}>
                      <span className="inline-flex items-center gap-1.5">
                        <PhoneIncoming size={13} style={{ color: C.teal }} /> Incoming
                      </span>
                    </td>
                    <td className="px-5 py-3 align-top whitespace-nowrap" style={{ color: C.text }}>
                      {fmtFullDate(c.started_at)}
                    </td>
                    <td className="px-5 py-3 align-top whitespace-nowrap" style={{ color: C.text }}>
                      <span className="inline-flex items-center gap-1.5">
                        <Clock size={12} style={{ color: C.muted }} /> {fmtDuration(c.duration_seconds)}
                      </span>
                    </td>
                    <td className="px-5 py-3 align-top" style={{ color: C.text, maxWidth: 340 }}>
                      <div className="truncate">{c.summary || "—"}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {openCallId && <CallDetailModal conversationId={openCallId} onClose={() => setOpenCallId(null)} onResolve={handleResolve} />}
    </div>
  );
}
