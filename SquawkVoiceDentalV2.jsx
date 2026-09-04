import React, { useState, useMemo } from "react";
import {
  LayoutGrid, Inbox as InboxIcon, Bot, Building2, Search, ChevronRight, Phone, MessageSquare,
  Mail, Globe, PhoneMissed, AlertTriangle, Check, ArrowUpRight, ArrowDownRight, Play,
  Settings2, Stethoscope, Radio, Plus, X, CircleDot, ShieldCheck, RefreshCw, Send, Pencil, Trash2
} from "lucide-react";

/* ────────────────────────────────────────────────────────────────
   SquawkVoice Dental — Console prototype v2 (LiveKit architecture)
   Screens: Console · Inbox (voice/SMS/email/chat) · Agents · Locations (+wizard)
   Data is representative, chosen to show the states that matter.
   ──────────────────────────────────────────────────────────────── */

const C = {
  ink: "#0D3B3E", inkSoft: "#14504F", teal: "#1B6B6F", mint: "#EAF2F1", mintPale: "#F4F9F8",
  surface: "#F7FAFA", line: "#DCE8E7", text: "#12211F", muted: "#6B807E",
  amber: "#F0A202", amberSoft: "#FDF0D2", amberInk: "#7A5306", amberText: "#5C4A1E",
  rust: "#B4472F", rustSoft: "#FBEDE9", okFg: "#1F6B4E", okBg: "#E3F1EC", white: "#FFFFFF",
};
const HOURS = ["7a","8a","9a","10a","11a","12p","1p","2p","3p","4p","5p","6p","7p","8p"];
const seeded = (a, b) => { const x = Math.sin(a * 127.1 + b * 311.7) * 43758.5453; return x - Math.floor(x); };

const LOCATIONS = [
  { id: 1, name: "Brookline",     city: "Brookline, MA",  pms: "Open Dental", pmsOk: true,  ops: 6, answered: 0.97, booked: 41, prod: 38400, tier: "Front Office", agent: "live",        did: "(617) 555-0141", sms: true,  email: "frontdesk-brookline@meridiandental.com", chat: true,  status: "Live" },
  { id: 2, name: "Newton Centre", city: "Newton, MA",     pms: "Open Dental", pmsOk: true,  ops: 5, answered: 0.95, booked: 36, prod: 33100, tier: "Front Office", agent: "live",        did: "(617) 555-0162", sms: true,  email: "frontdesk-newton@meridiandental.com",    chat: true,  status: "Live" },
  { id: 3, name: "Quincy Shore",  city: "Quincy, MA",     pms: "Open Dental", pmsOk: true,  ops: 4, answered: 0.94, booked: 29, prod: 26900, tier: "Front Desk",  agent: "live",        did: "(617) 555-0188", sms: true,  email: null, chat: false, status: "Live" },
  { id: 4, name: "Somerville",    city: "Somerville, MA", pms: "Open Dental", pmsOk: true,  ops: 5, answered: 0.92, booked: 31, prod: 28200, tier: "Front Desk",  agent: "live",        did: "(617) 555-0104", sms: true,  email: null, chat: false, status: "Live" },
  { id: 5, name: "Waltham Main",  city: "Waltham, MA",    pms: "Open Dental", pmsOk: false, ops: 6, answered: 0.91, booked: 33, prod: 30500, tier: "Front Desk",  agent: "live",        did: "(781) 555-0119", sms: true,  email: null, chat: false, status: "Live" },
  { id: 6, name: "Dedham",        city: "Dedham, MA",     pms: "Open Dental", pmsOk: true,  ops: 4, answered: 0.89, booked: 24, prod: 21800, tier: "Front Desk",  agent: "live",        did: "(781) 555-0177", sms: true,  email: null, chat: false, status: "Live" },
  { id: 7, name: "Malden Square", city: "Malden, MA",     pms: "Open Dental", pmsOk: true,  ops: 4, answered: 0.88, booked: 22, prod: 19400, tier: "Front Desk",  agent: "live",        did: "(781) 555-0133", sms: true,  email: null, chat: false, status: "Live" },
  { id: 8, name: "Braintree",     city: "Braintree, MA",  pms: "Open Dental", pmsOk: true,  ops: 5, answered: 0.86, booked: 25, prod: 22600, tier: "Front Desk",  agent: "live",        did: "(781) 555-0150", sms: true,  email: null, chat: false, status: "Live" },
  { id: 9, name: "Revere Beach",  city: "Revere, MA",     pms: "Open Dental", pmsOk: true,  ops: 3, answered: 0.71, booked: 12, prod: 9800,  tier: "Cover",       agent: "after-hours", did: "(781) 555-0196", sms: false, email: null, chat: false, status: "Live" },
  { id: 10, name: "Lynn Union",   city: "Lynn, MA",       pms: "Open Dental", pmsOk: true,  ops: 3, answered: 0.68, booked: 11, prod: 8900,  tier: "Cover",       agent: "after-hours", did: "(781) 555-0122", sms: false, email: null, chat: false, status: "Live" },
  { id: 11, name: "Peabody North",city: "Peabody, MA",    pms: "Eaglesoft",   pmsOk: false, ops: 4, answered: 0,    booked: 0,  prod: 0,     tier: "—",           agent: "not-connected", did: "(978) 555-0108", sms: false, email: null, chat: false, status: "Onboarding · step 3 of 5" },
];

function coverage(loc, h) {
  const open = h >= 1 && h <= 11;
  if (loc.agent === "not-connected") return open ? "human" : "closed";
  if (!open) return "ai";
  const r = seeded(loc.id, h);
  if (loc.answered < 0.75) return r < 0.42 ? "missed" : r < 0.62 ? "ai" : "human";
  if (h === 5 || h === 6) return r < 0.7 ? "ai" : "human";
  return r < 0.38 ? "ai" : r < 0.94 ? "human" : "missed";
}
const COV = { ai: [C.teal, "Agent answered"], human: [C.mint, "Front desk answered"], missed: [C.rust, "Rang out"], closed: ["#F0F4F3", "Closed, no coverage"] };

