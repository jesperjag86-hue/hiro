import { useEffect, useState } from "react";
import { ApiError, defaultApiOptions, type ApiOptions } from "../api";
import { editorName } from "../editor";
import { formatValue, formatWhen } from "../format";
import {
  deletePolicyPremium,
  getInfo,
  getPremiums,
  setInsurer,
  setPolicyPremium,
  type InsurerIndex,
  type LastYearPremium,
  type PremiumIndex,
} from "../runs";
import { BrandBar } from "./BrandBar";

function number(text: string): number {
  return Number(text.trim().replace(/\s/g, "").replace(/,(?=\d{1,2}$)/, "."));
}

/** One insurer's range, editable in place. */
function InsurerRow({ insurer, onSave }: { insurer: InsurerIndex; onSave: (low: number, high: number) => Promise<void> }) {
  const [editing, setEditing] = useState(false);
  const [low, setLow] = useState(String(insurer.increase_min_pct));
  const [high, setHigh] = useState(String(insurer.increase_max_pct));
  if (!editing) {
    return (
      <tr>
        <td>
          <strong>{insurer.name}</strong>
        </td>
        <td>{insurer.country ?? "—"}</td>
        <td className="num">{insurer.increase_min_pct} %</td>
        <td className="num">{insurer.increase_max_pct} %</td>
        <td className="muted small">{insurer.aliases.join(", ") || "—"}</td>
        <td>
          <button type="button" className="link-button" onClick={() => setEditing(true)} aria-label={`Edit ${insurer.name}`}>
            Edit
          </button>
        </td>
      </tr>
    );
  }
  return (
    <tr className="editing">
      <td>
        <strong>{insurer.name}</strong>
      </td>
      <td>{insurer.country ?? "—"}</td>
      <td className="num">
        <input className="pct" value={low} onChange={(e) => setLow(e.target.value)} aria-label={`${insurer.name} lowest`} /> %
      </td>
      <td className="num">
        <input className="pct" value={high} onChange={(e) => setHigh(e.target.value)} aria-label={`${insurer.name} highest`} /> %
      </td>
      <td className="muted small">{insurer.aliases.join(", ") || "—"}</td>
      <td className="row-actions">
        <button type="button" className="link-button" onClick={() => onSave(number(low), number(high)).then(() => setEditing(false))}>
          Save
        </button>
        <button type="button" className="link-button muted" onClick={() => setEditing(false)}>
          Cancel
        </button>
      </td>
    </tr>
  );
}

