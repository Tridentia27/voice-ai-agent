import { useState } from "react";
import { Bot, Inbox as InboxIcon, LayoutDashboard, LayoutGrid, Phone, Stethoscope } from "lucide-react";
import { C } from "./theme";
import Dashboard from "./screens/Dashboard";
import ConsoleScreen from "./screens/Console";
import Inbox from "./screens/Inbox";
import Agents from "./screens/Agents";
import Providers from "./screens/Providers";
import TestCall from "./screens/TestCall";

const NAV = [
  ["dashboard", "Dashboard", LayoutDashboard],
  ["console", "Console", LayoutGrid],
  ["inbox", "Inbox", InboxIcon],
  ["agents", "Agents", Bot],
  ["providers", "Providers", Stethoscope],
  ["testcall", "Test Call", Phone],
];

const HEADS = {
  dashboard: ["Dashboard", "Meridian Dental Brookline · today, practice time"],
  console: ["Console", "Meridian Dental Brookline · single location, mock PMS"],
  inbox: ["Inbox", "Every call the agent handled — transcript, actions, and which agent was active"],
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

export default function App() {
  const [tab, setTab] = useState(initialTab);

  return (
    <div
      className="min-h-screen w-full"
      style={{ background: C.surface, color: C.text, fontFamily: "-apple-system, 'Segoe UI', Roboto, Inter, system-ui, sans-serif" }}
    >
      <header className="flex items-center gap-4 px-5 py-3" style={{ background: C.ink }}>
        <div className="flex items-center gap-2.5">
          <div className="w-7 h-7 rounded-md flex items-center justify-center" style={{ background: C.amber }}>
            <Phone size={15} style={{ color: C.ink }} />
          </div>
          <span className="font-semibold tracking-tight" style={{ color: C.white }}>
            SquawkVoice
          </span>
          <span className="text-xs px-1.5 py-0.5 rounded" style={{ background: C.inkSoft, color: "#8FB5B3" }}>
            Dental
          </span>
        </div>
      </header>
      <div className="flex">
        <nav
          className="hidden md:block w-52 shrink-0 px-3 py-5"
          style={{ borderRight: `1px solid ${C.line}`, background: C.white, minHeight: "calc(100vh - 52px)" }}
        >
          {NAV.map(([id, label, Icon]) => (
            <button
              key={id}
              onClick={() => setTab(id)}
              className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm mb-1 focus:outline-none focus:ring-2"
              style={{
                background: tab === id ? C.mint : "transparent",
                color: tab === id ? C.ink : C.muted,
                fontWeight: tab === id ? 600 : 400,
                outlineColor: C.teal,
              }}
            >
              <Icon size={16} />
              {label}
            </button>
          ))}
        </nav>
        <main className="flex-1 min-w-0 px-5 py-6">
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
          <div className="mb-5">
            <h1 className="text-2xl font-semibold tracking-tight" style={{ color: C.ink }}>
              {HEADS[tab][0]}
            </h1>
            <p className="text-sm mt-1" style={{ color: C.muted }}>
              {HEADS[tab][1]}
            </p>
          </div>
          {/* All screens stay mounted so switching tabs doesn't tear down (and re-create) the
              TestCall screen's live LiveKit connection — only the active one is visible. */}
          <div hidden={tab !== "dashboard"}>
            <Dashboard />
          </div>
          <div hidden={tab !== "console"}>
            <ConsoleScreen />
          </div>
          <div hidden={tab !== "inbox"}>
            <Inbox />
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
    </div>
  );
}