const CONVS = [
  { id: "v1", ch: "voice", loc: "Revere Beach", time: "7:42 pm", dur: "4m 12s", caller: "Marisol V.", intent: "New patient — toothache", outcome: "booked", value: 1180, needsHuman: false,
    turns: [
      ["agent", "Thanks for calling Meridian Dental Revere Beach. This is the after-hours line — I can help you book. What's going on?"],
      ["caller", "I've had a bad toothache on the lower right for two days. It's keeping me up."],
      ["agent", "That sounds miserable, I'm sorry. Any facial swelling, fever, or trouble swallowing?"],
      ["caller", "No swelling. Just the pain."],
      ["agent", "Okay — that's urgent but not an emergency, so I can get you in tomorrow rather than sending you to the ER. Have you been to any Meridian location before?"],
      ["caller", "No, first time."],
      ["agent", "Got it. Do you have dental insurance you'd like me to check?"],
      ["caller", "Delta Dental PPO."],
      ["agent", "We're in network with Delta PPO here. I have a limited exam with Dr. Okafor tomorrow at 8:40 am, or 1:20 pm. Which works?"],
      ["caller", "8:40 is better."],
      ["agent", "Booked. You'll get a text with the address and the new-patient forms. If the pain gets worse overnight or you notice swelling, call back and press 9."],
    ],
    triage: { afterTurn: 3, level: "URGENT", rule: "llm · pain, no airway signs" },
    actions: [
      ["Urgency classified", "URGENT — pain without airway signs. Booked into urgent slot; practice manager texted.", "ok"],
      ["Patient created", "Vega, Marisol — new record #48117", "ok"],
      ["Insurance", "Delta Dental PPO — in network at Revere Beach", "ok"],
      ["Appointment written", "Tomorrow 8:40 am · D0140 Limited exam · Dr. Okafor · Op 2", "ok", "AptNum 90311"],
      ["SMS sent", "Template new_patient_forms → (617) ••• 4410", "ok"],
      ["Commlog written", "Summary added to patient record", "ok"],
    ] },
  { id: "s1", ch: "sms", loc: "Waltham Main", time: "12:18 pm", dur: "6 msgs", caller: "Dennis W.", intent: "Reschedule hygiene", outcome: "rescheduled", value: 210, needsHuman: false,
    turns: [
      ["caller", "Hi I need to move my cleaning on Thursday"],
      ["agent", "Happy to help. Can you reply with your date of birth so I can find the appointment?"],
      ["caller", "03/04/1978"],
      ["agent", "Thanks Dennis — found your cleaning with Kayla on Thu the 4th at 3:00 pm. I can offer Tue the 9th at 4:20 pm or Thu the 11th at 5:00 pm. Which works?"],
      ["caller", "Thursday 11th"],
      ["agent", "Done — Thu the 11th at 5:00 pm with Kayla at Waltham Main, 400 Moody St. Reply C to confirm or R to change."],
    ],
    actions: [
      ["Patient matched", "Whorley, Dennis — #21094 (DOB confirmed)", "ok"],
      ["Appointment moved", "Thu 4th 3:00 pm → Thu 11th 5:00 pm · D1110 · Kayla R, RDH", "ok", "AptNum 88712"],
      ["Slot released", "Thu 4th 3:00 pm returned to schedule", "ok"],
    ] },
  { id: "e1", ch: "email", loc: "Brookline", time: "9:51 am", dur: "2 msgs", caller: "a.chen@…", intent: "Cost of a crown, no insurance", outcome: "draft", value: 0, needsHuman: true,
    turns: [
      ["caller", "Hi, I'm not insured and need a crown on a back tooth. Roughly how much would that be at your Brookline office, and do you offer any payment plans? I think I might also need a root canal. Thanks, Alicia"],
    ],
    draft: "Hi Alicia,\n\nThanks for reaching out to Meridian Dental Brookline. For patients without insurance, a porcelain crown here typically runs between $1,150 and $1,400 depending on the tooth and whether a build-up is needed. If a root canal is also required, the total changes quite a bit, so I'd like to have Renata, our treatment coordinator, give you an accurate figure rather than an estimate.\n\nWe do offer CareCredit and an in-house membership plan that takes about 20% off restorative work. Would a call from Renata tomorrow morning or afternoon suit you better?\n\nWarm regards,\nThe front desk team, Meridian Dental Brookline",
    actions: [
      ["Fee schedule read", "D2740 crown — Brookline UCR $1,150–$1,400", "ok"],
      ["Escalation", "Root canal mentioned → treatment coordinator callback rule. Draft held for approval.", "warn"],
    ] },
  { id: "v2", ch: "voice", loc: "Braintree", time: "Yesterday 5:55 pm", dur: "1m 08s", caller: "Unknown", intent: "Facial swelling", outcome: "escalated", value: 0, needsHuman: false,
    turns: [
      ["caller", "The left side of my face is swollen up and it hurts to swallow."],
      ["agent", "I'm connecting you to a clinician right now. Please stay on the line."],
    ],
    triage: { afterTurn: 0, level: "EMERGENT", rule: "rule: airway — swelling + difficulty swallowing" },
    actions: [
      ["Urgency classified", "EMERGENT — rule 'airway'. Booking tools disabled for this call.", "bad"],
      ["Warm transfer", "On-call clinical line answered in 11 s. Context briefed. Caller connected.", "ok"],
      ["Staff alerted", "SMS to practice manager and Dr. Halvorsen", "ok"],
    ] },
  { id: "c1", ch: "chat", loc: "Newton Centre", time: "Yesterday 3:12 pm", dur: "9 msgs", caller: "Website visitor", intent: "New patient cleaning", outcome: "booked", value: 380, needsHuman: false,
    turns: [
      ["caller", "do you take kids? need cleanings for 2"],
      ["agent", "We do — Newton Centre sees children from age 3. I can book two cleanings back to back. What are their first names and ages?"],
      ["caller", "Maya 7 and Leo 5"],
      ["agent", "Great. I have Sat the 13th at 9:00 and 9:40 am with Priya, or Wed the 17th at 3:30 and 4:10 pm. Which is better?"],
      ["caller", "saturday"],
      ["agent", "Booked both for Sat the 13th. I'll need a parent's name, date of birth and a mobile number to finish the records — can you share those?"],
    ],
    actions: [
      ["Patients created", "Two child records under guardian", "ok"],
      ["Appointments written", "Sat 13th 9:00 & 9:40 am · D1120 · Priya S, RDH", "ok", "AptNum 90402, 90403"],
      ["SMS sent", "booking_confirmation → guardian mobile", "ok"],
    ] },
];

const CH_ICON = { voice: Phone, sms: MessageSquare, email: Mail, chat: Globe };
const CH_LABEL = { voice: "Voice", sms: "SMS", email: "Email", chat: "Chat" };

const APPT = [
  { code: "D0150", name: "Comprehensive exam — new patient", mins: 60, ops: "Any", prov: "DDS", on: true },
  { code: "D0140", name: "Limited exam — problem focused", mins: 30, ops: "Any", prov: "DDS", on: true, urgent: true },
  { code: "D1110", name: "Prophylaxis — adult", mins: 60, ops: "Hygiene", prov: "RDH", on: true },
  { code: "D1120", name: "Prophylaxis — child", mins: 40, ops: "Hygiene", prov: "RDH", on: true },
  { code: "D4341", name: "Scaling & root planing — quadrant", mins: 60, ops: "Hygiene", prov: "RDH", on: false },
  { code: "D2740", name: "Crown — porcelain/ceramic", mins: 90, ops: "Restorative", prov: "DDS", on: false },
  { code: "D7140", name: "Extraction — erupted tooth", mins: 45, ops: "Surgical", prov: "DDS", on: false },
];

