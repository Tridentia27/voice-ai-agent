import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, ChevronLeft, ChevronRight, X } from "lucide-react";
import { api } from "../api";
import { C } from "../theme";
import { formatPracticeLocal } from "../time";
import { Btn, Card, Pill } from "../components/primitives";

// 7am-6pm, matching the Dashboard's "calls by hour" chart window — the practice's actual staffed
// hours, plus a little headroom on either side.
const HOURS = Array.from({ length: 12 }, (_, i) => i + 7);
const GRID_START_HOUR = HOURS[0];
const HOUR_HEIGHT = 60;

const todayIso = () => new Date().toISOString().slice(0, 10);

// appointments.created_at (unlike conversations.started_at) is a real server UTC timestamp — see
// Providers.jsx's fmtBookedAt for the same convention. Never decode it as practice-local.
const asUtcIso = (iso) => (/[Zz]|[+-]\d{2}:\d{2}$/.test(iso) ? iso : `${iso}Z`);
function fmtAgoReal(iso) {
  const mins = Math.max(0, Math.round((Date.now() - new Date(asUtcIso(iso))) / 60000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.floor(mins / 60);
  return `${hrs} hr ago`;
}

function minutesFromGridStart(iso) {
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  if (!m) return 0;
  return (Number(m[4]) - GRID_START_HOUR) * 60 + Number(m[5]);
}

function fmtHourLabel(h) {
  const period = h < 12 ? "AM" : "PM";
  const hour12 = h % 12 === 0 ? 12 : h % 12;
  return `${hour12} ${period}`;
}

function fmtClock(iso) {
  return formatPracticeLocal(iso, { month: undefined, day: undefined });
}

function fmtDayHeading(iso) {
  return formatPracticeLocal(`${iso}T00:00:00`, {
    weekday: "long",
    month: "long",
    day: "numeric",
    year: "numeric",
    hour: undefined,
    minute: undefined,
  });
}

function fmtDayShort(iso) {
  return formatPracticeLocal(`${iso}T00:00:00`, {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: undefined,
    minute: undefined,
  });
}

function addDays(iso, n) {
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  dt.setUTCDate(dt.getUTCDate() + n);
  return dt.toISOString().slice(0, 10);
}

function startOfWeek(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  dt.setUTCDate(dt.getUTCDate() - dt.getUTCDay());
  return dt.toISOString().slice(0, 10);
}

function startOfMonth(iso) {
  const [y, m] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toISOString().slice(0, 10);
}

function daysInMonth(iso) {
  const [y, m] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m, 0)).getUTCDate();
}

// The practice's current wall-clock hour/minute, for the "now" line on today's grid — same trick
// as the Dashboard's fmtAgo: read Pacific time via Intl, not the viewer's own local clock.
function practiceNowHourFraction() {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(new Date());
  const get = (t) => Number(parts.find((p) => p.type === t)?.value ?? 0);
  return (get("hour") % 24) + get("minute") / 60;
}

const APPT_CARD_BASE = {
  borderRadius: 10,
  border: `1px solid ${C.line}`,
  background: C.mint,
  padding: "6px 8px",
  overflow: "hidden",
};

