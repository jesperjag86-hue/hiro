// Runs: the invoices HIRO keeps (the service, backend/service/ in this project). Inside
// Horizon each card on the board links to /runs/<run id>. nginx sends /api/runs
// and /api/info to the run service (frontend/nginx.conf). No login.

import { ApiError, defaultApiOptions, errorDetail, type ApiOptions, type InvoiceResponse, type Value } from "./api";

export type RunStatus = "STAGED" | "RUNNING" | "READY" | "STORED";

export interface MailSource {
  mail_id: string;
  from?: string;
  subject?: string;
  url?: string; // the mail on Horizon's mail handler page
  received_at?: string;
}

/** What a read found (the result columns in HIRO's database). */
export interface RunResult {
  summary: string; // the one line on Horizon's card
  outcome?: string | null; // ok | partial | failed
  values?: Record<string, Value>; // the invoice's values (insurance: lines, adds_up, ...)
  problems?: string[];
  error?: string | null;
  premium_check?: PremiumCheck | null; // premium invoices: each policy's increase against the insurer's index
  checks?: Checks | null; // the checks when it was read (the run page shows them as they are now)
}

/** One policy line compared with last year's premium (invoices/premiums.py). */
export interface PremiumLine {
  line: number; // its place in values.lines
  policy_number: string;
  premium: number | null; // this year, before tax
  last_year: number | null; // null: no premium from last year is known
  increase_pct: number | null;
  within: boolean | null; // within the insurer's index range
}

/** The premium index check of one invoice: green when every checked policy is within the range. */
export interface PremiumCheck {
  issuer: string | null; // as on the invoice
  insurer: string | null; // the insurer in the index, null when not found
  year_from: number;
  year_to: number;
  increase_min_pct: number | null;
  increase_max_pct: number | null;
  lines: PremiumLine[];
  checked: number;
  outside: number;
  ok: boolean | null; // null: nothing could be checked
  note: string | null;
}

/** The premium index (GET /api/premiums): the insurers' ranges and last year's premiums. */
export interface InsurerIndex {
  name: string;
  index_year: number;
  country: string | null;
  increase_min_pct: number;
  increase_max_pct: number;
  aliases: string[];
  updated_at: string | null;
}

export interface LastYearPremium {
  insurer: string;
  policy_number: string;
  year: number;
  premium: number;
  currency: string | null;
  policyholder: string | null;
  description: string | null;
}

export interface PremiumIndex {
  index_year: number;
  next_year: number;
  insurers: InsurerIndex[];
  last_year_premiums: LastYearPremium[];
  next_year_premiums: LastYearPremium[]; // from stored invoices: next year's "last year"
  changes: PremiumChange[];
}

/** One time the run's PDF was read (Read again adds one); nothing is overwritten. */
export interface Read {
  number: number; // 1 = the first read
  started_at: string | null;
  finished_at: string | null; // null while it is being read
  outcome: string | null; // ok | partial | failed
  settings_hash: string | null; // the same hyperparams.py, the same hash
  result: RunResult | null;
  error: string | null;
}

export interface Run {
  id: string; // also the task id on Horizon's board
  task_short_id: string | null; // the card's number in Horizon (#by6f), once known
  title: string; // the PDF's file name
  status: RunStatus;
  status_label: string;
  source: MailSource | null;
  answer: InvoiceResponse | null; // the latest read's whole answer (only when one run is fetched)
  result: RunResult | null; // the latest read's result; result.summary is the line on Horizon's card
  error: string | null; // why reading failed, if it did
  reads: number; // how often it was read (Read again)
  history: Read[]; // every read, oldest first
  settings_hash: string | null; // the settings of the latest read
  pdf_sha256: string; // the PDF's fingerprint: the same PDF, the same value
  pdf_url: string;
  created_at: string;
  started_at: string | null;
  ready_at: string | null;
  stored_at: string | null;
  stored_by?: string | null;
  // Only when one run is fetched:
  corrections?: Correction[]; // of the latest read
  corrected?: Corrected | null; // the values with the corrections on top; null: none
  letter_draft?: LetterDraft | null; // premiums outside the index: a letter to the policyholder
  letters?: SentLetter[];
  checks?: Checks | null; // the checks now (invoices/checks/, one file per check)
  card_line?: string | null; // the line on Horizon's card now
}

/** ok: green · bad: red, a person must look · warn: amber · none: not checked (the note says why). */
export type CheckStatus = "ok" | "bad" | "warn" | "none";