/* ─── primitives ─── */
const Money = ({ v, k }) => <>{k ? `$${Math.round(v / 1000)}K` : `$${v.toLocaleString()}`}</>;
const tones = { neutral: [C.mint, C.inkSoft], good: [C.okBg, C.okFg], warn: [C.amberSoft, C.amberInk], bad: [C.rustSoft, C.rust], muted: ["#EEF2F1", C.muted] };
const Pill = ({ tone = "neutral", children }) => <span className="text-xs font-semibold px-2 py-0.5 rounded-full whitespace-nowrap" style={{ background: tones[tone][0], color: tones[tone][1] }}>{children}</span>;
const Card = ({ children, style, className = "" }) => <section className={`rounded-xl overflow-hidden ${className}`} style={{ border: `1px solid ${C.line}`, background: C.white, ...style }}>{children}</section>;
const CardHead = ({ title, sub, right }) => (
  <div className="px-5 py-4 flex flex-wrap items-start justify-between gap-3" style={{ borderBottom: `1px solid ${C.line}` }}>
    <div><h2 className="text-base font-semibold" style={{ color: C.ink }}>{title}</h2>{sub && <p className="text-xs mt-0.5" style={{ color: C.muted }}>{sub}</p>}</div>{right}
  </div>
);
const Btn = ({ children, primary, small, onClick, icon: Icon, tone }) => (
  <button onClick={onClick} className={`inline-flex items-center gap-1.5 font-semibold rounded-lg focus:outline-none focus:ring-2 ${small ? "text-xs px-2.5 py-1.5" : "text-sm px-3.5 py-2"}`}
    style={{ background: primary ? (tone === "amber" ? C.amberInk : C.ink) : C.white, color: primary ? C.white : C.ink, border: `1px solid ${primary ? "transparent" : C.line}`, outlineColor: C.teal }}>
    {Icon && <Icon size={small ? 13 : 15} />}{children}
  </button>
);
const Callout = ({ tone = "amber", icon: Icon = AlertTriangle, children, action }) => {
  const bg = tone === "amber" ? C.amberSoft : C.rustSoft, bd = tone === "amber" ? "#F0DCA8" : "#E8CFCC", fg = tone === "amber" ? C.amberText : C.rust;
  return <div className="px-5 py-3 flex items-start gap-2 text-sm" style={{ background: bg, borderTop: `1px solid ${bd}`, color: fg }}><Icon size={16} className="mt-0.5 shrink-0" /><div className="flex-1">{children}</div>{action && <button className="font-semibold underline whitespace-nowrap">{action}</button>}</div>;
};
function Tile({ label, value, sub, delta, accent }) {
  const up = delta > 0;
  return (
    <div className="rounded-xl px-4 py-4 flex-1 min-w-[150px]" style={{ background: accent ? C.ink : C.white, border: `1px solid ${accent ? C.ink : C.line}` }}>
      <div className="text-xs font-semibold tracking-wide uppercase" style={{ color: accent ? "#8FB5B3" : C.muted }}>{label}</div>
      <div className="mt-2 flex items-baseline gap-2"><span className="text-3xl font-semibold tabular-nums" style={{ color: accent ? C.amber : C.ink }}>{value}</span>
        {delta !== undefined && <span className="text-xs font-semibold flex items-center gap-0.5" style={{ color: up ? C.teal : C.rust }}>{up ? <ArrowUpRight size={13} /> : <ArrowDownRight size={13} />}{Math.abs(delta)}%</span>}</div>
      <div className="text-xs mt-1" style={{ color: accent ? "#8FB5B3" : C.muted }}>{sub}</div>
    </div>
  );
}
const Toggle = ({ on, onChange }) => (
  <button onClick={onChange} aria-pressed={on} className="w-10 h-5 rounded-full relative transition-colors focus:outline-none focus:ring-2" style={{ background: on ? C.teal : "#D3DEDD", outlineColor: C.ink }}>
    <span className="absolute top-0.5 w-4 h-4 rounded-full transition-all" style={{ background: C.white, left: on ? 22 : 2 }} />
  </button>
);
const ChannelIcons = ({ loc }) => (
  <span className="inline-flex items-center gap-1.5">
    <Phone size={13} style={{ color: C.teal }} title="Voice" />
    <MessageSquare size={13} style={{ color: loc.sms ? C.teal : "#C5D3D1" }} title={loc.sms ? "SMS on" : "SMS off"} />
    <Mail size={13} style={{ color: loc.email ? C.teal : "#C5D3D1" }} title={loc.email ? loc.email : "No email alias"} />
    <Globe size={13} style={{ color: loc.chat ? C.teal : "#C5D3D1" }} title={loc.chat ? "Chat widget on" : "No chat widget"} />
  </span>
);

/* ─── Console ─── */
function Console({ openLoc }) {
  const live = LOCATIONS.filter(l => l.agent !== "not-connected");
  const ar = live.reduce((a, l) => a + l.answered, 0) / live.length;
  const booked = LOCATIONS.reduce((a, l) => a + l.booked, 0), prod = LOCATIONS.reduce((a, l) => a + l.prod, 0);
  return (
    <div className="space-y-5">
      <Card>
        <CardHead title="Who answered the phone yesterday" sub="Every location, 7 am to 8 pm. One row per office."
          right={<div className="flex flex-wrap items-center gap-4">{Object.entries(COV).map(([k, [c, l]]) => <span key={k} className="flex items-center gap-1.5 text-xs" style={{ color: C.muted }}><span className="w-3 h-3 rounded-sm" style={{ background: c, border: k === "closed" ? `1px solid ${C.line}` : "none" }} />{l}</span>)}</div>} />
        <div className="px-5 py-4 overflow-x-auto"><div style={{ minWidth: 760 }}>
          <div className="flex items-center mb-1.5"><div style={{ width: 132 }} />{HOURS.map(h => <div key={h} className="flex-1 text-center text-xs tabular-nums" style={{ color: C.muted }}>{h}</div>)}</div>
          {LOCATIONS.map(loc => (
            <button key={loc.id} onClick={() => openLoc(loc)} className="flex items-center w-full py-1 rounded-md hover:bg-slate-50 focus:outline-none focus:ring-2" style={{ outlineColor: C.teal }}>
              <div className="text-left pr-3 truncate" style={{ width: 132 }}><span className="text-sm font-medium" style={{ color: loc.agent === "not-connected" ? C.muted : C.text }}>{loc.name}</span></div>
              {HOURS.map((_, h) => { const st = coverage(loc, h); return <div key={h} className="flex-1 px-0.5"><div className="h-6 rounded-sm" title={`${loc.name} · ${HOURS[h]} · ${COV[st][1]}`} style={{ background: COV[st][0], border: st === "closed" ? `1px solid ${C.line}` : "none" }} /></div>; })}
            </button>
          ))}
        </div></div>
        <Callout action="Model the change"><strong>Revere Beach and Lynn Union are on Cover</strong> — the agent only picks up after hours and on overflow. The red between 8 am and 6 pm is the phone ringing out during business hours.</Callout>
      </Card>
      <div className="flex flex-wrap gap-4">
        <Tile label="Answer rate" value={`${Math.round(ar * 100)}%`} sub="10 connected locations" delta={11} />
        <Tile label="Appointments booked" value={booked} sub="By the agent, last 7 days · all channels" delta={18} />
        <Tile label="Production booked" value={<Money v={prod} k />} sub="Scheduled value, last 7 days" delta={22} accent />
        <Tile label="Avg. turn latency" value="0.9s" sub="Voice p50 · p95 1.4s" delta={-8} />
      </div>
      <Card>
        <CardHead title="Locations" right={<span className="text-xs" style={{ color: C.muted }}>Sorted by answer rate</span>} />
        <div className="overflow-x-auto"><table className="w-full text-sm" style={{ minWidth: 760 }}>
          <thead><tr style={{ background: C.mintPale }}>{["Location", "Plan", "Channels", "PMS", "Answer rate", "Booked", "Production", ""].map((h, i) => <th key={h} className={`px-5 py-2.5 text-xs font-semibold uppercase tracking-wide ${i >= 4 && i <= 6 ? "text-right" : "text-left"}`} style={{ color: C.muted }}>{h}</th>)}</tr></thead>
          <tbody>{LOCATIONS.map(loc => { const off = loc.agent === "not-connected"; return (
            <tr key={loc.id} className="hover:bg-slate-50 cursor-pointer" style={{ borderTop: `1px solid ${C.line}` }} onClick={() => openLoc(loc)}>
              <td className="px-5 py-3"><div className="font-medium" style={{ color: off ? C.muted : C.text }}>{loc.name}</div><div className="text-xs" style={{ color: C.muted }}>{loc.city} · {loc.ops} ops</div></td>
              <td className="px-5 py-3">{off ? <Pill tone="bad">Not connected</Pill> : <Pill tone={loc.tier === "Cover" ? "warn" : "neutral"}>{loc.tier}</Pill>}</td>
              <td className="px-5 py-3"><ChannelIcons loc={loc} /></td>
              <td className="px-5 py-3"><span className="inline-flex items-center gap-1.5" style={{ color: loc.pmsOk ? C.muted : C.rust }}><CircleDot size={11} style={{ color: loc.pmsOk ? C.okFg : C.rust }} />{loc.pms}</span></td>
              <td className="px-5 py-3 text-right">{off ? "—" : <div className="flex items-center justify-end gap-2"><div className="w-16 h-1.5 rounded-full overflow-hidden" style={{ background: C.mint }}><div className="h-full rounded-full" style={{ width: `${loc.answered * 100}%`, background: loc.answered < 0.8 ? C.rust : C.teal }} /></div><span className="tabular-nums font-medium" style={{ color: loc.answered < 0.8 ? C.rust : C.text }}>{Math.round(loc.answered * 100)}%</span></div>}</td>
              <td className="px-5 py-3 text-right tabular-nums">{off ? "—" : loc.booked}</td>
              <td className="px-5 py-3 text-right tabular-nums font-medium">{off ? "—" : <Money v={loc.prod} />}</td>
              <td className="px-5 py-3 text-right"><ChevronRight size={16} style={{ color: C.muted }} /></td>
            </tr>); })}</tbody>
        </table></div>
        <Callout tone="rust" icon={PhoneMissed} action="View">
          <strong>Waltham Main:</strong> Open Dental is not responding — eConnector heartbeat missed for 12 minutes. The agent is answering and taking callbacks; it cannot see the schedule. Check that the eConnector service is running on the practice server.
        </Callout>
      </Card>
    </div>
  );
}