function AppointmentCard({ appt }) {
  const top = Math.max(0, minutesFromGridStart(appt.start_at));
  const durationMin = Math.max(
    20,
    (new Date(asUtcIso(appt.end_at.replace(" ", "T"))) - new Date(asUtcIso(appt.start_at.replace(" ", "T")))) / 60000
  );
  const codes = appt.codes || [];
  const secondaryCodes = codes.filter((c) => !c.is_primary);
  const tooltip = [appt.note, ...codes.map((c) => `${c.code} — ${c.rationale}`)].filter(Boolean).join("\n");
  const style = {
    ...APPT_CARD_BASE,
    position: "absolute",
    top: (top / 60) * HOUR_HEIGHT,
    height: (durationMin / 60) * HOUR_HEIGHT - 3,
    left: 2,
    right: 2,
    ...(appt.is_urgent_slot
      ? { background: C.rustSoft, border: `1px solid ${C.rust}` }
      : {}),
  };
  return (
    <div style={style} title={tooltip}>
      <div className="text-xs font-semibold truncate" style={{ color: appt.is_urgent_slot ? C.rust : C.ink }}>
        {appt.patient_name}
        {appt.is_urgent_slot && " · Emergency"}
      </div>
      <div className="text-[11px] truncate flex items-center gap-1" style={{ color: appt.is_urgent_slot ? C.rust : C.muted }}>
        <span className="truncate">{appt.appt_type_name}</span>
        {secondaryCodes.length > 0 && (
          <span
            className="shrink-0 px-1 rounded text-[10px] font-semibold"
            style={{ background: C.amberSoft, color: C.amberInk }}
          >
            +{secondaryCodes.length}
          </span>
        )}
      </div>
      <div className="text-[11px]" style={{ color: appt.is_urgent_slot ? C.rust : C.muted }}>
        {fmtClock(appt.start_at)} – {fmtClock(appt.end_at)}
      </div>
    </div>
  );
}

function PendingCard({ req }) {
  const top = Math.max(0, minutesFromGridStart(req.start_at));
  const durationMin = Math.max(20, req.minutes || 30);
  const style = {
    ...APPT_CARD_BASE,
    position: "absolute",
    top: (top / 60) * HOUR_HEIGHT,
    height: (durationMin / 60) * HOUR_HEIGHT - 3,
    left: 2,
    right: 2,
    background: C.amberSoft,
    border: `1px dashed ${C.amberInk}`,
  };
  return (
    <div style={style}>
      <div className="text-xs font-semibold truncate" style={{ color: C.amberInk }}>
        {req.patient_name}
      </div>
      <div className="text-[11px] truncate" style={{ color: C.amberText }}>
        {req.appt_type_name} · awaiting confirmation
      </div>
      <div className="text-[11px]" style={{ color: C.amberText }}>
        {fmtClock(req.start_at)}
      </div>
    </div>
  );
}

function BlockedCard({ block }) {
  const top = Math.max(0, minutesFromGridStart(block.start_at));
  const durationMin = Math.max(
    15,
    (new Date(asUtcIso(block.end_at)) - new Date(asUtcIso(block.start_at))) / 60000
  );
  const style = {
    position: "absolute",
    top: (top / 60) * HOUR_HEIGHT,
    height: (durationMin / 60) * HOUR_HEIGHT - 3,
    left: 2,
    right: 2,
    borderRadius: 10,
    background: "repeating-linear-gradient(45deg, #F1F5F4, #F1F5F4 6px, #E7EDEC 6px, #E7EDEC 12px)",
    border: `1px solid ${C.line}`,
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
  };
  return (
    <div style={style}>
      <span className="text-[11px] font-medium" style={{ color: C.muted }}>
        Blocked
      </span>
    </div>
  );
}

