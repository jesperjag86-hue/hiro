import type { Value } from "../api";
import { formatValue, label } from "../format";
import type { PremiumCheck, PremiumLine } from "../runs";

/** One line of an invoice as the pipeline read and checked it (pipeline/nodes/lines.py, check.py). */
export interface CheckedLine {
  cover?: string | null; // building, motor, liability, ... fee, discount
  description?: string | null;
  policy_number?: string | null;
  insured_object?: string | null;
  period_start?: string | null;
  period_end?: string | null;
  premium?: number | null;
  tax?: number | null;
  amount?: number | null;
  calculated?: number | null; // premium + tax
  line_ok?: boolean | null; // calculated = amount
}

/** The values the lines table and the lamp show instead of the plain values table. */
export const LINE_KEYS = ["lines", "lines_total", "difference", "adds_up"];

/** Where a check is calculated, below it (the checks list: backend/invoices/checks/__init__.py). */
export function CheckSource({ source }: { source: string }) {
  return (
    <span className="check-source" title="Where this check is calculated">
      {" "}
      <code>{source}</code>
    </span>
  );
}

/** The lamp: green when every line and the total add up, red when not, nothing when there was nothing to check. */
export function Lamp({ addsUp, difference }: { addsUp: Value | undefined; difference?: Value }) {
  if (addsUp !== true && addsUp !== false) return null;
  const text = addsUp
    ? "The lines add up to the total"
    : `The lines do not add up${typeof difference === "number" && difference !== 0 ? ` (difference ${formatValue(difference)})` : ""}`;
  return (
    <p className={`lamp-row ${addsUp ? "lamp-ok" : "lamp-bad"}`} role="status" aria-label={text}>
      <span className={`lamp ${addsUp ? "lamp-on-green" : "lamp-on-red"}`} aria-hidden="true" />
      {text}
      <CheckSource source="backend/pipeline/nodes/check.py · check_lines" />
    </p>
  );
}

/** A small lamp for lists (the runs page). */
export function SmallLamp({ addsUp }: { addsUp: Value | undefined }) {
  if (addsUp !== true && addsUp !== false) return <span className="muted">—</span>;
  return (
    <span
      className={`lamp lamp-small ${addsUp ? "lamp-on-green" : "lamp-on-red"}`}
      role="img"
      aria-label={addsUp ? "Adds up" : "Does not add up"}
      title={addsUp ? "The lines add up to the total" : "The lines do not add up"}
    />
  );
}

function pct(value: number): string {
  return `${value > 0 ? "+" : ""}${value.toFixed(1)} %`;
}

/** The index lamp: green when every policy's premium rose within the insurer's index range,
 * red when one did not, nothing when the invoice could not be checked (then the note says why). */
export function IndexLamp({ check }: { check?: PremiumCheck | null }) {
  if (!check) return null;
  if (check.ok === null) {
    return (
      <p className="lamp-row lamp-none" role="status">
        <span className="lamp lamp-off" aria-hidden="true" />
        Premium index: {check.note}
        <CheckSource source="backend/invoices/premiums.py · check_premiums" />
      </p>
    );
  }
  const range = `${check.increase_min_pct} – ${check.increase_max_pct} %`;
  const text = check.ok
    ? `Every premium rose within ${check.insurer}'s index (${range}, ${check.year_from} → ${check.year_to})`
    : `${check.outside} of ${check.checked} premiums rose outside ${check.insurer}'s index (${range}, ${check.year_from} → ${check.year_to})`;
  return (
    <p className={`lamp-row ${check.ok ? "lamp-ok" : "lamp-bad"}`} role="status" aria-label={text}>
      <span className={`lamp ${check.ok ? "lamp-on-green" : "lamp-on-red"}`} aria-hidden="true" />
      {text}
      <CheckSource source="backend/invoices/premiums.py · check_premiums" />
    </p>
  );
}

/** A small index lamp for lists (the runs page). */
export function SmallIndexLamp({ check }: { check?: PremiumCheck | null }) {
  if (!check || check.ok === null) return <span className="muted">—</span>;
  const text = check.ok ? "Within the premium index" : "Outside the premium index";
  return (
    <span className={`lamp lamp-small ${check.ok ? "lamp-on-green" : "lamp-on-red"}`} role="img" aria-label={text} title={text} />
  );
}