export interface Check {
  status: CheckStatus;
  note: string;
  label?: string; // its name on the page (invoices/checks/__init__.py, CHECKS)
  source?: string; // where it is calculated: "backend/invoices/checks/policy.py · check_policy"
  [detail: string]: unknown;
}

export interface Checks {
  status: CheckStatus; // the worst of them, without the due date
  duplicate: Check & { runs: { id: string; title: string; task_short_id: string | null; reason: string }[] };
  payment: Check & { account: string | null; known: string[] };
  policy: Check & { lines: { line: number; policy_number: string; found: boolean | null; differences: string[]; ok: boolean | null }[] };
  tax: Check & { lines: { line: number; cover: string | null; rate_pct: number | null; expected: number | null; tax: number | null; ok: boolean | null }[] };
  commission: Check & { expected: number | null; stated: number | null; currency?: string; lines: { line: number; cover: string | null; rate_pct: number; commission: number }[] };
  policies: Check & { missing: { policy_number: string; premium: number; currency?: string | null; description?: string | null }[]; new: string[] };
  due: Check & { due_date: string | null; days: number | null };
}

export interface TaxRule {
  country: string;
  cover: string;
  rate_pct: number | null; // null: not checked
  note: string | null;
}

export interface CommissionRate {
  insurer: string; // * = every insurer
  cover: string; // * = every cover
  rate_pct: number;
}

export interface PaymentAccount {
  insurer: string;
  account: string;
  note: string | null;
}

export interface Rules {
  tax_rules: TaxRule[];
  commission_rates: CommissionRate[];
  payment_accounts: PaymentAccount[];
  changes: PremiumChange[];
}

/** A value an employee corrected (invoices/corrections.py). field: "total", "lines.3.premium". */
export interface Correction {
  read_number: number;
  field: string;
  read_value: Value;
  new_value: Value;
  corrected_by: string | null;
  corrected_at: string;
}

export interface Corrected {
  values: Record<string, Value>;
  premium_check: PremiumCheck | null;
  read_values: Record<string, Value>; // field -> what the pipeline read
  summary: string; // the card's new line
}

export interface LetterDraft {
  language: string;
  subject: string;
  text: string;
}

export interface SentLetter {
  subject: string;
  text: string;
  sent_by: string | null;
  sent_at: string;
}

export interface PremiumChange {
  table: string; // insurers | last_year_premiums
  item: string; // "Tryg 2026", "Tryg 40-118-0233 2026"
  field: string; // the column, or added / deleted
  old_value: Value;
  new_value: Value;
  changed_by: string | null;
  source: string | null; // page | run <id>
  changed_at: string;
}

export interface Accuracy {
  stored_runs: number;
  corrected_runs: number;
  fields: { field: string; corrected_runs: number; right_pct: number | null }[];
}

export interface Info {
  app: string;
  horizon_url: string | null; // Horizon's board, for "← Horizon"
}

/** The card in Horizon: its page /t/<number>, or null when the number or Horizon's address is unknown. */
export function cardUrl(run: Run, horizonUrl: string | null): string | null {
  return run.task_short_id && horizonUrl ? `${horizonUrl.replace(/\/$/, "")}/t/${run.task_short_id}` : null;
}

/** The page for one run: what each card on Horizon's board links to. */
export function runPath(id: string): string {
  return `/runs/${encodeURIComponent(id)}`;
}

async function call<T>(path: string, options: ApiOptions, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await options.fetchFn(`${options.base}${path}`, init);
  } catch {
    throw new ApiError("Could not reach HIRO. Check your connection and try again.");
  }
  if (!response.ok) throw new ApiError(await errorDetail(response), response.status);
  return (await response.json()) as T;
}

export function getInfo(options: ApiOptions = defaultApiOptions()): Promise<Info> {
  return call<Info>("/info", options);
}

export function getPremiums(options: ApiOptions = defaultApiOptions()): Promise<PremiumIndex> {
  return call<PremiumIndex>("/premiums", options);
}

export function getRun(id: string, options: ApiOptions = defaultApiOptions(), by = ""): Promise<Run> {
  return call<Run>(`/runs/${encodeURIComponent(id)}${by ? `?by=${encodeURIComponent(by)}` : ""}`, options);
}