/* ─── Inbox ─── */
function Inbox() {
  const [ch, setCh] = useState("all");
  const [needs, setNeeds] = useState(false);
  const [sel, setSel] = useState("v1");
  const [draftState, setDraftState] = useState("pending");
  const list = useMemo(() => CONVS.filter(c => (ch === "all" || c.ch === ch) && (!needs || c.needsHuman)).sort((a, b) => Number(b.needsHuman) - Number(a.needsHuman)), [ch, needs]);
  const conv = CONVS.find(c => c.id === sel) || list[0];
  const outcomeTone = { booked: "good", rescheduled: "good", escalated: "warn", draft: "warn", callback: "warn", abandoned: "muted" };
  const outcomeLabel = { booked: "Booked", rescheduled: "Rescheduled", escalated: "Escalated", draft: "Draft — awaiting approval", callback: "Callback", abandoned: "Abandoned" };
  const Icon = CH_ICON[conv.ch];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        {["all", "voice", "sms", "email", "chat"].map(k => <button key={k} onClick={() => setCh(k)} className="text-sm px-3 py-1.5 rounded-lg font-medium" style={{ background: ch === k ? C.ink : C.white, color: ch === k ? C.white : C.muted, border: `1px solid ${ch === k ? C.ink : C.line}` }}>{k === "all" ? "All channels" : CH_LABEL[k]}</button>)}
        <label className="ml-2 flex items-center gap-2 text-sm" style={{ color: C.text }}><Toggle on={needs} onChange={() => setNeeds(v => !v)} />Needs a human</label>
        <div className="ml-auto flex items-center gap-2 px-3 py-1.5 rounded-lg" style={{ background: C.white, border: `1px solid ${C.line}` }}><Search size={14} style={{ color: C.muted }} /><input placeholder="Search conversations" className="text-sm outline-none w-44" /></div>
      </div>
      <div className="grid gap-5" style={{ gridTemplateColumns: "minmax(0,340px) minmax(0,1fr)" }}>
        <Card className="self-start">
          {list.length === 0 && <div className="px-5 py-10 text-sm text-center" style={{ color: C.muted }}>Nothing needs a human right now.</div>}
          {list.map((c, i) => { const I = CH_ICON[c.ch]; return (
            <button key={c.id} onClick={() => setSel(c.id)} className="w-full text-left px-4 py-3 focus:outline-none relative" style={{ borderTop: i ? `1px solid ${C.line}` : "none", background: c.id === conv.id ? C.mint : "transparent" }}>
              {c.needsHuman && <span className="absolute left-0 top-0 bottom-0 w-[3px]" style={{ background: C.teal }} />}
              <div className="flex items-center justify-between gap-2"><span className="text-sm font-medium truncate" style={{ color: C.text }}>{c.caller}</span><Pill tone={outcomeTone[c.outcome]}>{outcomeLabel[c.outcome].split(" — ")[0]}</Pill></div>
              <div className="text-xs mt-1 truncate" style={{ color: C.muted }}>{c.intent}</div>
              <div className="text-xs mt-1.5 flex items-center gap-2" style={{ color: C.muted }}><I size={12} />{c.loc}<span>·</span>{c.dur}<span>·</span>{c.time}</div>
            </button>); })}
        </Card>
        <Card>
          <CardHead title={`${conv.caller} — ${conv.intent}`} sub={<span className="inline-flex items-center gap-1.5"><Icon size={12} />{CH_LABEL[conv.ch]} · {conv.loc} · {conv.time} · {conv.dur}{conv.ch === "sms" && " · 72-hour window"}</span>}
            right={conv.value > 0 && <div className="text-right"><div className="text-xs" style={{ color: C.muted }}>Production booked</div><div className="text-xl font-semibold tabular-nums" style={{ color: C.ink }}><Money v={conv.value} /></div></div>} />
          <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,300px)" }}>
            <div className="px-5 py-4 space-y-3 max-h-[520px] overflow-y-auto">
              {conv.ch === "voice" && <div className="flex items-center gap-3 rounded-lg px-3 py-2" style={{ background: C.mintPale, border: `1px solid ${C.line}` }}><button className="w-7 h-7 rounded-full flex items-center justify-center" style={{ background: C.ink }}><Play size={13} style={{ color: C.white }} /></button><div className="flex-1 h-1.5 rounded-full" style={{ background: C.mint }}><div className="h-full w-1/3 rounded-full" style={{ background: C.teal }} /></div><span className="text-xs tabular-nums" style={{ color: C.muted }}>{conv.dur}</span></div>}
              {conv.turns.map(([who, t], i) => (
                <React.Fragment key={i}>
                  <div className={who === "agent" ? "flex justify-start" : "flex justify-end"}>
                    <div className="max-w-[85%] rounded-xl px-3.5 py-2.5 text-sm whitespace-pre-line" style={{ background: who === "agent" ? C.mint : C.mintPale, border: `1px solid ${C.line}`, color: C.text }}>
                      <div className="text-xs font-semibold mb-1 flex items-center gap-2" style={{ color: who === "agent" ? C.teal : C.muted }}>{who === "agent" ? "Agent" : conv.ch === "email" ? conv.caller : "Caller"}{conv.ch === "voice" && who === "agent" && <span className="font-normal" style={{ color: "#9AAAA8" }}>0.8s</span>}</div>{t}
                    </div>
                  </div>
                  {conv.triage && conv.triage.afterTurn === i && (
                    <div className="flex items-center gap-2 text-xs px-3 py-1.5 rounded-lg" style={{ background: conv.triage.level === "EMERGENT" ? C.rustSoft : C.amberSoft, color: conv.triage.level === "EMERGENT" ? C.rust : C.amberInk }}>
                      <AlertTriangle size={13} /><strong>Triage: {conv.triage.level}</strong><span>· {conv.triage.rule}</span>
                    </div>
                  )}
                </React.Fragment>
              ))}
              {conv.draft && (
                <div className="rounded-xl p-4" style={{ background: C.amberSoft, border: `1px solid #F0DCA8` }}>
                  <div className="flex items-center justify-between mb-2"><span className="text-xs font-semibold uppercase tracking-wide" style={{ color: C.amberInk }}>Agent draft — {draftState === "pending" ? "awaiting approval" : draftState === "sent" ? "sent" : "discarded"}</span><Pencil size={13} style={{ color: C.amberInk }} /></div>
                  <p className="text-sm whitespace-pre-line" style={{ color: C.text }}>{conv.draft}</p>
                  {draftState === "pending" && <div className="flex gap-2 mt-3"><Btn primary tone="amber" icon={Send} onClick={() => setDraftState("sent")}>Approve and send</Btn><Btn icon={Pencil}>Edit</Btn><Btn icon={Trash2} onClick={() => setDraftState("discarded")}>Discard</Btn></div>}
                </div>
              )}
            </div>
            <div className="px-5 py-4" style={{ borderLeft: `1px solid ${C.line}`, background: C.mintPale }}>
              <h3 className="text-xs font-semibold uppercase tracking-wide mb-3" style={{ color: C.muted }}>What the agent did</h3>
              <div className="space-y-3">{conv.actions.map(([k, v, s, ref], i) => (
                <div key={i} className="flex gap-2.5">
                  <div className="mt-0.5 w-5 h-5 rounded-full flex items-center justify-center shrink-0" style={{ background: s === "ok" ? C.okBg : s === "warn" ? C.amberSoft : C.rustSoft }}>{s === "ok" ? <Check size={12} style={{ color: C.okFg }} /> : <AlertTriangle size={12} style={{ color: s === "warn" ? C.amberInk : C.rust }} />}</div>
                  <div><div className="text-sm font-medium" style={{ color: C.text }}>{k}</div><div className="text-xs mt-0.5 leading-snug" style={{ color: C.muted }}>{v}</div>{ref && <div className="text-xs mt-0.5 font-mono" style={{ color: C.teal }}>{ref}</div>}</div>
                </div>))}</div>
              <div className="mt-5 pt-4 space-y-2" style={{ borderTop: `1px solid ${C.line}` }}>
                <button className="w-full text-sm font-semibold py-2 rounded-lg" style={{ background: C.ink, color: C.white }}>Open in Open Dental</button>
                <button className="w-full text-sm font-semibold py-2 rounded-lg" style={{ border: `1px solid ${C.line}`, color: C.ink }}>Flag for coaching</button>
                {conv.needsHuman && <button className="w-full text-sm font-semibold py-2 rounded-lg" style={{ border: `1px solid ${C.line}`, color: C.ink }}>Resolve</button>}
              </div>
            </div>
          </div>
        </Card>
      </div>
    </div>
  );
}

