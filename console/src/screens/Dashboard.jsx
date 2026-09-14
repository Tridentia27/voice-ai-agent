import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Clock, TrendingUp } from "lucide-react";
import { api } from "../api";
import { AGENT_LABEL, AGENT_TONE, C } from "../theme";
import { formatPracticeLocal } from "../time";
import { Btn, Card, CardHead, Pill, Tile } from "../components/primitives";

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

const REASON_COLOR = {
  booking_reschedule: C.teal,
  new_patient_intake: C.teal,
  insurance_cost: C.amber,
  emergency_same_day: C.rust,
  billing_other: C.muted,
};

// Business-hours window the "calls by hour" chart shows — matches the practice's actual staffed
// hours rather than plotting 24 mostly-empty bars for the overnight hours no one calls in.
const CHART_HOURS = Array.from({ length: 12 }, (_, i) => i + 7); // 7am - 6pm

const fmtTimeOnly = (iso) => formatPracticeLocal(iso, { month: undefined, day: undefined });

function money(n) {
  return `$${Math.round(n).toLocaleString()}`;
}

export default function Dashboard() {
  const [data, setData] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);

  useEffect(() => {
    let cancelled = false;
    const load = () => api.getDashboard().then((d) => !cancelled && setData(d));
    load();
    const id = setInterval(load, 5000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  const selected = selectedId || data?.recent_calls[0]?.id;

  useEffect(() => {
    if (!selected) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    const load = () => api.getConversation(selected).then((d) => !cancelled && setDetail(d));
    load();
    const id = setInterval(load, 5000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [selected]);

  const maxHourCount = useMemo(() => (data ? Math.max(1, ...CHART_HOURS.map((h) => data.calls_by_hour[h])) : 1), [data]);

  const handleResolve = async (id) => {
    await api.resolveConversation(id);
    setData((d) => ({
      ...d,
      recent_calls: d.recent_calls.map((c) => (c.id === id ? { ...c, resolved: true } : c)),
      callback_queue: d.callback_queue.filter((c) => c.id !== id),
    }));
    if (detail?.id === id) setDetail((d) => ({ ...d, resolved_at: new Date().toISOString() }));
  };

  if (!data) return null;

  const ct = data.chair_time;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap gap-4">
        <Tile label="Calls answered" value={data.calls_answered} sub={`${data.new_patients} new patients today`} />
        <Tile label="Appointments booked" value={data.appointments_booked} sub="Booked or rescheduled today" />
        <Tile
          label="Chair time completed"
          value={`${Math.round(ct.completed_minutes / 60)}h`}
          sub={`${money(ct.completed_value)} · ${Math.round(ct.booked_minutes / 60)}h booked total`}
        />
        <Tile
          label="Wanted a human"
          value={data.needs_human_total}
          sub={`${data.needs_human_open} still open`}
          accent={data.needs_human_open > 0}
        />
      </div>

      {data.callback_queue.length > 0 && (
        <Card>
          <CardHead
            title="Needs a callback"
            sub="Every open handoff, with enough context to make the call without re-listening to the transcript — not limited to today"
            right={<Pill tone="warn">{data.callback_queue.length} open</Pill>}
          />
          <div>
            {data.callback_queue.map((h, i) => (
              <div
                key={h.id}
                className="px-5 py-3.5 flex items-start justify-between gap-4"
                style={{ borderTop: i ? `1px solid ${C.line}` : "none" }}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-sm font-semibold" style={{ color: C.text }}>
                      {h.id}
                    </span>
                    <span className="text-xs" style={{ color: C.muted }}>
                      {fmtTimeOnly(h.started_at)}
                    </span>
                    {h.reason_category && <Pill tone="neutral">{REASON_LABEL[h.reason_category]}</Pill>}
                  </div>
                  <p className="text-sm mt-1.5" style={{ color: C.text }}>
                    {h.handoff_notes || h.summary || "No notes captured for this handoff."}
                  </p>
                </div>
                <Btn small primary onClick={() => handleResolve(h.id)}>
                  Mark handled
                </Btn>
              </div>
            ))}
          </div>
        </Card>
      )}

      <Card>
        <div className="px-5 py-4 flex items-start gap-3" style={{ borderBottom: `1px solid ${C.line}` }}>
          <div
            className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0"
            style={{ background: C.amberSoft }}
          >
            <TrendingUp size={16} style={{ color: C.amberInk }} />
          </div>
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h2 className="text-base font-semibold" style={{ color: C.ink }}>
                Estimated incremental recovery
              </h2>
              <Pill tone="warn">Industry benchmark estimate</Pill>
            </div>
            <p className="text-xs mt-1" style={{ color: C.muted }}>
              Not a measurement — applies a commonly-cited no-show-rate improvement (15% baseline
              → 8% AI-assisted) to today's real completed chair time, per the incremental-recovery
              formula. Real, measured figures are the tiles above.
            </p>
          </div>
          <div className="text-right shrink-0">
            <div className="text-2xl font-semibold tabular-nums" style={{ color: C.ink }}>
              {money(ct.benchmark_incremental_value)}
            </div>
            <div className="text-xs" style={{ color: C.muted }}>
              {ct.benchmark_incremental_minutes} min
            </div>
          </div>
        </div>
      </Card>

      <div className="grid gap-5" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)" }}>
        <Card>
          <CardHead title="Calls answered by hour" sub="Today, practice time" />
          <div className="px-5 py-5 flex items-end gap-2" style={{ height: 160 }}>
            {CHART_HOURS.map((h) => {
              const count = data.calls_by_hour[h];
              const heightPct = (count / maxHourCount) * 100;
              return (
                <div key={h} className="flex-1 flex flex-col items-center justify-end gap-1.5 h-full">
                  <div
                    className="w-full rounded-t"
                    style={{
                      height: count ? `${Math.max(heightPct, 6)}%` : "2px",
                      background: count ? C.teal : C.line,
                      minHeight: 2,
                    }}
                    title={`${count} call${count === 1 ? "" : "s"}`}
                  />
                  <span className="text-[10px]" style={{ color: C.muted }}>
                    {h > 12 ? h - 12 : h}
                  </span>
                </div>
              );
            })}
          </div>
        </Card>

        <Card>
          <CardHead title="Why patients called" sub="Tagged by the agent when the call ends" />
          <div className="px-5 py-4 space-y-3">
            {data.reason_breakdown.every((r) => r.count === 0) && (
              <div className="text-sm" style={{ color: C.muted }}>
                No tagged calls yet today.
              </div>
            )}
            {data.reason_breakdown.map((r) => (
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
                    style={{ width: `${r.pct}%`, background: REASON_COLOR[r.category] }}
                  />
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <div className="grid gap-5" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,380px)" }}>
        <Card className="self-start">
          <CardHead title="Recent patient calls" sub="Patient name, why they called, and the outcome the agent recorded" />
          {data.recent_calls.length === 0 && (
            <div className="px-5 py-10 text-sm text-center" style={{ color: C.muted }}>
              No calls yet today.
            </div>
          )}
          {data.recent_calls.map((call, i) => (
            <button
              key={call.id}
              onClick={() => setSelectedId(call.id)}
              className="w-full text-left px-5 py-3.5 focus:outline-none relative"
              style={{
                borderTop: i ? `1px solid ${C.line}` : "none",
                background: call.id === selected ? C.mint : "transparent",
              }}
            >
              {call.needs_human && !call.resolved ? (
                <span className="absolute left-0 top-0 bottom-0 w-[3px]" style={{ background: C.rust }} />
              ) : null}
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 min-w-0">
                  <span
                    className="w-2 h-2 rounded-full shrink-0"
                    style={{ background: call.needs_human ? C.rust : C.teal }}
                  />
                  <span className="text-sm font-semibold truncate" style={{ color: C.text }}>
                    {call.id}
                  </span>
                  {call.reason_category && <Pill tone="neutral">{REASON_LABEL[call.reason_category]}</Pill>}
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <span className="text-xs" style={{ color: C.muted }}>
                    {fmtTimeOnly(call.started_at)}
                  </span>
                  {call.outcome && <Pill tone={OUTCOME_TONE[call.outcome] || "neutral"}>{OUTCOME_LABEL[call.outcome] || call.outcome}</Pill>}
                </div>
              </div>
              {call.summary && (
                <p className="text-xs mt-1.5 truncate" style={{ color: C.muted }}>
                  {call.summary}
                </p>
              )}
            </button>
          ))}
        </Card>

        {detail ? (
          <Card className="self-start">
            <CardHead
              title={detail.id}
              sub={`${fmtTimeOnly(detail.started_at)}${detail.ended_at ? ` – ${fmtTimeOnly(detail.ended_at)}` : ""}`}
              right={
                <div className="flex items-center gap-2">
                  {detail.outcome && <Pill tone={OUTCOME_TONE[detail.outcome] || "neutral"}>{OUTCOME_LABEL[detail.outcome] || detail.outcome}</Pill>}
                  {detail.needs_human && !detail.resolved_at && (
                    <Btn small primary onClick={() => handleResolve(detail.id)}>
                      Mark handled
                    </Btn>
                  )}
                  {detail.needs_human && detail.resolved_at && <Pill tone="good">Handled</Pill>}
                </div>
              }
            />
            <div className="px-5 py-4 space-y-3 max-h-[420px] overflow-y-auto">
              {detail.turns.length === 0 && (
                <div className="text-sm" style={{ color: C.muted }}>
                  No transcript recorded.
                </div>
              )}
              {detail.turns.map((t) => (
                <div key={t.id} className={t.speaker === "agent" ? "flex justify-start" : "flex justify-end"}>
                  <div
                    className="max-w-[85%] rounded-xl px-3 py-2 text-sm whitespace-pre-line"
                    style={{
                      background: t.speaker === "agent" ? C.mint : C.mintPale,
                      border: `1px solid ${C.line}`,
                      color: C.text,
                    }}
                  >
                    <div
                      className="text-[10px] font-semibold mb-0.5 uppercase tracking-wide"
                      style={{ color: t.speaker === "agent" ? C.teal : C.muted }}
                    >
                      {t.speaker === "agent" ? AGENT_LABEL[t.agent] || t.agent : "Patient"}
                    </div>
                    {t.text}
                  </div>
                </div>
              ))}
            </div>
            <div className="px-5 py-4" style={{ borderTop: `1px solid ${C.line}`, background: C.mintPale }}>
              <h3 className="text-xs font-semibold uppercase tracking-wide mb-3" style={{ color: C.muted }}>
                What the agent did
              </h3>
              <div className="space-y-2.5">
                {detail.actions.length === 0 && (
                  <div className="text-sm" style={{ color: C.muted }}>
                    No actions recorded.
                  </div>
                )}
                {detail.actions.map((a) => (
                  <div key={a.id} className="flex gap-2">
                    <div
                      className="mt-0.5 w-4 h-4 rounded-full flex items-center justify-center shrink-0"
                      style={{ background: a.result_status === "ok" ? C.okBg : C.rustSoft }}
                    >
                      {a.result_status === "ok" ? (
                        <Check size={10} style={{ color: C.okFg }} />
                      ) : (
                        <AlertTriangle size={10} style={{ color: C.rust }} />
                      )}
                    </div>
                    <div className="text-xs leading-snug" style={{ color: C.text }}>
                      {a.detail}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </Card>
        ) : (
          <Card>
            <div className="p-10 text-center text-sm flex flex-col items-center gap-2" style={{ color: C.muted }}>
              <Clock size={20} />
              Select a call to see the transcript.
            </div>
          </Card>
        )}
      </div>
    </div>
  );
}
