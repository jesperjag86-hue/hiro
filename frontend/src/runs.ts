// Runs: the invoices HIRO keeps (the run service, runs/ in this project). Inside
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

export function getRun(id: string, options: ApiOptions = defaultApiOptions()): Promise<Run> {
  return call<Run>(`/runs/${encodeURIComponent(id)}`, options);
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
export function storeRun(id: string, options: ApiOptions = defaultApiOptions()): Promise<Run> {
  return call<Run>(`/runs/${encodeURIComponent(id)}/store`, options, { method: "POST" });
}

/** Read the PDF again with the settings in hyperparams.py now; the card goes back to Running. */
export function readAgain(id: string, options: ApiOptions = defaultApiOptions()): Promise<Run> {
  return call<Run>(`/runs/${encodeURIComponent(id)}/read-again`, options, { method: "POST" });
}
