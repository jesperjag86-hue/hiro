import { useEffect, useState } from "react";
import { ApiError, type ApiOptions, type Value } from "../api";
import { editorName } from "../editor";
import { formatValue, formatWhen, label } from "../format";
import { correctRun, letterSent, type Correction, type Run } from "../runs";

/** The values an employee can correct (invoices/corrections.py, CorrectionRules). */
const FIELDS = [
  "invoice_date",
  "due_date",
  "currency",
  "net",
  "vat",
  "total",
  "issuer",
  "customer",
  "invoice_number",
  "payment_reference",
  "payment_account",
];
const LINE_FIELDS = ["policy_number", "premium", "tax", "amount"];

function asText(value: Value | undefined): string {
  if (value === null || value === undefined) return "";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

function needName(): string | null {
  const name = editorName();
  return name ? null : "Type your name at the top of the page first.";
}

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : "Something went wrong.";
}

/** "Correct values": every value that can be corrected as an input; Save sends what changed. */
export function CorrectionForm({
  run,
  values,
  api,
  onSaved,
}: {
  run: Run;
  values: Record<string, Value>;
  api: ApiOptions;
  onSaved: (run: Run) => void;
}) {
  const lines = Array.isArray(values.lines) ? (values.lines as Record<string, Value>[]) : [];
  const current = (): Record<string, string> => {
    const out: Record<string, string> = {};
    for (const f of FIELDS) out[f] = asText(values[f]);
    lines.forEach((line, i) => LINE_FIELDS.forEach((f) => (out[`lines.${i}.${f}`] = asText(line[f]))));
    return out;
  };
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>>(current);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function start() {
    setDraft(current());
    setError(null);
    setOpen(true);
  }

  async function save() {
    const before = current();
    const changes = Object.entries(draft)
      .filter(([field, value]) => value.trim() !== before[field].trim())
      .map(([field, value]) => ({ field, value }));
    if (changes.length === 0) return setOpen(false);
    const missing = needName();
    if (missing) return setError(missing);
    setBusy(true);
    setError(null);
    try {
      onSaved(await correctRun(run.id, changes, editorName(), api));
      setOpen(false);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button type="button" className="secondary" onClick={start}>
        Correct values
      </button>
    );
  }
  const input = (field: string, wide = false) => (
    <input
      className={wide ? "wide" : undefined}
      aria-label={label(field.replace(/^lines\.(\d+)\./, (_, n) => `line ${Number(n) + 1} `))}
      value={draft[field] ?? ""}
      onChange={(e) => setDraft({ ...draft, [field]: e.target.value })}
    />
  );
  return (
    <section className="correction-form" aria-label="Correct values">
      <h2>Correct values</h2>
      <p className="muted small">
        Change what the pipeline misread. The read is kept as it was; your corrections are stored with your name.
        Amounts as plain numbers (1234.56 or 1.234,56), dates as YYYY-MM-DD.
      </p>
      <div className="correction-grid">
        {FIELDS.filter((f) => f in values || ["net", "vat", "total", "due_date", "invoice_date"].includes(f)).map((f) => (
          <label key={f}>
            <span>{label(f)}</span>
            {input(f, ["issuer", "customer", "payment_account"].includes(f))}
          </label>
        ))}
      </div>
      {lines.length > 0 && (
        <table className="lines correction-lines" aria-label="Correct lines">
          <thead>
            <tr>
              <th>#</th>
              <th>Description</th>
              {LINE_FIELDS.map((f) => (
                <th key={f}>{label(f)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {lines.map((line, i) => (
              <tr key={i}>
                <td>{i + 1}</td>
                <td className="small">{asText(line.description) || "—"}</td>
                {LINE_FIELDS.map((f) => (
                  <td key={f}>{input(`lines.${i}.${f}`)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {error && (
        <p className="error-text" role="alert">
          {error}
        </p>
      )}
      <div className="run-actions">
        <button type="button" className="primary" onClick={save} disabled={busy}>
          Save corrections
        </button>
        <button type="button" className="secondary" onClick={() => setOpen(false)} disabled={busy}>
          Cancel
        </button>
      </div>
    </section>
  );
}

/** Every correction of the latest read: what was read, what it became, who, when. */
export function CorrectionsList({ corrections }: { corrections: Correction[] }) {
  if (corrections.length === 0) return null;
  return (
    <section className="card same-mail" aria-label="Corrections">
      <h2>Corrections ({corrections.length})</h2>
      <table className="values">
        <thead>
          <tr>
            <th>Value</th>
            <th>Read</th>
            <th>Corrected to</th>
            <th>By</th>
            <th>When</th>
          </tr>
        </thead>
        <tbody>
          {corrections.map((c, i) => (
            <tr key={i}>
              <td>{label(c.field.replace(/^lines\.(\d+)\./, (_, n) => `line ${Number(n) + 1} `))}</td>
              <td className="muted">{formatValue(c.read_value)}</td>
              <td>
                <strong>{formatValue(c.new_value)}</strong>
              </td>
              <td>{c.corrected_by ?? "—"}</td>
              <td>{formatWhen(c.corrected_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/** The letter to the policyholder when premiums rose outside the index: the draft to check
 * and edit, copy or open in the mail program, then "Mark as sent". HIRO never sends it. */
export function LetterPanel({ run, api, onSent }: { run: Run; api: ApiOptions; onSent: (run: Run) => void }) {
  const draft = run.letter_draft;
  const [subject, setSubject] = useState(draft?.subject ?? "");
  const [text, setText] = useState(draft?.text ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const sent = run.letters ?? [];

  useEffect(() => {
    setSubject(draft?.subject ?? "");
    setText(draft?.text ?? "");
  }, [draft?.subject, draft?.text]);

  if (!draft && sent.length === 0) return null;

  async function markSent() {
    const missing = needName();
    if (missing) return setError(missing);
    setBusy(true);
    setError(null);
    try {
      onSent(await letterSent(run.id, { subject, text }, editorName(), api));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(`${subject}\n\n${text}`);
      setCopied(true);
    } catch {
      setError("Could not copy: select the text and copy it by hand.");
    }
  }

  const mailto = `mailto:?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(text)}`;
  return (
    <section className="card letter" aria-label="Letter to the policyholder">
      <h2>Letter to the policyholder</h2>
      {draft && (
        <>
          <p className="muted small">
            Premiums rose outside the insurer's index. Check and edit the draft, send it from your mail program, then
            mark it as sent. HIRO does not send it.
          </p>
          <label className="letter-field">
            <span>Subject</span>
            <input value={subject} onChange={(e) => setSubject(e.target.value)} aria-label="Subject" />
          </label>
          <label className="letter-field">
            <span>Text</span>
            <textarea rows={14} value={text} onChange={(e) => setText(e.target.value)} aria-label="Letter text" />
          </label>
          {error && (
            <p className="error-text" role="alert">
              {error}
            </p>
          )}
          <div className="run-actions">
            <button type="button" className="secondary" onClick={copy}>
              {copied ? "Copied ✓" : "Copy"}
            </button>
            <a className="button-link secondary" href={mailto}>
              Open in mail program
            </a>
            <button type="button" className="primary" onClick={markSent} disabled={busy || !text.trim()}>
              Mark as sent
            </button>
          </div>
        </>
      )}
      {sent.length > 0 && (
        <ul className="letters-sent" aria-label="Letters sent">
          {sent.map((letter, i) => (
            <li key={i}>
              ✓ Sent by {letter.sent_by ?? "someone"}, {formatWhen(letter.sent_at)}: “{letter.subject}”
              <details>
                <summary>The text as sent</summary>
                <pre>{letter.text}</pre>
              </details>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
