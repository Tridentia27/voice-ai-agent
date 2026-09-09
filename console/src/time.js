// The practice (and every caller) is Pacific time, but the server records timestamps as its own
// system clock (Render runs in UTC) with no timezone designator — e.g. "2026-09-09T00:33:16".
// A JS Date parses a designator-less date-time string as the VIEWER's local time (per the
// ECMAScript date-time string spec), which silently renders the wrong wall-clock time for anyone
// not in UTC. Every timestamp the console shows should go through here instead of a bare
// `new Date(iso).toLocaleString(...)` so it's always interpreted as UTC first, then rendered in
// Pacific regardless of where the person viewing the console happens to be.
const CALLER_TZ = "America/Los_Angeles";
const HAS_TZ_DESIGNATOR = /[Zz]|[+-]\d{2}:\d{2}$/;

function asUtc(iso) {
  return HAS_TZ_DESIGNATOR.test(iso) ? iso : `${iso}Z`;
}

export function formatCallerTime(iso, opts = {}) {
  if (!iso) return "";
  return new Date(asUtc(iso)).toLocaleString("en-US", {
    timeZone: CALLER_TZ,
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    ...opts,
  });
}

// Appointment slots and provider availability blocks are a different kind of timestamp: naive
// practice-local wall-clock times (an "8:00 AM" slot means 8am at the practice, in whatever
// timezone that practice operates in) — not a UTC instant that needs converting, since they were
// never derived from a server clock in the first place. Parsing them with `new Date(iso)` would
// have the browser assume ITS OWN local timezone for the missing offset, then re-render that in
// Pacific would double-shift the hour for any viewer not already in Pacific. Parse the numeric
// components directly instead, so the displayed hour is exactly what was stored, everywhere.
export function formatPracticeLocal(iso, opts = {}) {
  if (!iso) return "";
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  if (!m) return iso;
  const [y, mo, d, h, mi] = m.slice(1).map(Number);
  return new Date(Date.UTC(y, mo - 1, d, h, mi)).toLocaleString("en-US", {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    ...opts,
  });
}