function DayGrid({ data }) {
  const [nowFrac, setNowFrac] = useState(practiceNowHourFraction());
  const isToday = data.date === todayIso();

  useEffect(() => {
    if (!isToday) return;
    const id = setInterval(() => setNowFrac(practiceNowHourFraction()), 60000);
    return () => clearInterval(id);
  }, [isToday]);

  const showNowLine = isToday && nowFrac >= GRID_START_HOUR && nowFrac <= HOURS[HOURS.length - 1] + 1;
  const nowTop = ((nowFrac - GRID_START_HOUR) * 60 / 60) * HOUR_HEIGHT;

  const byProvider = useMemo(() => {
    const m = {};
    for (const p of data.providers) m[p.id] = { appts: [], pending: [], blocked: [] };
    for (const a of data.appointments) m[a.provider_id]?.appts.push(a);
    for (const r of data.pending_requests) m[r.provider_id]?.pending.push(r);
    for (const b of data.blocked) m[b.provider_id]?.blocked.push(b);
    return m;
  }, [data]);

  return (
    <Card>
      <div className="px-5 py-3 flex items-center justify-between gap-3 flex-wrap" style={{ borderBottom: `1px solid ${C.line}` }}>
        <h2 className="text-sm font-semibold" style={{ color: C.ink }}>
          {fmtDayHeading(data.date)} · by operatory
        </h2>
        <div className="flex items-center gap-4 text-xs" style={{ color: C.muted }}>
          <span className="flex items-center gap-1.5">
            <span className="inline-block w-2.5 h-2.5 rounded-sm" style={{ background: C.mint, border: `1px solid ${C.line}` }} />
            Booked
          </span>
          <span className="flex items-center gap-1.5">
            <span className="inline-block w-2.5 h-2.5 rounded-sm" style={{ background: C.amberSoft, border: `1px dashed ${C.amberInk}` }} />
            Awaiting confirmation
          </span>
          <span className="flex items-center gap-1.5">
            <span className="inline-block w-2.5 h-2.5 rounded-sm" style={{ background: C.rustSoft, border: `1px solid ${C.rust}` }} />
            Emergency
          </span>
          <span className="flex items-center gap-1.5">
            <span className="px-1 rounded text-[10px] font-semibold" style={{ background: C.amberSoft, color: C.amberInk }}>
              +N
            </span>
            Other codes mentioned in the call — hover for detail
          </span>
        </div>
      </div>
      <div className="overflow-x-auto">
        <div
          className="grid"
          style={{ gridTemplateColumns: `56px repeat(${data.providers.length}, minmax(170px, 1fr))`, minWidth: 56 + data.providers.length * 170 }}
        >
          <div />
          {data.providers.map((p) => (
            <div key={p.id} className="px-3 py-2 text-sm font-semibold" style={{ borderLeft: `1px solid ${C.line}`, color: C.ink }}>
              {p.name}
              <div className="text-[11px] font-normal" style={{ color: C.muted }}>
                {p.credential} · {p.specialization || "General"}
              </div>
            </div>
          ))}

          <div style={{ position: "relative", height: HOURS.length * HOUR_HEIGHT }}>
            {HOURS.map((h, i) => (
              <div
                key={h}
                className="text-[11px] pr-2 text-right"
                style={{ position: "absolute", top: i * HOUR_HEIGHT - 6, right: 0, color: C.muted }}
              >
                {fmtHourLabel(h)}
              </div>
            ))}
          </div>
          {data.providers.map((p) => (
            <div
              key={p.id}
              style={{ position: "relative", height: HOURS.length * HOUR_HEIGHT, borderLeft: `1px solid ${C.line}` }}
            >
              {HOURS.map((h, i) => (
                <div
                  key={h}
                  style={{ position: "absolute", top: i * HOUR_HEIGHT, left: 0, right: 0, borderTop: `1px solid ${C.line}`, height: HOUR_HEIGHT }}
                />
              ))}
              {byProvider[p.id]?.blocked.map((b, i) => <BlockedCard key={i} block={b} />)}
              {byProvider[p.id]?.appts.map((a) => <AppointmentCard key={a.id} appt={a} />)}
              {byProvider[p.id]?.pending.map((r) => <PendingCard key={r.id} req={r} />)}
              {showNowLine && (
                <div style={{ position: "absolute", top: nowTop, left: 0, right: 0, zIndex: 5 }}>
                  <div style={{ height: 1.5, background: C.rust }} />
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </Card>
  );
}

function WeekMonthSummary({ view, anchorDate, onPickDay }) {
  const [counts, setCounts] = useState(null);

  const range = useMemo(() => {
    if (view === "week") {
      const from = startOfWeek(anchorDate);
      return { from, to: addDays(from, 6) };
    }
    const from = startOfMonth(anchorDate);
    return { from, to: addDays(from, daysInMonth(from) - 1) };
  }, [view, anchorDate]);

  useEffect(() => {
    let cancelled = false;
    const load = () => api.getCalendarSummary(range.from, range.to).then((rows) => !cancelled && setCounts(rows));
    load();
    const id = setInterval(load, 30000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [range.from, range.to]);

  if (!counts) return <Card><div className="p-8 text-sm text-center" style={{ color: C.muted }}>Loading…</div></Card>;

  const byDate = Object.fromEntries(counts.map((c) => [c.date, c.count]));
  const maxCount = Math.max(1, ...counts.map((c) => c.count));

  if (view === "week") {
    return (
      <Card>
        <div className="grid grid-cols-7" style={{ minWidth: 700 }}>
          {counts.map((c) => (
            <button
              key={c.date}
              onClick={() => onPickDay(c.date)}
              className="text-left px-4 py-5 focus:outline-none"
              style={{
                borderLeft: `1px solid ${C.line}`,
                background: c.date === todayIso() ? C.mintPale : C.white,
              }}
            >
              <div className="text-xs font-semibold uppercase tracking-wide" style={{ color: C.muted }}>
                {fmtDayShort(c.date)}
              </div>
              <div className="text-2xl font-semibold mt-2 tabular-nums" style={{ color: C.ink }}>
                {c.count}
              </div>
              <div className="text-[11px] mt-0.5" style={{ color: C.muted }}>
                appointment{c.count === 1 ? "" : "s"}
              </div>
            </button>
          ))}
        </div>
      </Card>
    );
  }

  // Month view: a standard Sun-first grid, with counts as a small bar under each day number.
  const first = startOfMonth(anchorDate);
  const leadingBlanks = new Date(`${first}T00:00:00Z`).getUTCDay();
  const totalDays = daysInMonth(anchorDate);
  const cells = [...Array(leadingBlanks).fill(null), ...counts.map((c) => c.date)];
  while (cells.length % 7 !== 0) cells.push(null);

  return (
    <Card>
      <div className="grid grid-cols-7 text-[11px] font-semibold uppercase tracking-wide px-1 pt-3" style={{ color: C.muted }}>
        {["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((d) => (
          <div key={d} className="px-3 py-1">
            {d}
          </div>
        ))}
      </div>
      <div className="grid grid-cols-7">
        {cells.map((date, i) =>
          date ? (
            <button
              key={date}
              onClick={() => onPickDay(date)}
              className="text-left px-3 py-3 focus:outline-none"
              style={{ border: `1px solid ${C.line}`, background: date === todayIso() ? C.mintPale : C.white, minHeight: 74 }}
            >
              <div className="text-sm font-semibold" style={{ color: C.ink }}>
                {Number(date.slice(8, 10))}
              </div>
              {byDate[date] > 0 && (
                <div className="mt-1.5 flex items-center gap-1">
                  <div className="h-1.5 rounded-full flex-1" style={{ background: C.line }}>
                    <div
                      className="h-1.5 rounded-full"
                      style={{ width: `${Math.min(100, (byDate[date] / maxCount) * 100)}%`, background: C.teal }}
                    />
                  </div>
                  <span className="text-[10px] tabular-nums" style={{ color: C.muted }}>
                    {byDate[date]}
                  </span>
                </div>
              )}
            </button>
          ) : (
            <div key={`blank-${i}`} style={{ border: `1px solid ${C.line}`, background: C.surface, minHeight: 74 }} />
          )
        )}
      </div>
    </Card>
  );
}

export default function CalendarScreen({ onNavigate }) {
  const [date, setDate] = useState(todayIso());
  const [view, setView] = useState("day");
  const [data, setData] = useState(null);
  const [apptTypes, setApptTypes] = useState([]);

  useEffect(() => {
    if (view !== "day") return;
    let cancelled = false;
    const load = () => api.getCalendar(date).then((d) => !cancelled && setData(d));
    load();
    const id = setInterval(load, 8000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [date, view]);

  useEffect(() => {
    api.listAppointmentTypes().then(setApptTypes);
  }, []);

  const step = (n) => {
    if (view === "month") {
      const [y, m] = date.split("-").map(Number);
      setDate(new Date(Date.UTC(y, m - 1 + n, 1)).toISOString().slice(0, 10));
    } else if (view === "week") {
      setDate(addDays(date, n * 7));
    } else {
      setDate(addDays(date, n));
    }
  };

  const recentBookings = useMemo(() => {
    if (!data) return [];
    const cutoffMs = Date.now() - 24 * 60 * 60 * 1000;
    return [...data.appointments]
      .filter((a) => a.created_at && new Date(asUtcIso(a.created_at)).getTime() >= cutoffMs)
      .sort((a, b) => (a.created_at < b.created_at ? 1 : -1))
      .slice(0, 4);
  }, [data]);

  return (
    <div className="space-y-5">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight" style={{ color: C.ink }}>
            Calendar
          </h1>
          <p className="text-sm mt-1" style={{ color: C.muted }}>
            Meridian Dental Brookline · {fmtDayHeading(date)}
            {data && view === "day"
              ? ` · SquawkVoice booked ${data.stats.appointments_total} of today's appointments`
              : ""}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Btn small onClick={() => step(-1)} icon={ChevronLeft} />
          <Btn small onClick={() => setDate(todayIso())}>
            Today
          </Btn>
          <Btn small onClick={() => step(1)} icon={ChevronRight} />
          <div className="flex rounded-lg overflow-hidden" style={{ border: `1px solid ${C.line}` }}>
            {["day", "week", "month"].map((v) => (
              <button
                key={v}
                onClick={() => setView(v)}
                className="text-sm px-3 py-2 capitalize"
                style={{ background: view === v ? C.ink : C.white, color: view === v ? C.white : C.text }}
              >
                {v}
              </button>
            ))}
          </div>
        </div>
      </div>

      {view === "day" && data && recentBookings.length > 0 && (
        <Card style={{ borderLeft: `4px solid ${C.teal}`, background: C.mintPale }}>
          <div className="px-5 py-3 flex items-center gap-4 flex-wrap">
            <div className="flex items-center gap-2 shrink-0">
              <span className="w-2 h-2 rounded-full" style={{ background: C.teal }} />
              <span className="text-xs font-semibold uppercase tracking-wide" style={{ color: C.teal }}>
                Booked by agent
              </span>
            </div>
            <div className="flex items-center gap-4 flex-wrap flex-1">
              {recentBookings.map((a) => (
                <div key={a.id} className="text-xs" style={{ color: C.text }}>
                  <span className="font-semibold">{a.patient_name}</span> {a.appt_type_name} ·{" "}
                  {fmtClock(a.start_at)}, {data.providers.find((p) => p.id === a.provider_id)?.name}{" "}
                  <span style={{ color: C.muted }}>{fmtAgoReal(a.created_at)}</span>
                </div>
              ))}
            </div>
          </div>
        </Card>
      )}

      <div className="grid gap-5" style={{ gridTemplateColumns: "minmax(0,1fr) 300px" }}>
        <div className="min-w-0">
          {view === "day" ? (
            data ? (
              <DayGrid data={data} />
            ) : (
              <Card>
                <div className="p-10 text-sm text-center" style={{ color: C.muted }}>
                  Loading…
                </div>
              </Card>
            )
          ) : (
            <WeekMonthSummary
              view={view}
              anchorDate={date}
              onPickDay={(d) => {
                setDate(d);
                setView("day");
              }}
            />
          )}
        </div>

        <div className="space-y-5">
          {view === "day" && data && (
            <Card>
              <div className="px-4 py-3" style={{ borderBottom: `1px solid ${C.line}` }}>
                <h3 className="text-xs font-semibold uppercase tracking-wide" style={{ color: C.muted }}>
                  Today at a glance
                </h3>
              </div>
              <div className="px-4 py-3 space-y-2.5">
                {[
                  ["Appointments", data.stats.appointments_total],
                  ["Awaiting confirmation", data.stats.unconfirmed],
                  ["Open chair time", `${(data.stats.open_chair_minutes / 60).toFixed(1)} hrs`],
                ].map(([label, value]) => (
                  <div key={label} className="flex items-center justify-between text-sm">
                    <span style={{ color: C.muted }}>{label}</span>
                    <span className="font-semibold tabular-nums" style={{ color: C.ink }}>
                      {value}
                    </span>
                  </div>
                ))}
                <div>
                  <div className="flex items-center justify-between text-sm mb-1">
                    <span style={{ color: C.muted }}>Chair utilization</span>
                    <span className="font-semibold tabular-nums" style={{ color: C.ink }}>
                      {data.stats.chair_utilization_pct}%
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full" style={{ background: C.line }}>
                    <div
                      className="h-1.5 rounded-full"
                      style={{ width: `${Math.min(100, data.stats.chair_utilization_pct)}%`, background: C.teal }}
                    />
                  </div>
                </div>
              </div>
            </Card>
          )}

          {view === "day" && data && data.pending_requests.length > 0 && (
            <Card style={{ border: `1px solid #F0DCA8`, background: C.amberSoft }}>
              <div className="px-4 py-3 flex items-center gap-1.5" style={{ borderBottom: "1px solid #F0DCA8" }}>
                <AlertTriangle size={13} style={{ color: C.amberInk }} />
                <h3 className="text-xs font-semibold uppercase tracking-wide" style={{ color: C.amberInk }}>
                  Awaiting confirmation
                </h3>
              </div>
              <div>
                {data.pending_requests.map((r, i) => (
                  <div
                    key={r.id}
                    className="px-4 py-3 flex items-start justify-between gap-2"
                    style={{ borderTop: i ? "1px solid #F0DCA8" : "none", background: C.white }}
                  >
                    <div className="min-w-0">
                      <div className="text-sm font-semibold" style={{ color: C.text }}>
                        {r.patient_name}
                      </div>
                      <div className="text-xs mt-0.5" style={{ color: C.muted }}>
                        {r.appt_type_name} · {fmtClock(r.start_at)} with{" "}
                        {data.providers.find((p) => p.id === r.provider_id)?.name}
                      </div>
                    </div>
                    <button
                      title="Dismiss (mark expired)"
                      onClick={() => api.dismissPendingRequest(r.provider_id, r.id).then(() =>
                        setData((d) => ({ ...d, pending_requests: d.pending_requests.filter((x) => x.id !== r.id) }))
                      )}
                      className="shrink-0 p-1 rounded focus:outline-none"
                      style={{ color: C.muted }}
                    >
                      <X size={14} />
                    </button>
                  </div>
                ))}
              </div>
            </Card>
          )}

          <Card>
            <div className="px-4 py-3 flex items-center justify-between" style={{ borderBottom: `1px solid ${C.line}` }}>
              <h3 className="text-xs font-semibold uppercase tracking-wide" style={{ color: C.muted }}>
                Agent booking rules
              </h3>
            </div>
            <div className="px-4 py-3 space-y-2.5">
              {apptTypes.map((t) => (
                <div key={t.code} className="flex items-center justify-between gap-2 text-xs">
                  <span className="min-w-0 truncate" style={{ color: C.text }}>
                    {t.name}
                    {!!t.is_urgent_slot && <span style={{ color: C.rust }}> · urgent</span>}
                  </span>
                  <Pill tone={t.agent_may_book ? "good" : "warn"}>
                    {t.agent_may_book ? "Agent books directly" : "Needs provider OK"}
                  </Pill>
                </div>
              ))}
              {onNavigate && (
                <button
                  onClick={() => onNavigate("agents")}
                  className="text-xs underline pt-1"
                  style={{ color: C.teal }}
                >
                  Edit booking rules →
                </button>
              )}
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