/** One policy's premium from last year, editable in place. */
function PremiumRow({
  premium,
  onSave,
  onDelete,
}: {
  premium: LastYearPremium;
  onSave: (value: number) => Promise<void>;
  onDelete: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(String(premium.premium));
  return (
    <tr className={editing ? "editing" : undefined}>
      <td>{premium.insurer}</td>
      <td>{premium.policy_number}</td>
      <td>{premium.policyholder ?? "—"}</td>
      <td className="small">{premium.description ?? "—"}</td>
      <td className="num">
        {premium.currency ? `${premium.currency} ` : ""}
        {editing ? (
          <input className="amount" value={value} onChange={(e) => setValue(e.target.value)} aria-label={`Premium ${premium.policy_number}`} />
        ) : (
          formatValue(premium.premium)
        )}
      </td>
      <td className="row-actions">
        {editing ? (
          <>
            <button type="button" className="link-button" onClick={() => onSave(number(value)).then(() => setEditing(false))}>
              Save
            </button>
            <button type="button" className="link-button muted" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </>
        ) : (
          <>
            <button type="button" className="link-button" onClick={() => setEditing(true)} aria-label={`Edit ${premium.policy_number}`}>
              Edit
            </button>
            <button
              type="button"
              className="link-button danger"
              onClick={() => confirm(`Delete the premium of policy ${premium.policy_number}?`) && onDelete()}
              aria-label={`Delete ${premium.policy_number}`}
            >
              Delete
            </button>
          </>
        )}
      </td>
    </tr>
  );
}

/** The premium index (/premiums): each insurer's range for the increase from one year to the
 * next and last year's premiums, both editable; every change is kept with who made it. */
export function PremiumsPage({ api: apiProp, brand = "Howden" }: { api?: ApiOptions; brand?: string }) {
  const [api] = useState<ApiOptions>(() => apiProp ?? defaultApiOptions());
  const [horizonUrl, setHorizonUrl] = useState<string | null>(null);
  const [index, setIndex] = useState<PremiumIndex | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [newInsurer, setNewInsurer] = useState({ name: "", country: "", low: "", high: "", aliases: "" });
  const [newPremium, setNewPremium] = useState({ insurer: "", policy_number: "", premium: "", currency: "", policyholder: "" });

  useEffect(() => {
    let active = true;
    getPremiums(api).then(
      (found) => active && setIndex(found),
      (e: unknown) => active && setError(e instanceof ApiError ? e.message : "Something went wrong."),
    );
    getInfo(api).then((info) => active && setHorizonUrl(info.horizon_url), () => undefined);
    return () => {
      active = false;
    };
  }, [api]);

  /** Every change needs a name; the answer is the whole index again. */
  async function change(action: (by: string) => Promise<PremiumIndex>): Promise<void> {
    const by = editorName();
    if (!by) {
      setError("Type your name at the top of the page first.");
      throw new Error("no name");
    }
    setError(null);
    try {
      setIndex(await action(by));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong.");
      throw e;
    }
  }
  const quietly = (p: Promise<void>) => p.catch(() => undefined);

  return (
    <>
      <BrandBar brand={brand} horizonUrl={horizonUrl} />
      <main className="page premium-tables">
        <div className="page-header">
          <h1>Premium index</h1>
          <span className="page-links">
            <a href="/rules">Rules →</a>
            <a href="/runs">← Runs</a>
          </span>
        </div>
        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
        {!index && !error && <p className="muted">Loading…</p>}
        {index && (
          <>
            <p className="muted">
              A premium invoice is green when every policy's premium rose from {index.index_year} to {index.next_year}{" "}
              within its insurer's range, and red when one did not. The ranges start as examples: set each insurer's real
              indexation here. Every change is kept with your name.
            </p>
            <h2>
              Insurers: increase {index.index_year} → {index.next_year}
            </h2>
            <table className="values" aria-label="Insurers">
              <thead>
                <tr>
                  <th>Insurer</th>
                  <th>Country</th>
                  <th className="num">Lowest</th>
                  <th className="num">Highest</th>
                  <th>Also called</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {index.insurers.map((insurer) => (
                  <InsurerRow
                    key={insurer.name}
                    insurer={insurer}
                    onSave={(low, high) =>
                      change((by) => setInsurer(insurer.name, { increase_min_pct: low, increase_max_pct: high }, by, api))
                    }
                  />
                ))}
              </tbody>
            </table>
            <form
              className="add-row"
              aria-label="Add an insurer"
              onSubmit={(e) => {
                e.preventDefault();
                const n = newInsurer;
                const aliases = n.aliases.split(",").map((a) => a.trim()).filter(Boolean);
                quietly(
                  change((by) =>
                    setInsurer(n.name.trim(), { increase_min_pct: number(n.low), increase_max_pct: number(n.high), country: n.country, aliases }, by, api),
                  ).then(() => setNewInsurer({ name: "", country: "", low: "", high: "", aliases: "" })),
                );
              }}
            >
              <strong>Add an insurer</strong>
              <input placeholder="Name" value={newInsurer.name} onChange={(e) => setNewInsurer({ ...newInsurer, name: e.target.value })} aria-label="New insurer name" required />
              <input placeholder="Country" value={newInsurer.country} onChange={(e) => setNewInsurer({ ...newInsurer, country: e.target.value })} aria-label="New insurer country" />
              <input className="pct" placeholder="Low %" value={newInsurer.low} onChange={(e) => setNewInsurer({ ...newInsurer, low: e.target.value })} aria-label="New insurer lowest" required />
              <input className="pct" placeholder="High %" value={newInsurer.high} onChange={(e) => setNewInsurer({ ...newInsurer, high: e.target.value })} aria-label="New insurer highest" required />
              <input placeholder="Names on invoices, comma separated" value={newInsurer.aliases} onChange={(e) => setNewInsurer({ ...newInsurer, aliases: e.target.value })} aria-label="New insurer aliases" />
              <button type="submit" className="secondary">
                Add
              </button>
            </form>

            <h2>Premiums {index.index_year}</h2>
            {index.last_year_premiums.length === 0 ? (
              <p className="muted">No premiums from {index.index_year} yet.</p>
            ) : (
              <table className="values" aria-label={`Premiums ${index.index_year}`}>
                <thead>
                  <tr>
                    <th>Insurer</th>
                    <th>Policy</th>
                    <th>Policyholder</th>
                    <th>Cover</th>
                    <th className="num">Premium</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {index.last_year_premiums.map((p) => (
                    <PremiumRow
                      key={`${p.insurer}/${p.policy_number}`}
                      premium={p}
                      onSave={(value) => change((by) => setPolicyPremium({ ...p, premium: value, currency: p.currency ?? undefined, policyholder: p.policyholder ?? undefined, description: p.description ?? undefined }, by, api))}
                      onDelete={() => quietly(change((by) => deletePolicyPremium(p, by, api)))}
                    />
                  ))}
                </tbody>
              </table>
            )}
            <form
              className="add-row"
              aria-label="Add a premium"
              onSubmit={(e) => {
                e.preventDefault();
                const n = newPremium;
                quietly(
                  change((by) =>
                    setPolicyPremium({ insurer: n.insurer, policy_number: n.policy_number.trim(), premium: number(n.premium), year: index.index_year, currency: n.currency.trim() || undefined, policyholder: n.policyholder.trim() || undefined }, by, api),
                  ).then(() => setNewPremium({ insurer: "", policy_number: "", premium: "", currency: "", policyholder: "" })),
                );
              }}
            >
              <strong>Add a premium</strong>
              <select value={newPremium.insurer} onChange={(e) => setNewPremium({ ...newPremium, insurer: e.target.value })} aria-label="New premium insurer" required>
                <option value="">Insurer…</option>
                {index.insurers.map((i) => (
                  <option key={i.name}>{i.name}</option>
                ))}
              </select>
              <input placeholder="Policy number" value={newPremium.policy_number} onChange={(e) => setNewPremium({ ...newPremium, policy_number: e.target.value })} aria-label="New premium policy" required />
              <input className="amount" placeholder={`Premium ${index.index_year}`} value={newPremium.premium} onChange={(e) => setNewPremium({ ...newPremium, premium: e.target.value })} aria-label="New premium amount" required />
              <input className="pct" placeholder="Currency" value={newPremium.currency} onChange={(e) => setNewPremium({ ...newPremium, currency: e.target.value })} aria-label="New premium currency" />
              <input placeholder="Policyholder" value={newPremium.policyholder} onChange={(e) => setNewPremium({ ...newPremium, policyholder: e.target.value })} aria-label="New premium policyholder" />
              <button type="submit" className="secondary">
                Add
              </button>
            </form>

            {index.next_year_premiums.length > 0 && (
              <>
                <h2>Premiums {index.next_year}, from stored invoices</h2>
                <p className="muted small">
                  Storing a premium invoice keeps its premiums here: next year they are "last year's premium" for the
                  check.
                </p>
                <table className="values" aria-label={`Premiums ${index.next_year}`}>
                  <thead>
                    <tr>
                      <th>Insurer</th>
                      <th>Policy</th>
                      <th>Policyholder</th>
                      <th className="num">Premium</th>
                    </tr>
                  </thead>
                  <tbody>
                    {index.next_year_premiums.map((p) => (
                      <tr key={`${p.insurer}/${p.policy_number}`}>
                        <td>{p.insurer}</td>
                        <td>{p.policy_number}</td>
                        <td>{p.policyholder ?? "—"}</td>
                        <td className="num">
                          {p.currency ? `${p.currency} ` : ""}
                          {formatValue(p.premium)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}

            <h2>Changes</h2>
            {index.changes.length === 0 ? (
              <p className="muted">No changes yet.</p>
            ) : (
              <table className="values" aria-label="Changes">
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Who</th>
                    <th>What</th>
                    <th>Change</th>
                    <th>From</th>
                  </tr>
                </thead>
                <tbody>
                  {index.changes.map((c, i) => (
                    <tr key={i}>
                      <td className="small">{formatWhen(c.changed_at)}</td>
                      <td>{c.changed_by ?? "—"}</td>
                      <td>{c.item}</td>
                      <td className="small">
                        {c.field === "added" || c.field === "deleted" ? (
                          c.field
                        ) : (
                          <>
                            {c.field.replace(/_/g, " ")}: {formatValue(c.old_value)} → <strong>{formatValue(c.new_value)}</strong>
                          </>
                        )}
                      </td>
                      <td className="small muted">
                        {c.source?.startsWith("run ") ? <a href={`/runs/${encodeURIComponent(c.source.slice(4))}`}>stored invoice</a> : "this page"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </main>
    </>
  );
}
