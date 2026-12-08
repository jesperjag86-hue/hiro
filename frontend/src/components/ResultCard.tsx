import { useEffect, useState } from "react";
import type { InvoiceResponse, StepReport, Value } from "../api";
import { formatSeconds, formatValue, label } from "../format";
import type { PremiumCheck } from "../runs";
import { type CheckedLine, IndexLamp, Lamp, LINE_KEYS, LinesTable } from "./Lines";

export type ItemState = "waiting" | "running" | "done" | "error";

export interface QueueItem {
  id: string;
  file: File;
  state: ItemState;
  startedAt?: number;
  finishedAt?: number;
  result?: InvoiceResponse;
  error?: string;
}

function useElapsed(item: QueueItem): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (item.state !== "running") return;
    const timer = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(timer);
  }, [item.state]);
  if (!item.startedAt) return null;
  return ((item.finishedAt ?? now) - item.startedAt) / 1000;
}

export function StatusBadge({ text }: { text: string }) {
  return <span className={`badge badge-${text}`}>{text}</span>;
}

export function StepsTable({ steps }: { steps: Record<string, StepReport> }) {
  const names = Object.keys(steps);
  return (
    <details className="steps">
      <summary>Steps ({names.length})</summary>
      <table>
        <thead>
          <tr>
            <th>Step</th>
            <th>Status</th>
            <th>Cache</th>
            <th>Time</th>
            <th>Tokens in / out</th>
            <th>Error</th>
          </tr>
        </thead>
        <tbody>
          {names.map((name) => {
            const step = steps[name];
            return (
              <tr key={name}>
                <td>{label(name)}</td>
                <td>
                  <StatusBadge text={step.status} />
                </td>
                <td>{step.cache ?? "—"}</td>
                <td>{formatSeconds(step.seconds)}</td>
                <td>
                  {step.input_tokens ?? 0} / {step.output_tokens ?? 0}
                </td>
                <td className="error-text">{step.error ?? ""}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </details>
  );
}

/** What the pipeline extracted: every value (whatever its key), the problems, the steps.
 * Shared by the upload page and the run page (/runs/<id>). */
export function InvoiceDetails({
  result,
  premiumCheck,
  readValues,
}: {
  result: InvoiceResponse;
  premiumCheck?: PremiumCheck | null;
  readValues?: Record<string, Value> | null; // corrected fields -> what the pipeline read
}) {
  const values = result.invoice.values;
  const lines = Array.isArray(values.lines) ? (values.lines as unknown as CheckedLine[]) : [];
  return (
    <>
      <Lamp addsUp={values.adds_up} difference={values.difference} />
      <IndexLamp check={premiumCheck} />
      <table className="values">
        <tbody>
          {Object.entries(values)
            .filter(([key]) => !LINE_KEYS.includes(key))
            .map(([key, value]) => (
            <tr key={key} className={readValues && key in readValues ? "corrected" : undefined}>
              <th scope="row">{label(key)}</th>
              <td>
                {formatValue(value)}
                {readValues && key in readValues && (
                  <span className="corrected-note"> corrected · read: {formatValue(readValues[key])}</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <LinesTable lines={lines} total={values.lines_total} premiumCheck={premiumCheck} readValues={readValues} />

      {result.problems.length > 0 && (
        <ul className="problems" aria-label="Problems">
          {result.problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}

      <StepsTable steps={result.steps} />
    </>
  );
}

/** One uploaded file: waiting, running (with elapsed time), its result, or its error. */
export function ResultCard({ item }: { item: QueueItem }) {
  const elapsed = useElapsed(item);
  const result = item.result;

  return (
    <article className="card" aria-label={`Result for ${item.file.name}`}>
      <header className="card-header">
        <h2>{item.file.name}</h2>
        {item.state === "waiting" && <span className="muted">Waiting…</span>}
        {item.state === "running" && (
          <span className="muted">
            <span className="spinner" aria-hidden="true" /> Reading invoice… {elapsed !== null ? formatSeconds(elapsed) : ""}
          </span>
        )}
        {item.state === "done" && result && <StatusBadge text={result.status} />}
        {item.state === "error" && <StatusBadge text="error" />}
      </header>

      {item.state === "error" && <p className="error-text" role="alert">{item.error}</p>}

      {result && (
        <>
          <InvoiceDetails result={result} />
          {elapsed !== null && <p className="muted small">Done in {formatSeconds(elapsed)}</p>}
        </>
      )}
    </article>
  );
}
