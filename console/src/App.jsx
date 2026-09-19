import { useState } from "react";
import { Bot, Calendar as CalendarIcon, LayoutDashboard, Phone, Stethoscope } from "lucide-react";
import { C } from "./theme";
import Dashboard from "./screens/Dashboard";
import CalendarScreen from "./screens/Calendar";
import Agents from "./screens/Agents";
import Providers from "./screens/Providers";
import TestCall from "./screens/TestCall";

const NAV = [
  ["dashboard", "Dashboard", LayoutDashboard],
  ["calendar", "Calendar", CalendarIcon],
  ["agents", "Agents", Bot],
  ["providers", "Providers", Stethoscope],
  ["testcall", "Test Call", Phone],
];

const HEADS = {
  dashboard: ["Dashboard", "Meridian Dental Brookline · today, practice time"],
  calendar: ["Calendar", "Every chair, every provider, in real time"],
  agents: ["Agent configuration", "Booking rules and prompts — edits take effect on the next call"],
  providers: ["Providers", "Connect each dentist's Google Calendar so bookings land there directly"],
  testcall: ["Test call", "Talk to the agent and watch the handoff happen live"],
};

// The Google Calendar OAuth callback redirects back to "/" with a query param — land on the
// Providers tab in that case so the result is immediately visible.
const initialTab = new URLSearchParams(window.location.search).has("calendar_connected") ||
  new URLSearchParams(window.location.search).has("calendar_error")
  ? "providers"
  : "testcall";

// Dashboard and Calendar render their own rich, dynamic headers internally (live counts, date
// pickers) — the generic static HEADS heading would just duplicate that above it, so it's only
// shown for screens that don't have their own.
const SELF_HEADED = new Set(["dashboard", "calendar"]);

export default function App() {
  const [tab, setTab] = useState(initialTab);

  return (
    <div
      className="min-h-screen w-full flex"
      style={{ background: C.surface, color: C.text, fontFamily: "-apple-system, 'Segoe UI', Roboto, Inter, system-ui, sans-serif" }}
    >
      <nav
        className="hidden md:flex flex-col w-56 shrink-0 py-5"
        style={{ background: C.ink, minHeight: "100vh" }}
      >
        <div className="flex items-center gap-2.5 px-5 pb-5 mb-2" style={{ borderBottom: `1px solid ${C.inkSoft}` }}>
          <div className="w-7 h-7 rounded-md flex items-center justify-center shrink-0" style={{ background: C.amber }}>
            <Phone size={15} style={{ color: C.ink }} />
          </div>
          <span className="font-semibold tracking-tight" style={{ color: C.white }}>
            SquawkVoice
          </span>
          <span className="text-[11px] px-1.5 py-0.5 rounded" style={{ background: C.inkSoft, color: "#8FB5B3" }}>
            Dental
          </span>
        </div>
        <div className="px-3 space-y-1">
          {NAV.map(([id, label, Icon]) => (
            <button
              key={id}
              onClick={() => setTab(id)}
              className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm focus:outline-none focus:ring-2"
              style={{
                background: tab === id ? C.inkSoft : "transparent",
                color: tab === id ? C.white : "#9FC0BE",
                fontWeight: tab === id ? 600 : 400,
                outlineColor: C.teal,
              }}
            >
              <Icon size={16} />
              {label}
            </button>
          ))}
        </div>
      </nav>
      <main className="flex-1 min-w-0 px-5 md:px-8 py-6">
        <div className="md:hidden flex items-center gap-2.5 mb-4">
          <div className="w-6 h-6 rounded-md flex items-center justify-center shrink-0" style={{ background: C.amber }}>
            <Phone size={13} style={{ color: C.ink }} />
          </div>
          <span className="font-semibold tracking-tight" style={{ color: C.ink }}>
            SquawkVoice
          </span>
        </div>
        <div className="md:hidden flex gap-2 overflow-x-auto mb-5 pb-1">
          {NAV.map(([id, label]) => (
            <button
              key={id}
              onClick={() => setTab(id)}
              className="px-3 py-1.5 rounded-lg text-sm whitespace-nowrap"
              style={{
                background: tab === id ? C.ink : C.white,
                color: tab === id ? C.white : C.muted,
                border: `1px solid ${tab === id ? C.ink : C.line}`,
              }}
            >
              {label}
            </button>
          ))}
        </div>
        {!SELF_HEADED.has(tab) && (
          <div className="mb-5">
            <h1 className="text-2xl font-semibold tracking-tight" style={{ color: C.ink }}>
              {HEADS[tab][0]}
            </h1>
            <p className="text-sm mt-1" style={{ color: C.muted }}>
              {HEADS[tab][1]}
            </p>
          </div>
        )}
        {/* All screens stay mounted so switching tabs doesn't tear down (and re-create) the
            TestCall screen's live LiveKit connection — only the active one is visible. */}
        <div hidden={tab !== "dashboard"}>
          <Dashboard />
        </div>
        <div hidden={tab !== "calendar"}>
          <CalendarScreen onNavigate={setTab} />
        </div>
        <div hidden={tab !== "agents"}>
          <Agents />
        </div>
        <div hidden={tab !== "providers"}>
          <Providers />
        </div>
        <div hidden={tab !== "testcall"}>
          <TestCall />
        </div>
      </main>
    </div>
  );
}
