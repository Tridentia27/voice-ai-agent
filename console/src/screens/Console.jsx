import { useEffect, useState } from "react";
import { Info } from "lucide-react";
import { api } from "../api";
import { C } from "../theme";
import { Callout, Tile } from "../components/primitives";

export default function Console() {
  const [metrics, setMetrics] = useState(null);

  useEffect(() => {
    let cancelled = false;
    const load = () => api.getMetrics().then((m) => !cancelled && setMetrics(m));
    load();
    const id = setInterval(load, 3000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  if (!metrics) return null;

  return (
    <div className="space-y-5">
      <div className="rounded-xl overflow-hidden" style={{ border: `1px solid ${C.line}`, background: C.white }}>
        <Callout tone="amber" icon={Info}>
          <strong>Single location, single agent</strong> — the coverage ribbon (locations × hours,
          teal/mint/rust) is a multi-location comparison feature from the design spec. It needs real
          call-volume history across more than one office to mean anything, so it's held back rather
          than faked here. These tiles reflect every call made through the test-call widget so far.
        </Callout>
      </div>
      <div className="flex flex-wrap gap-4">
        <Tile label="Calls handled" value={metrics.total_calls} sub="All test calls, all time" />
        <Tile label="Answered to completion" value={metrics.answered} sub="Call ended cleanly" />
        <Tile label="Appointments booked" value={metrics.booked} sub="Booked or rescheduled" accent />
        <Tile label="Escalations" value={metrics.escalated} sub="Flagged needs_human" />
      </div>
    </div>
  );
}
