import { vi } from "vitest";
import type { ApiOptions, InvoiceResponse } from "./api";

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export function pdfFile(name = "invoice.pdf", bytes = 20): File {
  return new File([new Uint8Array(bytes)], name, { type: "application/pdf" });
}

export function invoiceResponse(overrides: Partial<InvoiceResponse> = {}): InvoiceResponse {
  return {
    status: "ok",
    invoice: {
      company: "",
      pdf_path: "invoice.pdf",
      status: "ok",
      values: { invoice_date: "2026-11-03", currency: "SEK", total: 15625, po_number: "PO 4471" },
      warnings: [],
      nodes: {},
    },
    steps: {
      parse: { status: "ok", cache: "miss", seconds: 1.2, input_tokens: 0, output_tokens: 0 },
      dates: { status: "ok", cache: "miss", seconds: 0.8, input_tokens: 100, output_tokens: 20 },
    },
    problems: [],
    ...overrides,
  };
}

/** API options whose fetch is a mock: /health answers ok, /invoices answers with `invoices`. */
export function mockApi(invoices: (request: RequestInit | undefined) => Response | Promise<Response>): {
  api: ApiOptions;
  fetchFn: ReturnType<typeof vi.fn>;
} {
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    if (String(url).endsWith("/health")) return jsonResponse({ status: "ok" });
    return invoices(init);
  });
  return { api: { base: "/api", fetchFn: fetchFn as unknown as typeof fetch }, fetchFn };
}
