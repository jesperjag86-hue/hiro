// Runs: the invoices HIRO keeps (the run service, runs/ in this project). Inside
// Horizon each card on the board links to /runs/<run id>. nginx sends /api/runs
// and /api/info to the run service (frontend/nginx.conf). No login.

import { ApiError, defaultApiOptions, errorDetail, type ApiOptions, type InvoiceResponse } from "./api";

export type RunStatus = "STAGED" | "RUNNING" | "READY" | "STORED";

export interface MailSource {
  mail_id: string;
  from?: string;
  subject?: string;
  url?: string; // the mail on Horizon's mail handler page
  received_at?: string;
}

export interface Run {
  id: string; // also the task id on Horizon's board
  title: string; // the PDF's file name
  status: RunStatus;
  status_label: string;
  source: MailSource | null;
  answer: InvoiceResponse | null; // the pipeline's whole answer
  result: string | null; // the one line on Horizon's card
  error: string | null; // why reading failed, if it did
  reads: number; // how often it was read (Read again)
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

/** The latest runs; with `mail`, only the runs from that mail (one mail, several PDFs). */
export async function listRuns(mail?: string, options: ApiOptions = defaultApiOptions()): Promise<Run[]> {
  const query = mail ? `?mail=${encodeURIComponent(mail)}` : "";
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
