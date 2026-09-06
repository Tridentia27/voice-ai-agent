import { useEffect, useState } from "react";
import { Calendar, CalendarCheck, Info } from "lucide-react";
import { api } from "../api";
import { C } from "../theme";
import { Btn, Callout, Card, CardHead } from "../components/primitives";

export default function Providers() {
  const [providers, setProviders] = useState([]);
  const [drafts, setDrafts] = useState({});
  const [banner, setBanner] = useState(null);

  const load = () =>
    api.listProviders().then((rows) => {
      setProviders(rows);
      setDrafts((d) => ({ ...Object.fromEntries(rows.map((r) => [r.id, r.email || ""])), ...d }));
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

  const saveEmail = async (id) => {
    await api.setProviderEmail(id, drafts[id]);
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
        mock-PMS appointment record.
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
        <div>
          {providers.map((p, i) => (
            <div
              key={p.id}
              className="px-5 py-4 flex flex-wrap items-center gap-4"
              style={{ borderTop: i ? `1px solid ${C.line}` : "none" }}
            >
              <div style={{ flex: "0 0 160px" }}>
                <div className="text-sm font-medium" style={{ color: C.text }}>
                  {p.name}
                </div>
                <div className="text-xs" style={{ color: C.muted }}>
                  {p.credential}
                </div>
              </div>
              <input
                type="email"
                placeholder="dentist@example.com"
                value={drafts[p.id] ?? ""}
                onChange={(e) => setDrafts((d) => ({ ...d, [p.id]: e.target.value }))}
                className="text-sm px-3 py-2 rounded-lg flex-1 min-w-[200px]"
                style={{ border: `1px solid ${C.line}` }}
              />
              <Btn small onClick={() => saveEmail(p.id)} disabled={drafts[p.id] === (p.email || "")}>
                Save email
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
                    Connect Google Calendar
                  </Btn>
                </a>
              )}
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
}
