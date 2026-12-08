import { useCallback, useEffect, useState } from "react";
import { ApiError, defaultApiOptions, type ApiOptions } from "../api";
import { formatWhen } from "../format";
import { bookingUrl, cardUrl, getInfo, getRun, listRuns, readAgain, runPath, storeRun, type Run } from "../runs";
import { editorName } from "../editor";
import { BrandBar } from "./BrandBar";
import { InvoiceDetails } from "./ResultCard";
import { ChecksPanel } from "./Checks";
import { CorrectionForm, CorrectionsList, LetterPanel } from "./Review";

export interface RunPageProps {
  id: string; // the run id from the URL: /runs/<id>
  api?: ApiOptions;
  brand?: string;
  pollMs?: number; // how often a run still being read is checked
}

export function RunStatusBadge({ run }: { run: Run }) {
  return <span className={`badge badge-run-${run.status.toLowerCase()}`}>{run.status_label}</span>;
}

/** One run: the invoice one card on Horizon's board stands for. */
export function RunPage({ id, api: apiProp, brand = "Howden", pollMs = 3000 }: RunPageProps) {
  const [api] = useState<ApiOptions>(() => apiProp ?? defaultApiOptions());
  const [horizonUrl, setHorizonUrl] = useState<string | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [sameMail, setSameMail] = useState<Run[]>([]);
  const [samePdf, setSamePdf] = useState<Run[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const fail = useCallback((e: unknown) => {
    setError(e instanceof ApiError ? e.message : "Something went wrong.");
  }, []);

  useEffect(() => {
    let active = true;
    getRun(id, api, editorName()).then((found) => active && setRun(found), (e) => active && fail(e));
    getInfo(api).then((info) => active && setHorizonUrl(info.horizon_url), () => undefined);
    return () => {
      active = false;
    };
  }, [api, id, fail]);

  // Waiting or being read: check again until the result is there.
  useEffect(() => {
    if (run?.status !== "RUNNING" && run?.status !== "STAGED") return;
    const timer = setTimeout(() => getRun(id, api, editorName()).then(setRun, fail), pollMs);
    return () => clearTimeout(timer);
  }, [run, id, api, pollMs, fail]);

  // One mail can bring several invoices: each has its own run (and card); link the others.
  const mailId = run?.source?.mail_id;
  useEffect(() => {
    if (!mailId) return;
    let active = true;
    listRuns({ mail: mailId }, api).then(
      (runs) => active && setSameMail(runs.filter((r) => r.id !== id)),
      () => undefined, // only a convenience
    );
    return () => {
      active = false;
    };
  }, [mailId, id, api]);

  // The same PDF can arrive again (another mail): its other runs.
  const pdfSha = run?.pdf_sha256;
  useEffect(() => {
    if (!pdfSha) return;
    let active = true;
    listRuns({ pdf: pdfSha }, api).then(
      (runs) => active && setSamePdf(runs.filter((r) => r.id !== id)),
      () => undefined,
    );
    return () => {
      active = false;
    };
  }, [pdfSha, id, api]);

  async function act(action: (id: string, api: ApiOptions) => Promise<Run>) {
    if (!run) return;
    setBusy(true);
    setError(null);
    try {
      setRun(await action(run.id, api));
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  const reading = run?.status === "RUNNING" || run?.status === "STAGED";
  // What the employee sees: the read's values, or with their corrections on top.
  const shown =
    run?.answer && run.corrected
      ? { ...run.answer, invoice: { ...run.answer.invoice, values: run.corrected.values } }
      : run?.answer;
  const premiumCheck = run?.corrected ? run.corrected.premium_check : run?.result?.premium_check;

  return (
    <>
      <BrandBar brand={brand} horizonUrl={horizonUrl} />
      <main className="page">
        <p className="small">
          <a href="/runs">← All runs</a>
        </p>

        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
        {!run && !error && <p className="muted">Loading…</p>}

        {run && (
          <article className="card" aria-label={`Run ${run.title}`}>
            <header className="card-header">
              <h1 className="run-title">{run.title}</h1>
              <RunStatusBadge run={run} />
            </header>
            <p className="muted small">
              {run.task_short_id && (
                <>
                  {cardUrl(run, horizonUrl) ? (
                    <a href={cardUrl(run, horizonUrl)!}>Card #{run.task_short_id} ↗</a>
                  ) : (
                    <>Card #{run.task_short_id}</>
                  )}
                  {" · "}
                </>
              )}
              Run <code>{run.id}</code> · received {formatWhen(run.created_at)}
              {run.reads > 1 && <> · read {run.reads} times</>} ·{" "}
              <a href={run.pdf_url} target="_blank" rel="noreferrer">
                Open the PDF
              </a>
            </p>
            {run.source && (
              <p className="small">
                ✉ Received by mail from {run.source.from ?? "an unknown sender"}
                {run.source.subject && <>: “{run.source.subject}”</>}
                {run.source.url && (
                  <>
                    {" · "}
                    <a href={run.source.url} target="_blank" rel="noreferrer">
                      open the mail
                    </a>
                  </>
                )}
              </p>
            )}

            {reading && (
              <p className="muted">
                <span className="spinner" aria-hidden="true" />{" "}
                {run.status === "STAGED" ? "Waiting to be read…" : "Reading the invoice…"} This page updates by itself.
              </p>
            )}
            {!reading && run.error && (
              <p className="error-text" role="alert">
                Could not read the PDF: {run.error}. Needs a manual check.
              </p>
            )}
            {!reading && !run.error && run.result && (
              <p className="run-result">{run.card_line ?? run.corrected?.summary ?? run.result.summary}</p>
            )}

            {!reading && shown && (
              <InvoiceDetails result={shown} premiumCheck={premiumCheck} readValues={run.corrected?.read_values} />
            )}
            {!reading && shown && (
              <ChecksPanel
                checks={run.checks}
                lines={Array.isArray(shown.invoice.values.lines) ? (shown.invoice.values.lines as never) : []}
              />
            )}

            <div className="run-actions">
              {run.status === "READY" && (
                <>
                  <button
                    type="button"
                    className="primary"
                    onClick={() => act((runId, options) => storeRun(runId, options, editorName()))}
                    disabled={busy}
                  >
                    {run.error ? "Mark as handled" : "Store the result"}
                  </button>
                  <button type="button" className="secondary" onClick={() => act(readAgain)} disabled={busy}>
                    Read again
                  </button>
                </>
              )}
              {run.status === "STORED" && (
                <p className="stored" role="status">
                  ✓ {run.error ? "Marked as handled" : "Stored"}
                  {run.stored_by ? ` by ${run.stored_by}` : ""}, {formatWhen(run.stored_at)}. The card in Horizon is
                  completed.
                  {run.result?.premium_check?.insurer && " Its premiums are kept for next year's premium index check."}{" "}
                  {!run.error && (
                    <a href={bookingUrl(run.id, api)} download>
                      Download the booking file (CSV)
                    </a>
                  )}
                </p>
              )}
            </div>
            {run.status === "READY" && !run.error && shown && (
              <CorrectionForm run={run} values={shown.invoice.values} api={api} onSaved={setRun} />
            )}
          </article>
        )}

        {run && <LetterPanel run={run} api={api} onSent={setRun} />}
        {run && run.corrections && <CorrectionsList corrections={run.corrections} />}

        {run && run.history.length > 0 && (
          <section className="card same-mail" aria-label="Reads">
            <h2>Reads ({run.history.length})</h2>
            <table className="values reads">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Read</th>
                  <th>Settings</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                {[...run.history].reverse().map((read) => (
                  <tr key={read.number}>
                    <td>{read.number}</td>
                    <td>{read.finished_at ? formatWhen(read.finished_at) : "reading…"}</td>
                    <td>
                      <code>{read.settings_hash ?? "—"}</code>
                    </td>
                    <td className={read.error ? "error-text" : undefined}>{read.error ?? read.result?.summary ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="muted small">
              PDF fingerprint (SHA-256) <code>{run.pdf_sha256.slice(0, 16)}…</code> · settings: a hash of
              hyperparams.py, the same settings give the same hash.
            </p>
          </section>
        )}

        {samePdf.length > 0 && (
          <section className="card same-mail" aria-label="The same PDF in other runs">
            <h2>The same PDF in other runs ({samePdf.length})</h2>
            <ul>
              {samePdf.map((other) => (
                <li key={other.id}>
                  <a href={runPath(other.id)}>{other.title}</a> · {formatWhen(other.created_at)}{" "}
                  <RunStatusBadge run={other} />
                </li>
              ))}
            </ul>
          </section>
        )}

        {sameMail.length > 0 && (
          <section className="card same-mail" aria-label="Also from this mail">
            <h2>Also from this mail ({sameMail.length})</h2>
            <ul>
              {sameMail.map((other) => (
                <li key={other.id}>
                  <a href={runPath(other.id)}>{other.title}</a> <RunStatusBadge run={other} />
                </li>
              ))}
            </ul>
          </section>
        )}
      </main>
    </>
  );
}