/* ─── Agents ─── */
function Agents() {
  const [tab, setTab] = useState("booking");
  const [types, setTypes] = useState(APPT);
  const [dirty, setDirty] = useState(false);
  const toggle = code => { setTypes(ts => ts.map(t => t.code === code ? { ...t, on: !t.on } : t)); setDirty(true); };
  const tabs = [["booking", "Booking rules"], ["knowledge", "Knowledge"], ["escalation", "Escalation"], ["triage", "Triage"], ["voice", "Voice & greeting"], ["history", "Publish history"]];
  const TRIAGE = [
    ["Emergent", C.rust, "Stop. Warm-transfer to the on-call clinical line. Never book. Never advise.", ["Facial swelling with difficulty swallowing or breathing", "Uncontrolled bleeding after extraction", "Avulsed permanent tooth", "Suspected jaw fracture"]],
    ["Urgent", C.amber, "Book same or next day into the reserved urgent slot. Text the practice manager.", ["Severe pain unrelieved by OTC analgesics", "Localised swelling, airway clear", "Lost crown or filling with sensitivity", "Fractured tooth with sharp edge"]],
    ["Routine", C.teal, "Book normally into the next matching availability.", ["Cleaning and recall", "Cosmetic consultation", "Nightguard or retainer", "Second opinion"]],
  ];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl px-4 py-3" style={{ background: C.white, border: `1px solid ${C.line}` }}>
        <div className="flex items-center gap-3"><span className="text-sm font-semibold" style={{ color: C.ink }}>Brookline</span><Pill tone="warn">Overrides group</Pill><button className="text-xs underline" style={{ color: C.muted }}>Reset to group</button></div>
        <div className="flex items-center gap-2">{dirty && <span className="text-xs" style={{ color: C.amberInk }}>Unpublished changes</span>}<Btn primary={dirty} onClick={() => setDirty(false)}>Publish changes</Btn></div>
      </div>
      <div className="flex gap-1 overflow-x-auto">{tabs.map(([k, l]) => <button key={k} onClick={() => setTab(k)} className="text-sm px-3 py-2 rounded-lg whitespace-nowrap font-medium" style={{ background: tab === k ? C.mint : "transparent", color: tab === k ? C.ink : C.muted }}>{l}</button>)}</div>

      {tab === "booking" && <Card>
        <CardHead title="What the agent is allowed to book" sub="Mapped to your Open Dental appointment types. Disabled types are excluded from the agent's tools entirely." right={<Pill>{types.filter(t => t.on).length} of {types.length} enabled</Pill>} />
        <div className="overflow-x-auto"><table className="w-full text-sm" style={{ minWidth: 680 }}>
          <thead><tr style={{ background: C.mintPale }}>{["Agent books", "Code", "Appointment type", "Minutes", "Operatory", "Provider", "Urgent slot"].map(h => <th key={h} className="px-5 py-2.5 text-left text-xs font-semibold uppercase tracking-wide" style={{ color: C.muted }}>{h}</th>)}</tr></thead>
          <tbody>{types.map(t => <tr key={t.code} style={{ borderTop: `1px solid ${C.line}` }}>
            <td className="px-5 py-3"><Toggle on={t.on} onChange={() => toggle(t.code)} /></td>
            <td className="px-5 py-3 tabular-nums" style={{ color: C.muted }}>{t.code}</td>
            <td className="px-5 py-3 font-medium" style={{ color: C.text }}>{t.name}</td>
            <td className="px-5 py-3 tabular-nums">{t.mins}</td><td className="px-5 py-3" style={{ color: C.muted }}>{t.ops}</td><td className="px-5 py-3" style={{ color: C.muted }}>{t.prov}</td>
            <td className="px-5 py-3">{t.urgent && <Pill tone="warn">Reserved</Pill>}</td>
          </tr>)}</tbody></table></div>
        <div className="px-5 py-3 text-sm flex items-center gap-2" style={{ background: C.mint, borderTop: `1px solid ${C.line}`, color: C.inkSoft }}><Stethoscope size={15} />Anything switched off is still answered, qualified and handed to your team with a full transcript — it just is not booked automatically.</div>
      </Card>}

      {tab === "escalation" && <div className="grid gap-4 md:grid-cols-3">{[["Front desk", "(617) 555-0141 ext 2", "8 am – 6 pm Mon–Sat", "Transfers on request, callbacks after hours"], ["On-call clinical", "(617) 555-0199", "Always", "Emergent triage only. Script is fixed."], ["Practice manager", "(617) 555-0173", "Always", "Urgent bookings, failed transfers, SMS alerts"]].map(([n, p, h, d]) => (
        <Card key={n}><div className="p-5 space-y-2"><div className="text-sm font-semibold" style={{ color: C.ink }}>{n}</div><div className="text-lg tabular-nums" style={{ color: C.text }}>{p}</div><div className="text-xs" style={{ color: C.muted }}>{h}</div><p className="text-xs" style={{ color: C.muted }}>{d}</p><Btn small icon={Phone}>Test call</Btn></div></Card>))}</div>}

      {tab === "triage" && <Card>
        <CardHead title="Emergency triage protocol" sub="Reviewed with Dr. Halvorsen on 14 Aug 2026. The agent sorts; it never diagnoses. Emergent is decided by fixed rules, not by the model." right={<Btn small>Request change</Btn>} />
        <div className="grid md:grid-cols-3">{TRIAGE.map(([lvl, col, act, signs], i) => (
          <div key={lvl} className="px-5 py-4" style={{ borderLeft: i ? `1px solid ${C.line}` : "none" }}>
            <div className="flex items-center gap-2 mb-2"><span className="w-2.5 h-2.5 rounded-full" style={{ background: col }} /><span className="text-sm font-semibold" style={{ color: C.ink }}>{lvl}</span></div>
            <p className="text-xs mb-3 leading-snug" style={{ color: C.text }}>{act}</p>
            <ul className="space-y-1.5">{signs.map(s => <li key={s} className="text-xs flex gap-1.5" style={{ color: C.muted }}><span style={{ color: col }}>—</span>{s}</li>)}</ul>
          </div>))}</div>
      </Card>}

      {tab === "knowledge" && <Card><CardHead title="Practice knowledge" sub="What the agent can answer from. Anything not here gets 'I don't have that, but I can have the front desk call you back.'" right={<Btn small icon={Plus}>Add question</Btn>} />
        {[["Where do I park?", "Free lot behind the building off Harvard St; two accessible spaces by the side door."], ["Do you take my insurance?", "Agent checks participation live in Open Dental. Never quotes patient cost."], ["What should I bring to a first visit?", "Photo ID, insurance card, list of medications. Forms are texted after booking."]].map(([q, a], i) => (
          <div key={i} className="px-5 py-3 flex items-start justify-between gap-4" style={{ borderTop: `1px solid ${C.line}` }}><div><div className="text-sm font-medium" style={{ color: C.text }}>{q}</div><div className="text-xs mt-0.5" style={{ color: C.muted }}>{a}</div></div><Btn small icon={RefreshCw}>Test it</Btn></div>))}
      </Card>}

      {tab === "voice" && <Card><div className="p-5 space-y-4">
        <div><div className="text-xs font-semibold uppercase tracking-wide mb-1" style={{ color: C.muted }}>Voice</div><div className="flex items-center gap-2"><select className="text-sm px-3 py-2 rounded-lg" style={{ border: `1px solid ${C.line}` }}><option>Nora — warm, unhurried</option><option>Sam — clear, neutral</option></select><Btn small icon={Play}>Play greeting</Btn></div></div>
        <div><div className="text-xs font-semibold uppercase tracking-wide mb-1" style={{ color: C.muted }}>Greeting</div><textarea className="w-full text-sm p-3 rounded-lg" rows={2} style={{ border: `1px solid ${C.line}` }} defaultValue="Thanks for calling Meridian Dental Brookline. I can book, move or cancel an appointment, or answer questions about the practice. How can I help?" /></div>
        <div className="rounded-lg p-3 text-xs" style={{ background: C.mintPale, border: `1px solid ${C.line}`, color: C.muted }}><ShieldCheck size={13} className="inline mr-1" style={{ color: C.teal }} />Massachusetts requires a recording disclosure. The consent line plays before the greeting and cannot be edited: <em>"This call may be recorded for quality and to keep an accurate record of your appointment."</em></div>
      </div></Card>}

      {tab === "history" && <Card>{[["v14", "Today 9:12 am", "Priya N.", "Enabled D1120 child prophy; added parking FAQ"], ["v13", "28 Aug", "Priya N.", "Changed on-call number"], ["v12", "22 Aug", "SquawkVoice", "Triage protocol review — Dr. Halvorsen"]].map(([v, t, who, d], i) => <div key={v} className="px-5 py-3 flex items-center gap-4 text-sm" style={{ borderTop: i ? `1px solid ${C.line}` : "none" }}><span className="font-mono text-xs" style={{ color: C.teal }}>{v}</span><span style={{ color: C.muted }}>{t}</span><span>{who}</span><span className="flex-1" style={{ color: C.muted }}>{d}</span><button className="text-xs underline" style={{ color: C.muted }}>Diff</button></div>)}</Card>}
    </div>
  );
}

