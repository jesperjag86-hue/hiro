import type { Value } from "../api";
import { formatValue, label } from "../format";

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

function period(start?: string | null, end?: string | null): string {
  if (!start && !end) return "—";
  return `${start ?? "?"} – ${end ?? "?"}`;
}

/** Every line with its calculation: premium + tax = amount, and a mark per line. */
export function LinesTable({ lines, total }: { lines: CheckedLine[]; total?: Value }) {
  if (lines.length === 0) return null;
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
              <td className="num">{formatValue(line.premium ?? null)}</td>
              <td className="num">{formatValue(line.tax ?? null)}</td>
              <td className="num">{formatValue(line.amount ?? null)}</td>
              <td className="num">{formatValue(line.calculated ?? null)}</td>
              <td aria-label={line.line_ok === false ? "Does not add up" : line.line_ok ? "Adds up" : "Not checked"}>
                {line.line_ok === false ? "✗" : line.line_ok ? "✓" : ""}
              </td>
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
              <td colSpan={2} />
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}
