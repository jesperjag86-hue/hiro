import type { Value } from "../api";
import { formatValue, label } from "../format";
import type { Check, CheckStatus, Checks } from "../runs";

/** The checks in page order, with their labels for runs stored before the backend sent them
 * (the backend's list is invoices/checks/__init__.py, CHECKS). */
const NAMES: [keyof Omit<Checks, "status">, string][] = [
  ["duplicate", "Duplicate"],
  ["payment", "Payment account"],
  ["policy", "Policy in HIPPO"],
  ["tax", "Tax"],
  ["commission", "Commission"],
  ["policies", "Policies since last year"],
  ["due", "Payment date"],
];

const LAMP: Record<CheckStatus, string> = {
  ok: "lamp-on-green",
  bad: "lamp-on-red",
  warn: "lamp-on-amber",
  none: "lamp-off",
};

const WORD: Record<CheckStatus, string> = { ok: "OK", bad: "Needs a person", warn: "Look at it", none: "Not checked" };

/** A small lamp for a check's status. */
export function CheckLamp({ status, title }: { status: CheckStatus | undefined; title?: string }) {
  if (!status) return <span className="muted">—</span>;
  const text = title ?? WORD[status];
  return <span className={`lamp lamp-small ${LAMP[status]}`} role="img" aria-label={text} title={text} />;
}

function lineNo(n: number): string {
  return `line ${n + 1}`;
}

/** What lies behind a check's note: the lines it found, the runs, the accounts. */
function Details({ name, check, lines }: { name: string; check: Check; lines: Record<string, Value>[] }) {
  const c = check as never as Checks[keyof Omit<Checks, "status">];
  const items: string[] = [];
  if (name === "duplicate") {
    for (const r of (c as Checks["duplicate"]).runs) items.push(`${r.title}${r.task_short_id ? ` (#${r.task_short_id})` : ""}: ${r.reason}`);
  } else if (name === "payment") {
    const p = c as Checks["payment"];
    if (p.status === "bad") {
      items.push(`On the invoice: ${p.account ?? "—"}`);
      for (const k of p.known) items.push(`Known: ${k}`);
    }
  } else if (name === "policy") {
    for (const l of (c as Checks["policy"]).lines) {
      if (l.found === false) items.push(`${lineNo(l.line)}, ${l.policy_number}: not in HIPPO`);
      for (const d of l.differences) items.push(`${lineNo(l.line)}, ${l.policy_number}: ${d}`);
    }
  } else if (name === "tax") {
    for (const l of (c as Checks["tax"]).lines) {
      if (l.ok === false) {
        items.push(`${lineNo(l.line)} (${label(l.cover ?? "")}): tax ${formatValue(l.tax)}, at ${l.rate_pct} % it is ${formatValue(l.expected)}`);
      }
    }
  } else if (name === "commission") {
    const m = c as Checks["commission"];
    for (const l of m.lines) {
      const policy = lines[l.line]?.policy_number;
      items.push(`${lineNo(l.line)}${policy ? `, ${policy}` : ""} (${label(l.cover ?? "")}): ${l.rate_pct} % = ${formatValue(l.commission)}`);
    }
  } else if (name === "policies") {
    const p = c as Checks["policies"];
    for (const m of p.missing) {
      items.push(`Missing: ${m.policy_number}${m.description ? ` (${m.description})` : ""}, last year ${m.currency ?? ""} ${formatValue(m.premium)}`);
    }
    for (const n of p.new) items.push(`New: ${n}`);
  }
  if (items.length === 0) return null;
  const open = check.status === "bad" || check.status === "warn";
  return (
    <details className="check-details" open={open && name !== "commission"}>
      <summary>Details ({items.length})</summary>
      <ul>
        {items.map((item, i) => (
          <li key={i}>{item}</li>
        ))}
      </ul>
    </details>
  );
}

/** Every check of the invoice: a lamp, what it found, and the details (run page). */
export function ChecksPanel({ checks, lines }: { checks?: Checks | null; lines: Record<string, Value>[] }) {
  if (!checks) return null;
  return (
    <section className="checks" aria-label="Checks">
      <h2>
        Checks <CheckLamp status={checks.status} />
      </h2>
      <table className="values checks-table">
        <tbody>
          {NAMES.map(([key, name]) => {
            const check = checks[key] as Check | undefined;
            if (!check) return null;
            return (
              <tr key={key} className={`check-${check.status}`}>
                <th scope="row">
                  <CheckLamp status={check.status} /> {check.label ?? name}
                </th>
                <td>
                  {check.note}
                  {check.source && (
                    <p className="check-source" title="Where this check is calculated">
                      <code>{check.source}</code>
                    </p>
                  )}
                  <Details name={key} check={check} lines={lines} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

/** For lists: the payment date of a run that is not stored, from its values. */
export function dueStatus(dueDate: Value | undefined, stored: boolean, today: Date = new Date(), warnDays = 7): CheckStatus | undefined {
  if (typeof dueDate !== "string" || stored) return undefined;
  const due = new Date(`${dueDate}T00:00:00`);
  if (Number.isNaN(due.getTime())) return undefined;
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const days = Math.round((due.getTime() - start.getTime()) / 86400000);
  return days < 0 ? "bad" : days <= warnDays ? "warn" : "ok";
}