function send(method: string, body: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

/** Corrections of values the pipeline misread: field ("total", "lines.3.premium") and the new value. */
export function correctRun(
  id: string,
  changes: { field: string; value: Value }[],
  by: string,
  options: ApiOptions = defaultApiOptions(),
): Promise<Run> {
  return call<Run>(`/runs/${encodeURIComponent(id)}/corrections`, options, send("POST", { by, changes }));
}

/** The letter to the policyholder has been sent (by the employee, from their mail program). */
export function letterSent(
  id: string,
  letter: { subject: string; text: string },
  by: string,
  options: ApiOptions = defaultApiOptions(),
): Promise<Run> {
  return call<Run>(`/runs/${encodeURIComponent(id)}/letter`, options, send("POST", { by, ...letter }));
}

export function getRules(options: ApiOptions = defaultApiOptions()): Promise<Rules> {
  return call<Rules>("/rules", options);
}

export function setTaxRule(
  rule: { country: string; cover: string; rate_pct: number | null },
  by: string,
  options: ApiOptions = defaultApiOptions(),
): Promise<Rules> {
  return call<Rules>("/rules/tax", options, send("PUT", { by, ...rule, rate_pct: rule.rate_pct ?? "" }));
}

export function setCommissionRate(
  rate: { insurer: string; cover: string; rate_pct: number },
  by: string,
  options: ApiOptions = defaultApiOptions(),
): Promise<Rules> {
  return call<Rules>("/rules/commission", options, send("PUT", { by, ...rate }));
}

export function addPaymentAccount(
  account: { insurer: string; account: string },
  by: string,
  options: ApiOptions = defaultApiOptions(),
): Promise<Rules> {
  return call<Rules>("/rules/accounts", options, send("PUT", { by, ...account }));
}

export function deletePaymentAccount(
  account: { insurer: string; account: string },
  by: string,
  options: ApiOptions = defaultApiOptions(),
): Promise<Rules> {
  const query = new URLSearchParams({ insurer: account.insurer, account: account.account, by });
  return call<Rules>(`/rules/accounts?${query}`, options, { method: "DELETE" });
}

/** The booking file (CSV, for the finance system) of one stored invoice, or of all of them. */
export function bookingUrl(id: string | null, options: ApiOptions = defaultApiOptions()): string {
  return id ? `${options.base}/runs/${encodeURIComponent(id)}/booking.csv` : `${options.base}/bookings.csv`;
}

export function getAccuracy(options: ApiOptions = defaultApiOptions()): Promise<Accuracy> {
  return call<Accuracy>("/accuracy", options);
}

export function setInsurer(
  name: string,
  values: { increase_min_pct: number; increase_max_pct: number; country?: string; aliases?: string[] },
  by: string,
  options: ApiOptions = defaultApiOptions(),
): Promise<PremiumIndex> {
  return call<PremiumIndex>(`/premiums/insurers/${encodeURIComponent(name)}`, options, send("PUT", { by, ...values }));
}

export function setPolicyPremium(
  row: { insurer: string; policy_number: string; premium: number; year?: number; currency?: string; policyholder?: string; description?: string },
  by: string,
  options: ApiOptions = defaultApiOptions(),
): Promise<PremiumIndex> {
  return call<PremiumIndex>("/premiums/policies", options, send("PUT", { by, ...row }));
}

export function deletePolicyPremium(
  row: { insurer: string; policy_number: string; year: number },
  by: string,
  options: ApiOptions = defaultApiOptions(),
): Promise<PremiumIndex> {
  const path = [row.insurer, row.policy_number, String(row.year)].map(encodeURIComponent).join("/");
  return call<PremiumIndex>(`/premiums/policies/${path}?by=${encodeURIComponent(by)}`, options, { method: "DELETE" });
}

/** The latest runs; only those from one mail (several PDFs), or of one PDF (every time it arrived). */
export async function listRuns(
  filter: { mail?: string; pdf?: string } = {},
  options: ApiOptions = defaultApiOptions(),
): Promise<Run[]> {
  const params = new URLSearchParams(Object.entries(filter).filter((e): e is [string, string] => Boolean(e[1])));
  const query = params.size ? `?${params}` : "";
  return (await call<{ runs: Run[] }>(`/runs${query}`, options)).runs;
}

/** The result is checked: Horizon moves the card to Completed. */
export function storeRun(id: string, options: ApiOptions = defaultApiOptions(), by = ""): Promise<Run> {
  return call<Run>(`/runs/${encodeURIComponent(id)}/store`, options, send("POST", { by }));
}

/** Read the PDF again with the settings in hyperparams.py now; the card goes back to Running. */
export function readAgain(id: string, options: ApiOptions = defaultApiOptions()): Promise<Run> {
  return call<Run>(`/runs/${encodeURIComponent(id)}/read-again`, options, { method: "POST" });
}
