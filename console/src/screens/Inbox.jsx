import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Phone } from "lucide-react";
import { api } from "../api";
import { AGENT_LABEL, AGENT_TONE, C } from "../theme";
import { formatPracticeLocal } from "../time";
import { Card, CardHead, Pill } from "../components/primitives";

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

// conversations.started_at/ended_at are practice-local naive timestamps (see store.py's
// create_conversation/end_conversation — fixed to use practice_now(), not the server's own UTC
// clock), so this needs the naive-local parser, not the UTC-assuming one.
const fmtTime = formatPracticeLocal;

export default function Inbox() {
  const [conversations, setConversations] = useState([]);
  const [needsHuman, setNeedsHuman] = useState(false);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [showRaw, setShowRaw] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const load = () =>
      api
        .listConversations(needsHuman ? { needs_human: true } : {})
        .then((rows) => !cancelled && setConversations(rows));
    load();
    const id = setInterval(load, 3000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [needsHuman]);

  const selected = selectedId || conversations[0]?.id;

  useEffect(() => {
    if (!selected) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    const load = () => api.getConversation(selected).then((d) => !cancelled && setDetail(d));
    load();
    const id = setInterval(load, 2000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [selected]);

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

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-2 text-sm" style={{ color: C.text }}>
          <input
            type="checkbox"
            checked={needsHuman}
            onChange={(e) => setNeedsHuman(e.target.checked)}
            className="w-4 h-4"
          />
          Needs a human only
        </label>
      </div>
      <div className="grid gap-5" style={{ gridTemplateColumns: "minmax(0,340px) minmax(0,1fr)" }}>
        <Card className="self-start">
          {conversations.length === 0 && (
            <div className="px-5 py-10 text-sm text-center" style={{ color: C.muted }}>
              No conversations yet. Start a test call to see one appear here.
            </div>
          )}
          {conversations.map((c, i) => (
            <button
              key={c.id}
              onClick={() => setSelectedId(c.id)}
              className="w-full text-left px-4 py-3 focus:outline-none relative"
              style={{
                borderTop: i ? `1px solid ${C.line}` : "none",
                background: c.id === selected ? C.mint : "transparent",
              }}
            >
              {c.needs_human ? (
                <span className="absolute left-0 top-0 bottom-0 w-[3px]" style={{ background: C.teal }} />
              ) : null}
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-medium truncate font-mono" style={{ color: C.text }}>
                  {c.id}
                </span>
                {c.outcome && <Pill tone={OUTCOME_TONE[c.outcome] || "neutral"}>{OUTCOME_LABEL[c.outcome] || c.outcome}</Pill>}
              </div>
              <div className="text-xs mt-1.5 flex items-center gap-2" style={{ color: C.muted }}>
                <Phone size={12} />
                voice
                <span>·</span>
                {fmtTime(c.started_at)}
                {!c.ended_at && <Pill tone="warn">In progress</Pill>}
              </div>
            </button>
          ))}
        </Card>

        {detail ? (
          <Card>
            <CardHead
              title={detail.id}
              sub={`voice · started ${fmtTime(detail.started_at)}${detail.ended_at ? ` · ended ${fmtTime(detail.ended_at)}` : ""}`}
              right={detail.outcome && <Pill tone={OUTCOME_TONE[detail.outcome] || "neutral"}>{OUTCOME_LABEL[detail.outcome] || detail.outcome}</Pill>}
            />
            <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,320px)" }}>
              <div className="px-5 py-4 space-y-3 max-h-[560px] overflow-y-auto">
                {detail.turns.length === 0 && (
                  <div className="text-sm" style={{ color: C.muted }}>
                    Waiting for the first turn…
                  </div>
                )}
                {detail.turns.map((t) => (
                  <div key={t.id}>
                    <div className={t.speaker === "agent" ? "flex justify-start" : "flex justify-end"}>
                      <div
                        className="max-w-[85%] rounded-xl px-3.5 py-2.5 text-sm whitespace-pre-line"
                        style={{
                          background: t.speaker === "agent" ? C.mint : C.mintPale,
                          border: `1px solid ${C.line}`,
                          color: C.text,
                        }}
                      >
                        <div
                          className="text-xs font-semibold mb-1 flex items-center gap-2"
                          style={{ color: t.speaker === "agent" ? C.teal : C.muted }}
                        >
                          {t.speaker === "agent" ? (
                            <Pill tone={AGENT_TONE[t.agent] || "neutral"}>{AGENT_LABEL[t.agent] || t.agent}</Pill>
                          ) : (
                            "Caller"
                          )}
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
              <div className="px-5 py-4" style={{ borderLeft: `1px solid ${C.line}`, background: C.mintPale }}>
                <div className="flex items-center justify-between mb-3">
                  <h3 className="text-xs font-semibold uppercase tracking-wide" style={{ color: C.muted }}>
                    What the agent did
                  </h3>
                  <button
                    onClick={() => setShowRaw((v) => !v)}
                    className="text-xs underline"
                    style={{ color: C.muted }}
                  >
                    {showRaw ? "Hide raw trace" : "Show raw trace"}
                  </button>
                </div>
                <div className="space-y-3">
                  {detail.actions.map((a) => (
                    <div key={a.id} className="flex gap-2.5">
                      <div
                        className="mt-0.5 w-5 h-5 rounded-full flex items-center justify-center shrink-0"
                        style={{ background: a.result_status === "ok" ? C.okBg : C.rustSoft }}
                      >
                        {a.result_status === "ok" ? (
                          <Check size={12} style={{ color: C.okFg }} />
                        ) : (
                          <AlertTriangle size={12} style={{ color: C.rust }} />
                        )}
                      </div>
                      <div className="min-w-0">
                        <div className="text-sm font-medium font-mono" style={{ color: C.text }}>
                          {a.tool}
                        </div>
                        <div className="text-xs mt-0.5 leading-snug" style={{ color: C.muted }}>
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
                  {detail.actions.length === 0 && (
                    <div className="text-sm" style={{ color: C.muted }}>
                      No actions yet.
                    </div>
                  )}
                </div>
              </div>
            </div>
          </Card>
        ) : (
          <Card>
            <div className="p-10 text-center text-sm" style={{ color: C.muted }}>
              Select a conversation.
            </div>
          </Card>
        )}
      </div>
    </div>
  );
}