/* ─── Locations + wizard ─── */
function Locations({ openLoc }) {
  const [wizard, setWizard] = useState(false);
  const [step, setStep] = useState(3);
  const [checks, setChecks] = useState(null);
  const runCheck = () => { setChecks("running"); setTimeout(() => setChecks("done"), 1200); };
  const steps = ["Location details", "Phone number", "Connect Open Dental", "Agent settings", "Test call"];
  if (wizard) return (
    <Card>
      <CardHead title="Add location — Peabody North" sub="Resumable. Each step saves as you go." right={<Btn small icon={X} onClick={() => setWizard(false)}>Close</Btn>} />
      <div className="grid" style={{ gridTemplateColumns: "240px 1fr" }}>
        <div className="p-5 space-y-1" style={{ borderRight: `1px solid ${C.line}`, background: C.mintPale }}>{steps.map((s, i) => { const n = i + 1, done = n < step, cur = n === step; return (
          <button key={s} onClick={() => setStep(n)} className="w-full flex items-center gap-3 px-3 py-2 rounded-lg text-left text-sm" style={{ background: cur ? C.white : "transparent", color: cur ? C.ink : C.muted, fontWeight: cur ? 600 : 400 }}>
            <span className="w-5 h-5 rounded-full flex items-center justify-center text-xs" style={{ background: done ? C.okBg : cur ? C.ink : "#E3EAE9", color: done ? C.okFg : cur ? C.white : C.muted }}>{done ? <Check size={12} /> : n}</span>{s}</button>); })}</div>
        <div className="p-6">
          {step === 2 && <div className="space-y-4"><h3 className="text-base font-semibold" style={{ color: C.ink }}>Phone number</h3><p className="text-sm" style={{ color: C.muted }}>This number will answer calls and receive texts.</p>
            <div className="grid md:grid-cols-2 gap-4">{[["Get a new number", "Pick from available numbers in the 978 area code. Live in minutes."], ["Port your existing number", "Upload a letter of authorisation. Porting takes 7–14 days; we forward your current number to a temporary one meanwhile."]].map(([t, d], i) => <button key={t} className="text-left rounded-xl p-4" style={{ border: `1px solid ${i === 1 ? C.ink : C.line}`, background: i === 1 ? C.mint : C.white }}><div className="text-sm font-semibold" style={{ color: C.ink }}>{t}</div><p className="text-xs mt-1" style={{ color: C.muted }}>{d}</p></button>)}</div>
            <div className="flex items-center gap-2 text-sm rounded-lg px-3 py-2" style={{ background: C.amberSoft, color: C.amberText }}><AlertTriangle size={14} />Porting — 6 days left. Calls to (978) 555-0108 are forwarding to the temporary number.</div></div>}
          {step === 3 && <div className="space-y-4"><h3 className="text-base font-semibold" style={{ color: C.ink }}>Connect Open Dental</h3>
            <ol className="text-sm space-y-1.5 list-decimal pl-5" style={{ color: C.text }}><li>Make sure the <strong>eConnector</strong> service is running on the practice server.</li><li>In Open Dental go to <strong>Setup → Advanced Setup → API</strong> and tick <em>Enabled</em>.</li><li>Click <em>Add Key</em> and paste the key below. You can revoke it there at any time.</li></ol>
            <div className="rounded-lg p-3 flex items-center justify-between" style={{ background: C.mintPale, border: `1px solid ${C.line}` }}><code className="text-sm">SQV-PEA-7f3a••••••••••••c21e</code><Btn small>Copy</Btn></div>
            <div><label className="text-xs font-semibold uppercase tracking-wide" style={{ color: C.muted }}>Customer API key from Open Dental</label><input className="mt-1 w-full text-sm px-3 py-2 rounded-lg" style={{ border: `1px solid ${C.line}` }} placeholder="Paste the key Open Dental generated" /></div>
            <Btn primary icon={RefreshCw} onClick={runCheck}>Run check</Btn>
            {checks && <div className="rounded-xl overflow-hidden" style={{ border: `1px solid ${C.line}` }}>{[["eConnector heartbeat", "Responding · v24.3"], ["Read schedule", "5 providers, 4 operatories, 312 open slots next 14 days"], ["Write test appointment", "Written and removed in sandbox operatory"]].map(([n, d], i) => <div key={n} className="px-4 py-3 flex items-center gap-3 text-sm" style={{ borderTop: i ? `1px solid ${C.line}` : "none" }}>{checks === "running" ? <RefreshCw size={15} className="animate-spin" style={{ color: C.muted }} /> : <Check size={15} style={{ color: C.okFg }} />}<span className="font-medium" style={{ color: C.text }}>{n}</span><span className="text-xs ml-auto" style={{ color: C.muted }}>{checks === "done" ? d : "Checking…"}</span></div>)}</div>}
            <div className="text-xs" style={{ color: C.muted }}>Your IT partner (Siotek) can complete this step. They will not see any conversations.</div></div>}
          {step === 5 && <div className="space-y-4"><h3 className="text-base font-semibold" style={{ color: C.ink }}>Test call</h3><p className="text-sm" style={{ color: C.muted }}>The agent will call your mobile and run a 60-second booking against a test patient. The transcript appears here live.</p><Btn primary icon={Phone}>Call my mobile</Btn><div className="rounded-xl p-4 text-sm" style={{ background: C.mintPale, border: `1px dashed ${C.line}`, color: C.muted }}>Transcript and actions will appear here during the call.</div><Btn primary>Go live</Btn></div>}
          {(step === 1 || step === 4) && <div className="text-sm" style={{ color: C.muted }}>{step === 1 ? "Name, address (sets timezone and consent state), hours, operatories." : "Inherits Meridian group defaults. Override in Agents after go-live."}</div>}
        </div>
      </div>
    </Card>
  );
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between"><p className="text-sm" style={{ color: C.muted }}>11 locations · 10 live · 1 onboarding</p><Btn primary icon={Plus} onClick={() => setWizard(true)}>Add location</Btn></div>
      <Card>{LOCATIONS.map((loc, i) => (
        <div key={loc.id} className="px-5 py-3.5 flex flex-wrap items-center gap-4 hover:bg-slate-50 cursor-pointer" style={{ borderTop: i ? `1px solid ${C.line}` : "none" }} onClick={() => loc.agent === "not-connected" ? setWizard(true) : openLoc(loc)}>
          <div style={{ flex: "1 1 180px" }}><div className="font-medium text-sm" style={{ color: C.text }}>{loc.name}</div><div className="text-xs" style={{ color: C.muted }}>{loc.city}</div></div>
          <div className="text-sm tabular-nums" style={{ flex: "0 0 150px", color: C.text }}>{loc.did}</div>
          <div style={{ flex: "0 0 90px" }}><ChannelIcons loc={loc} /></div>
          <div className="flex items-center gap-1.5 text-sm" style={{ flex: "1 1 220px", color: loc.pmsOk ? C.muted : C.rust }}><CircleDot size={11} style={{ color: loc.pmsOk ? C.okFg : C.rust }} />{loc.pms}{!loc.pmsOk && loc.agent !== "not-connected" && <span className="text-xs">· eConnector not responding for 12 min</span>}{loc.agent === "not-connected" && <span className="text-xs">· not supported yet</span>}</div>
          <div style={{ flex: "0 0 auto" }}>{loc.status === "Live" ? <Pill tone="good">Live</Pill> : <Pill tone="warn">{loc.status}</Pill>}</div>
          <ChevronRight size={16} style={{ color: C.muted }} />
        </div>))}</Card>
    </div>
  );
}

