import { useEffect, useState } from "react";
import { ApiError, defaultApiOptions, type ApiOptions } from "../api";
import { editorName } from "../editor";
import { formatValue, formatWhen, label } from "../format";
import {
  addPaymentAccount,
  deletePaymentAccount,
  getInfo,
  getRules,
  setCommissionRate,
  setTaxRule,
  type Rules,
} from "../runs";
import { BrandBar } from "./BrandBar";

function rate(text: string): number | null {
  const t = text.trim().replace(",", ".");
  return t === "" ? null : Number(t);
}

/** A rate, editable in place; empty means "not checked" where allowed. */
function RateCell({
  value,
  emptyAllowed,
  name,
  onSave,
}: {
  value: number | null;
  emptyAllowed?: boolean;
  name: string;
  onSave: (value: number | null) => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(value === null ? "" : String(value));
  if (!editing) {
    return (
      <>
        <td className="num">{value === null ? <span className="muted">not checked</span> : `${value} %`}</td>
        <td>
          <button type="button" className="link-button" onClick={() => setEditing(true)} aria-label={`Edit ${name}`}>
            Edit
          </button>
        </td>
      </>
    );
  }
  return (
    <>
      <td className="num">
        <input className="pct" value={text} onChange={(e) => setText(e.target.value)} aria-label={`${name} rate`} placeholder={emptyAllowed ? "empty: not checked" : ""} /> %
      </td>
      <td className="row-actions">
        <button
          type="button"
          className="link-button"
          onClick={() => onSave(emptyAllowed ? rate(text) : (rate(text) ?? 0)).then(() => setEditing(false), () => undefined)}
        >
          Save
        </button>
        <button type="button" className="link-button muted" onClick={() => setEditing(false)}>
          Cancel
        </button>
      </td>
    </>
  );
}

/** The rules of the invoice checks (/rules): tax per country and cover, the broker's commission,
 * the insurers' known payment accounts. Every change is kept with who made it. */
export function RulesPage({ api: apiProp, brand = "Howden" }: { api?: ApiOptions; brand?: string }) {
  const [api] = useState<ApiOptions>(() => apiProp ?? defaultApiOptions());
  const [horizonUrl, setHorizonUrl] = useState<string | null>(null);
  const [rules, setRules] = useState<Rules | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [newTax, setNewTax] = useState({ country: "", cover: "", rate: "" });
  const [newRate, setNewRate] = useState({ insurer: "*", cover: "*", rate: "" });
  const [newAccount, setNewAccount] = useState({ insurer: "", account: "" });

  useEffect(() => {
    let active = true;
    getRules(api).then(
      (found) => active && setRules(found),
      (e: unknown) => active && setError(e instanceof ApiError ? e.message : "Something went wrong."),
    );
    getInfo(api).then((info) => active && setHorizonUrl(info.horizon_url), () => undefined);
    return () => {
      active = false;
    };
  }, [api]);

  async function change(action: (by: string) => Promise<Rules>): Promise<void> {
    const by = editorName();
    if (!by) {
      setError("Type your name at the top of the page first.");
      throw new Error("no name");
    }
    setError(null);
    try {
      setRules(await action(by));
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
          <h1>Rules of the checks</h1>
          <span className="page-links">
            <a href="/premiums">Premium index →</a>
            <a href="/runs">← Runs</a>
          </span>
        </div>
        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
        {!rules && !error && <p className="muted">Loading…</p>}
        {rules && (
          <>
            <p className="muted">
              HIRO checks every invoice line against these rules. They start as examples: UK insurance premium tax
              (12 %) and Danish damage insurance tax (1.1 %) are the standard rates, the other figures must be checked
              with your tax adviser and your agreements with the insurers. Every change is kept with your name.
            </p>

            <h2>Tax per country and cover</h2>
            <table className="values" aria-label="Tax rules">
              <thead>
                <tr>
                  <th>Country</th>
                  <th>Cover</th>
                  <th className="num">Rate</th>
                  <th />
                  <th>Note</th>
                </tr>
              </thead>
              <tbody>
                {rules.tax_rules.map((r) => (
                  <tr key={`${r.country}/${r.cover}`}>
                    <td>{r.country}</td>
                    <td>{label(r.cover)}</td>
                    <RateCell
                      value={r.rate_pct}
                      emptyAllowed
                      name={`${r.country} ${r.cover}`}
                      onSave={(value) => change((by) => setTaxRule({ country: r.country, cover: r.cover, rate_pct: value }, by, api))}
                    />
                    <td className="muted small">{r.note ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <form
              className="add-row"
              aria-label="Add a tax rule"
              onSubmit={(e) => {
                e.preventDefault();
                quietly(
                  change((by) => setTaxRule({ country: newTax.country.trim(), cover: newTax.cover.trim(), rate_pct: rate(newTax.rate) }, by, api)).then(
                    () => setNewTax({ country: "", cover: "", rate: "" }),
                  ),
                );
              }}
            >
              <strong>Add a tax rule</strong>
              <input placeholder="Country" value={newTax.country} onChange={(e) => setNewTax({ ...newTax, country: e.target.value })} aria-label="New tax country" required />
              <input placeholder="Cover (building, motor, …)" value={newTax.cover} onChange={(e) => setNewTax({ ...newTax, cover: e.target.value })} aria-label="New tax cover" required />
              <input className="pct" placeholder="%" value={newTax.rate} onChange={(e) => setNewTax({ ...newTax, rate: e.target.value })} aria-label="New tax rate" />
              <button type="submit" className="secondary">
                Add
              </button>
            </form>

            <h2>Commission</h2>
            <p className="muted small">
              The broker's commission in percent of the premium before tax. The most specific rate applies: insurer and
              cover, the insurer's (cover *), the cover's (insurer *), then * *.
            </p>
            <table className="values" aria-label="Commission rates">
              <thead>
                <tr>
                  <th>Insurer</th>
                  <th>Cover</th>
                  <th className="num">Rate</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rules.commission_rates.map((r) => (
                  <tr key={`${r.insurer}/${r.cover}`}>
                    <td>{r.insurer === "*" ? "every insurer" : r.insurer}</td>
                    <td>{r.cover === "*" ? "every cover" : label(r.cover)}</td>
                    <RateCell
                      value={r.rate_pct}
                      name={`commission ${r.insurer} ${r.cover}`}
                      onSave={(value) => change((by) => setCommissionRate({ insurer: r.insurer, cover: r.cover, rate_pct: value ?? 0 }, by, api))}
                    />
                  </tr>
                ))}
              </tbody>
            </table>
            <form
              className="add-row"
              aria-label="Add a commission rate"
              onSubmit={(e) => {
                e.preventDefault();
                quietly(
                  change((by) => setCommissionRate({ insurer: newRate.insurer.trim() || "*", cover: newRate.cover.trim() || "*", rate_pct: rate(newRate.rate) ?? 0 }, by, api)).then(
                    () => setNewRate({ insurer: "*", cover: "*", rate: "" }),
                  ),
                );
              }}
            >
              <strong>Add a rate</strong>
              <input placeholder="Insurer or *" value={newRate.insurer} onChange={(e) => setNewRate({ ...newRate, insurer: e.target.value })} aria-label="New rate insurer" />
              <input placeholder="Cover or *" value={newRate.cover} onChange={(e) => setNewRate({ ...newRate, cover: e.target.value })} aria-label="New rate cover" />
              <input className="pct" placeholder="%" value={newRate.rate} onChange={(e) => setNewRate({ ...newRate, rate: e.target.value })} aria-label="New rate" required />
              <button type="submit" className="secondary">
                Add
              </button>
            </form>

            <h2>Known payment accounts</h2>
            <p className="muted small">
              An invoice that names another account than its insurer's known ones is red: possible invoice fraud. Add an
              account only after confirming it with the insurer.
            </p>
            <table className="values" aria-label="Payment accounts">
              <thead>
                <tr>
                  <th>Insurer</th>
                  <th>Account</th>
                  <th>Note</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rules.payment_accounts.map((a) => (
                  <tr key={`${a.insurer}/${a.account}`}>
                    <td>{a.insurer}</td>
                    <td>{a.account}</td>
                    <td className="muted small">{a.note ?? ""}</td>
                    <td>
                      <button
                        type="button"
                        className="link-button danger"
                        aria-label={`Delete ${a.account}`}
                        onClick={() => confirm(`Delete ${a.insurer}'s account ${a.account}?`) && quietly(change((by) => deletePaymentAccount(a, by, api)))}
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <form
              className="add-row"
              aria-label="Add a payment account"
              onSubmit={(e) => {
                e.preventDefault();
                quietly(change((by) => addPaymentAccount({ insurer: newAccount.insurer.trim(), account: newAccount.account.trim() }, by, api)).then(
                  () => setNewAccount({ insurer: "", account: "" }),
                ));
              }}
            >
              <strong>Add an account</strong>
              <input placeholder="Insurer" value={newAccount.insurer} onChange={(e) => setNewAccount({ ...newAccount, insurer: e.target.value })} aria-label="New account insurer" required />
              <input className="wide-input" placeholder="Account (as on the invoice)" value={newAccount.account} onChange={(e) => setNewAccount({ ...newAccount, account: e.target.value })} aria-label="New account" required />
              <button type="submit" className="secondary">
                Add
              </button>
            </form>

            <h2>Changes</h2>
            {rules.changes.length === 0 ? (
              <p className="muted">No changes yet.</p>
            ) : (
              <table className="values" aria-label="Changes">
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Who</th>
                    <th>What</th>
                    <th>Change</th>
                  </tr>
                </thead>
                <tbody>
                  {rules.changes.map((c, i) => (
                    <tr key={i}>
                      <td className="small">{formatWhen(c.changed_at)}</td>
                      <td>{c.changed_by ?? "—"}</td>
                      <td>
                        {label(c.table)}: {c.item}
                      </td>
                      <td className="small">
                        {c.field === "added" || c.field === "deleted" ? (
                          `${c.field} ${formatValue(c.field === "added" ? c.new_value : c.old_value)}`
                        ) : (
                          <>
                            {formatValue(c.old_value)} → <strong>{formatValue(c.new_value)}</strong>
                          </>
                        )}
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
