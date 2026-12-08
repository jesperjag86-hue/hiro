import { describe, expect, it, vi } from "vitest";
import { ApiError, isHealthy, processInvoice } from "./api";
import { invoiceResponse, jsonResponse, mockApi, pdfFile } from "./test-helpers";

describe("processInvoice", () => {
  it("posts the raw PDF with its name", async () => {
    const { api, fetchFn } = mockApi(() => jsonResponse(invoiceResponse()));
    const file = pdfFile("faktura æø.pdf");
    const result = await processInvoice(file, api);
    expect(result.status).toBe("ok");
    const [url, init] = fetchFn.mock.calls[0];
    expect(url).toBe("/api/invoices");
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({ "Content-Type": "application/pdf", "X-Filename": encodeURIComponent("faktura æø.pdf") });
    expect(init.body).toBe(file);
  });

  it.each([
    [400, "The body is not a PDF"],
    [413, "PDF larger than 25 MB"],
    [415, "Send the PDF as the request body with Content-Type: application/pdf"],
  ])("shows the API's message for HTTP %i", async (status, detail) => {
    const { api } = mockApi(() => jsonResponse({ detail }, status));
    await expect(processInvoice(pdfFile(), api)).rejects.toEqual(new ApiError(detail, status));
  });

  it("has a fallback message for errors without detail", async () => {
    const { api } = mockApi(() => new Response("oops", { status: 502 }));
    await expect(processInvoice(pdfFile(), api)).rejects.toThrow("HTTP 502");
  });

  it("reports an unreachable server", async () => {
    const fetchFn = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"));
    await expect(processInvoice(pdfFile(), { base: "/api", fetchFn })).rejects.toThrow("Could not reach the server");
  });
});

describe("isHealthy", () => {
  it("is true only for status ok", async () => {
    expect(await isHealthy(mockApi(() => jsonResponse({})).api)).toBe(true);
    const down = vi.fn().mockRejectedValue(new TypeError("down"));
    expect(await isHealthy({ base: "/api", fetchFn: down })).toBe(false);
  });
});