/* ─── Drawer ─── */
function Drawer({ loc, onClose }) {
  if (!loc) return null;
  return (
    <div className="fixed inset-0 z-40 flex justify-end" style={{ background: "rgba(13,59,62,0.35)" }} onClick={onClose}>
      <div className="w-full max-w-md h-full overflow-y-auto" style={{ background: C.white }} onClick={e => e.stopPropagation()}>
        <div className="px-5 py-4 sticky top-0 flex items-start justify-between gap-3" style={{ background: C.ink }}><div><h2 className="text-lg font-semibold" style={{ color: C.white }}>{loc.name}</h2><p className="text-xs mt-0.5" style={{ color: "#8FB5B3" }}>{loc.city} · {loc.ops} operatories · {loc.pms}</p></div><button onClick={onClose} className="text-sm font-semibold" style={{ color: "#8FB5B3" }}>Close</button></div>
        <div className="p-5 space-y-5">
          <div className="grid grid-cols-2 gap-3">{[["Answer rate", `${Math.round(loc.answered * 100)}%`], ["Booked, 7 days", loc.booked], ["Production, 7 days", `$${loc.prod.toLocaleString()}`], ["Plan", loc.tier]].map(([k, v]) => <div key={k} className="rounded-lg px-3 py-3" style={{ background: C.mintPale, border: `1px solid ${C.line}` }}><div className="text-xs" style={{ color: C.muted }}>{k}</div><div className="text-lg font-semibold mt-0.5 tabular-nums" style={{ color: C.ink }}>{v}</div></div>)}</div>
          {loc.tier === "Cover" && <div className="rounded-lg p-4" style={{ background: C.amberSoft, border: `1px solid #F0DCA8` }}><div className="font-semibold text-sm mb-1" style={{ color: C.amberInk }}>This location is leaving money on the table</div><p className="text-sm mb-3" style={{ color: C.amberText }}>On Cover the agent only answers after hours and overflow. Front Desk locations of this size average 92% answered and 28 bookings a week; this one is at {Math.round(loc.answered * 100)}% and {loc.booked}.</p><Btn primary tone="amber">Upgrade to Front Desk — $749/mo</Btn></div>}
          <div><h3 className="text-xs font-semibold uppercase tracking-wide mb-2" style={{ color: C.muted }}>Channels</h3>
            {[[Phone, loc.did, "Voice via LiveKit · answering"], [MessageSquare, loc.did, loc.sms ? "SMS on the same number · two-way" : "SMS off — Cover tier"], [Mail, loc.email || "No alias connected", loc.email ? "Gmail · draft-and-approve" : "Connect in settings"], [Globe, loc.chat ? "Widget installed" : "Not installed", loc.chat ? "meridiandental.com" : ""]].map(([I, a, d], i) => <div key={i} className="flex items-start gap-2.5 text-sm py-1.5"><I size={15} className="mt-0.5 shrink-0" style={{ color: C.teal }} /><div><span className="font-medium" style={{ color: C.text }}>{a}</span><span className="block text-xs" style={{ color: C.muted }}>{d}</span></div></div>)}</div>
          <div><h3 className="text-xs font-semibold uppercase tracking-wide mb-2" style={{ color: C.muted }}>Open Dental connection</h3>
            {[["eConnector", loc.pmsOk ? "Running · heartbeat 40 s ago" : "Not responding · 12 min", loc.pmsOk], ["Customer API key", "Active · appointments, patients, fee schedule", true], ["Schedule cache", "Pre-warmed · next 14 days · refreshed 10 min", loc.pmsOk], ["Business associate agreement", "Signed 3 Mar 2026", true]].map(([k, v, ok]) => <div key={k} className="flex items-start gap-2.5 text-sm py-1.5">{ok ? <Check size={15} className="mt-0.5 shrink-0" style={{ color: C.okFg }} /> : <AlertTriangle size={15} className="mt-0.5 shrink-0" style={{ color: C.rust }} />}<div><span className="font-medium" style={{ color: C.text }}>{k}</span><span className="block text-xs" style={{ color: ok ? C.muted : C.rust }}>{v}</span></div></div>)}</div>
        </div>
      </div>
    </div>
  );
}