/** Last year's premium and the increase, with a lamp: green within the range, red outside. */
function IndexCell({ entry }: { entry?: PremiumLine }) {
  if (!entry) return <td className="num muted" colSpan={2} />;
  if (entry.within === null || entry.last_year === null || entry.increase_pct === null) {
    return (
      <td className="num muted small" colSpan={2}>
        No premium from last year
      </td>
    );
  }
  const text = entry.within ? "Within the index" : "Outside the index";
  return (
    <>
      <td className="num">{formatValue(entry.last_year)}</td>
      <td className={`num index-cell ${entry.within ? "index-ok" : "index-bad"}`}>
        <span
          className={`lamp lamp-small ${entry.within ? "lamp-on-green" : "lamp-on-red"}`}
          role="img"
          aria-label={text}
          title={text}
        />{" "}
        {pct(entry.increase_pct)}
      </td>
    </>
  );
}

function period(start?: string | null, end?: string | null): string {
  if (!start && !end) return "—";
  return `${start ?? "?"} – ${end ?? "?"}`;
}

/** Every line with its calculation: premium + tax = amount, and a mark per line. */
export function LinesTable({
  lines,
  total,
  premiumCheck,
  readValues,
}: {
  lines: CheckedLine[];
  total?: Value;
  premiumCheck?: PremiumCheck | null; // adds last year's premium and the increase per policy
  readValues?: Record<string, Value> | null; // corrected cells ("lines.3.premium") -> what was read
}) {
  if (lines.length === 0) return null;
  const index = premiumCheck?.insurer ? premiumCheck : null;
  const byLine = new Map((index?.lines ?? []).map((entry) => [entry.line, entry]));
  const fixed = (i: number, key: string) => {
    const field = `lines.${i}.${key}`;
    return readValues && field in readValues ? { className: "num corrected", title: `Corrected; read: ${formatValue(readValues[field])}` } : { className: "num" };
  };
  return (
    <div className="lines-wrap">
      <table className="lines" aria-label="Lines">
        <thead>
          <tr>
            <th>Cover</th>
            <th>Policy / insured</th>
            <th>Period</th>
            <th className="num">Premium</th>
            <th className="num">Tax</th>
            <th className="num">Amount</th>
            <th className="num">Premium + tax</th>
            <th aria-label="Line adds up" />
            {index && <th className="num">Premium {index.year_from}</th>}
            {index && <th className="num">Increase</th>}
          </tr>
        </thead>
        <tbody>
          {lines.map((line, i) => (
            <tr key={i} className={line.line_ok === false ? "line-bad" : undefined}>
              <td>{line.cover ? label(line.cover) : "—"}</td>
              <td>
                <strong>{line.description ?? "—"}</strong>
                <div className="muted small">
                  {[line.policy_number, line.insured_object].filter(Boolean).join(" · ")}
                </div>
              </td>
              <td className="small">{period(line.period_start, line.period_end)}</td>
              <td {...fixed(i, "premium")}>{formatValue(line.premium ?? null)}</td>
              <td {...fixed(i, "tax")}>{formatValue(line.tax ?? null)}</td>
              <td {...fixed(i, "amount")}>{formatValue(line.amount ?? null)}</td>
              <td className="num">{formatValue(line.calculated ?? null)}</td>
              <td aria-label={line.line_ok === false ? "Does not add up" : line.line_ok ? "Adds up" : "Not checked"}>
                {line.line_ok === false ? "✗" : line.line_ok ? "✓" : ""}
              </td>
              {index && <IndexCell entry={byLine.get(i)} />}
            </tr>
          ))}
        </tbody>
        {typeof total === "number" && (
          <tfoot>
            <tr>
              <th colSpan={5}>Sum of the lines</th>
              <td className="num">
                <strong>{formatValue(total)}</strong>
              </td>
              <td colSpan={index ? 4 : 2} />
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}
