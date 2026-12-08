import { useEffect, useState } from "react";
import { ApiError, defaultApiOptions, type ApiOptions } from "../api";
import { formatWhen } from "../format";
import { cardUrl, getInfo, listRuns, runPath, type Run } from "../runs";
import { BrandBar } from "./BrandBar";
import { SmallLamp } from "./Lines";
import { RunStatusBadge } from "./RunPage";

/** The latest runs (/runs): every invoice HIRO got from Horizon's mailbox. */
export function RunsPage({ api: apiProp, brand = "Howden" }: { api?: ApiOptions; brand?: string }) {
  const [api] = useState<ApiOptions>(() => apiProp ?? defaultApiOptions());
  const [horizonUrl, setHorizonUrl] = useState<string | null>(null);
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    listRuns({}, api).then(
      (found) => active && setRuns(found),
      (e: unknown) => active && setError(e instanceof ApiError ? e.message : "Something went wrong."),
    );
    getInfo(api).then((info) => active && setHorizonUrl(info.horizon_url), () => undefined);
    return () => {
      active = false;
    };
  }, [api]);

  return (
    <>
      <BrandBar brand={brand} horizonUrl={horizonUrl} />
      <main className="page">
        <div className="page-header">
          <h1>Runs</h1>
          <a href="/">Upload PDFs by hand →</a>
        </div>
        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
        {!runs && !error && <p className="muted">Loading…</p>}
        {runs && runs.length === 0 && (
          <p className="muted">No runs yet. Inside Horizon, invoices arrive through the mailbox.</p>
        )}
        {runs && runs.length > 0 && (
          <table className="values runs" aria-label="Runs">
            <thead>
              <tr>
                <th>Card</th>
                <th>File</th>
                <th>Status</th>
                <th>Adds up</th>
                <th>Received</th>
                <th>Mail</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.id}>
                  <td>
                    {run.task_short_id ? (
                      cardUrl(run, horizonUrl) ? (
                        <a href={cardUrl(run, horizonUrl)!}>#{run.task_short_id}</a>
                      ) : (
                        `#${run.task_short_id}`
                      )
                    ) : (
                      "—"
                    )}
                  </td>
                  <td>
                    <a href={runPath(run.id)}>{run.title}</a>
                  </td>
                  <td>
                    <RunStatusBadge run={run} />
                  </td>
                  <td>
                    <SmallLamp addsUp={run.result?.values?.adds_up} />
                  </td>
                  <td>{formatWhen(run.created_at)}</td>
                  <td className="muted">{run.source?.subject ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </main>
    </>
  );
}