/* ─── Shell ─── */
const NAV = [["console", "Console", LayoutGrid], ["inbox", "Inbox", InboxIcon], ["live", "Live", Radio], ["agents", "Agents", Bot], ["locations", "Locations", Building2], ["settings", "Settings", Settings2]];
export default function SquawkVoiceDentalV2() {
  const [tab, setTab] = useState("inbox");
  const [drawer, setDrawer] = useState(null);
  const heads = { console: ["Group console", "Meridian Dental Partners · 11 locations · week ending 2 Sep 2026"], inbox: ["Inbox", "Every call, text, email and chat the agent handled — and what it did in Open Dental"], live: ["Live", "Active calls right now"], agents: ["Agent configuration", "One configuration, pushed to every location. Changed by your team, not by an engineer."], locations: ["Locations", "Phone numbers, channels and Open Dental connections"], settings: ["Settings", "Users, compliance, retention"] };
  return (
    <div className="min-h-screen w-full" style={{ background: C.surface, color: C.text, fontFamily: "-apple-system, 'Segoe UI', Roboto, Inter, system-ui, sans-serif" }}>
      <header className="flex items-center gap-4 px-5 py-3" style={{ background: C.ink }}>
        <div className="flex items-center gap-2.5"><div className="w-7 h-7 rounded-md flex items-center justify-center" style={{ background: C.amber }}><Phone size={15} style={{ color: C.ink }} /></div><span className="font-semibold tracking-tight" style={{ color: C.white }}>SquawkVoice</span><span className="text-xs px-1.5 py-0.5 rounded" style={{ background: C.inkSoft, color: "#8FB5B3" }}>Dental</span></div>
        <div className="hidden sm:flex items-center gap-2 ml-4 px-3 py-1.5 rounded-lg" style={{ background: C.inkSoft }}><Building2 size={14} style={{ color: "#8FB5B3" }} /><span className="text-sm" style={{ color: C.white }}>Meridian Dental Partners</span><ChevronRight size={13} style={{ color: "#8FB5B3" }} /></div>
        <div className="ml-auto flex items-center gap-3"><span className="hidden md:inline text-xs" style={{ color: "#8FB5B3" }}>Last 7 days</span><div className="w-7 h-7 rounded-full flex items-center justify-center text-xs font-semibold" style={{ background: C.mint, color: C.ink }}>PN</div></div>
      </header>
      <div className="flex">
        <nav className="hidden md:block w-52 shrink-0 px-3 py-5" style={{ borderRight: `1px solid ${C.line}`, background: C.white, minHeight: "calc(100vh - 52px)" }}>
          {NAV.map(([id, l, I]) => <button key={id} onClick={() => setTab(id)} className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm mb-1 focus:outline-none focus:ring-2" style={{ background: tab === id ? C.mint : "transparent", color: tab === id ? C.ink : C.muted, fontWeight: tab === id ? 600 : 400, outlineColor: C.teal }}><I size={16} />{l}{id === "inbox" && <span className="ml-auto text-xs font-semibold px-1.5 rounded-full" style={{ background: C.amberSoft, color: C.amberInk }}>1</span>}</button>)}
          <div className="mt-6 pt-4 px-3" style={{ borderTop: `1px solid ${C.line}` }}><div className="text-xs font-semibold uppercase tracking-wide mb-2" style={{ color: C.muted }}>Plan</div><div className="text-sm" style={{ color: C.text }}>2 × Front Office<br />6 × Front Desk<br />2 × Cover<br />1 onboarding</div><div className="text-xs mt-2" style={{ color: C.muted }}>$7,991 / month</div></div>
        </nav>
        <main className="flex-1 min-w-0 px-5 py-6">
          <div className="md:hidden flex gap-2 overflow-x-auto mb-5 pb-1">{NAV.map(([id, l]) => <button key={id} onClick={() => setTab(id)} className="px-3 py-1.5 rounded-lg text-sm whitespace-nowrap" style={{ background: tab === id ? C.ink : C.white, color: tab === id ? C.white : C.muted, border: `1px solid ${tab === id ? C.ink : C.line}` }}>{l}</button>)}</div>
          <div className="mb-5"><h1 className="text-2xl font-semibold tracking-tight" style={{ color: C.ink }}>{heads[tab][0]}</h1><p className="text-sm mt-1" style={{ color: C.muted }}>{heads[tab][1]}</p></div>
          {tab === "console" && <Console openLoc={setDrawer} />}
          {tab === "inbox" && <Inbox />}
          {tab === "agents" && <Agents />}
          {tab === "locations" && <Locations openLoc={setDrawer} />}
          {tab === "live" && <Card><div className="p-10 text-center text-sm" style={{ color: C.muted }}>Live listen ships in release 2. Active calls will appear here with a listen-only join.</div></Card>}
          {tab === "settings" && <Card><div className="p-5 grid md:grid-cols-2 gap-4">{[["Business associate agreements", "LiveKit · Twilio · OpenAI · Deepgram · ElevenLabs · Google Cloud — all signed"], ["SOC 2", "Type I complete · Type II observation started 30 Sep 2026"], ["Recording consent", "Required in MA, CA, FL, PA, WA + 10 more · applied automatically by state"], ["Retention", "Raw transcripts 24 h → redacted · recordings 90 days"]].map(([k, v]) => <div key={k} className="rounded-lg p-4" style={{ background: C.mintPale, border: `1px solid ${C.line}` }}><div className="text-sm font-semibold flex items-center gap-2" style={{ color: C.ink }}><ShieldCheck size={15} style={{ color: C.teal }} />{k}</div><p className="text-xs mt-1" style={{ color: C.muted }}>{v}</p></div>)}</div></Card>}
        </main>
      </div>
      <Drawer loc={drawer} onClose={() => setDrawer(null)} />
    </div>
  );
}
