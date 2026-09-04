import { C } from "../theme";

const tones = {
  neutral: [C.mint, C.inkSoft],
  good: [C.okBg, C.okFg],
  warn: [C.amberSoft, C.amberInk],
  bad: [C.rustSoft, C.rust],
  muted: ["#EEF2F1", C.muted],
};

export function Pill({ tone = "neutral", children }) {
  return (
    <span
      className="text-xs font-semibold px-2 py-0.5 rounded-full whitespace-nowrap"
      style={{ background: tones[tone][0], color: tones[tone][1] }}
    >
      {children}
    </span>
  );
}

export function Card({ children, style, className = "" }) {
  return (
    <section
      className={`rounded-xl overflow-hidden ${className}`}
      style={{ border: `1px solid ${C.line}`, background: C.white, ...style }}
    >
      {children}
    </section>
  );
}

export function CardHead({ title, sub, right }) {
  return (
    <div
      className="px-5 py-4 flex flex-wrap items-start justify-between gap-3"
      style={{ borderBottom: `1px solid ${C.line}` }}
    >
      <div>
        <h2 className="text-base font-semibold" style={{ color: C.ink }}>
          {title}
        </h2>
        {sub && (
          <p className="text-xs mt-0.5" style={{ color: C.muted }}>
            {sub}
          </p>
        )}
      </div>
      {right}
    </div>
  );
}

export function Btn({ children, primary, small, onClick, icon: Icon, tone, disabled }) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={`inline-flex items-center gap-1.5 font-semibold rounded-lg focus:outline-none focus:ring-2 disabled:opacity-50 disabled:cursor-not-allowed ${
        small ? "text-xs px-2.5 py-1.5" : "text-sm px-3.5 py-2"
      }`}
      style={{
        background: primary ? (tone === "amber" ? C.amberInk : C.ink) : C.white,
        color: primary ? C.white : C.ink,
        border: `1px solid ${primary ? "transparent" : C.line}`,
        outlineColor: C.teal,
      }}
    >
      {Icon && <Icon size={small ? 13 : 15} />}
      {children}
    </button>
  );
}

export function Toggle({ on, onChange }) {
  return (
    <button
      onClick={onChange}
      aria-pressed={on}
      className="w-10 h-5 rounded-full relative transition-colors focus:outline-none focus:ring-2"
      style={{ background: on ? C.teal : "#D3DEDD", outlineColor: C.ink }}
    >
      <span
        className="absolute top-0.5 w-4 h-4 rounded-full transition-all"
        style={{ background: C.white, left: on ? 22 : 2 }}
      />
    </button>
  );
}

export function Tile({ label, value, sub, accent }) {
  return (
    <div
      className="rounded-xl px-4 py-4 flex-1 min-w-[150px]"
      style={{ background: accent ? C.ink : C.white, border: `1px solid ${accent ? C.ink : C.line}` }}
    >
      <div
        className="text-xs font-semibold tracking-wide uppercase"
        style={{ color: accent ? "#8FB5B3" : C.muted }}
      >
        {label}
      </div>
      <div className="mt-2 flex items-baseline gap-2">
        <span className="text-3xl font-semibold tabular-nums" style={{ color: accent ? C.amber : C.ink }}>
          {value}
        </span>
      </div>
      <div className="text-xs mt-1" style={{ color: accent ? "#8FB5B3" : C.muted }}>
        {sub}
      </div>
    </div>
  );
}

export function Callout({ tone = "amber", icon: Icon, children }) {
  const bg = tone === "amber" ? C.amberSoft : C.rustSoft;
  const bd = tone === "amber" ? "#F0DCA8" : "#E8CFCC";
  const fg = tone === "amber" ? C.amberText : C.rust;
  return (
    <div
      className="px-5 py-3 flex items-start gap-2 text-sm"
      style={{ background: bg, borderTop: `1px solid ${bd}`, color: fg }}
    >
      {Icon && <Icon size={16} className="mt-0.5 shrink-0" />}
      <div className="flex-1">{children}</div>
    </div>
  );
}
