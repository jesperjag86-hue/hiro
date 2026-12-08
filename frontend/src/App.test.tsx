import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "./App";
import { invoiceResponse, jsonResponse, mockApi, pdfFile } from "./test-helpers";

async function upload(files: File[]) {
  const user = userEvent.setup({ applyAccept: false });
  await user.upload(screen.getByTestId("file-input"), files);
}

describe("App", () => {
  it("shows the Howden name in the header", () => {
    render(<App api={mockApi(() => jsonResponse(invoiceResponse())).api} />);
    expect(screen.getByRole("banner")).toHaveTextContent("Howden");
    expect(screen.getByRole("heading", { name: "Invoice reader" })).toBeInTheDocument();
  });

  it("shows the server as ready", async () => {
    render(<App api={mockApi(() => jsonResponse(invoiceResponse())).api} />);
    expect(await screen.findByText("Server ready")).toBeInTheDocument();
  });

  it("shows every extracted value, whatever its key", async () => {
    render(<App api={mockApi(() => jsonResponse(invoiceResponse())).api} />);
    await upload([pdfFile("acme.pdf")]);
    const card = await screen.findByRole("article", { name: "Result for acme.pdf" });
    expect(await within(card).findByText("Invoice date")).toBeInTheDocument();
    expect(within(card).getAllByText("ok")[0]).toHaveClass("badge-ok"); // the invoice's status
    expect(within(card).getByText("2026-11-03")).toBeInTheDocument();
    expect(within(card).getByText("Po number")).toBeInTheDocument(); // a key the UI does not know
    expect(within(card).getByText("PO 4471")).toBeInTheDocument();
    expect(within(card).getByText(/15.625.00/)).toBeInTheDocument();
    expect(within(card).getByText("Steps (2)")).toBeInTheDocument();
  });

  it("shows partial results with their problems", async () => {
    const partial = invoiceResponse({ status: "partial", problems: ["dates: LLMError: GEMINI_API_KEY is not set"] });
    render(<App api={mockApi(() => jsonResponse(partial)).api} />);
    await upload([pdfFile()]);
    expect(await screen.findByText("partial")).toHaveClass("badge-partial");
    expect(screen.getByRole("list", { name: "Problems" })).toHaveTextContent("GEMINI_API_KEY is not set");
  });

  it("shows the API's error message", async () => {
    render(<App api={mockApi(() => jsonResponse({ detail: "The body is not a PDF" }, 400)).api} />);
    await upload([pdfFile("fake.pdf")]);
    expect(await screen.findByRole("alert")).toHaveTextContent("The body is not a PDF");
  });

  it("rejects non-PDFs and too-large files before sending", async () => {
    const { api, fetchFn } = mockApi(() => jsonResponse(invoiceResponse()));
    render(<App api={api} maxUploadMb={1} />);
    await upload([new File(["hi"], "notes.txt", { type: "text/plain" }), pdfFile("big.pdf", 2 * 1024 * 1024)]);
    const list = await screen.findByRole("alert", { name: "Rejected files" });
    expect(list).toHaveTextContent("notes.txt: not a PDF");
    expect(list).toHaveTextContent("big.pdf: larger than 1.0 MB");
    expect(fetchFn.mock.calls.filter(([url]) => String(url).endsWith("/invoices"))).toHaveLength(0);
  });

  it("sends several files one after another", async () => {
    let inFlight = 0;
    let maxInFlight = 0;
    const { api } = mockApi(async () => {
      inFlight += 1;
      maxInFlight = Math.max(maxInFlight, inFlight);
      await new Promise((r) => setTimeout(r, 20));
      inFlight -= 1;
      return jsonResponse(invoiceResponse());
    });
    render(<App api={api} />);
    await upload([pdfFile("a.pdf"), pdfFile("b.pdf"), pdfFile("c.pdf")]);
    await waitFor(() => expect(screen.getAllByText(/^Done in/)).toHaveLength(3));
    expect(maxInFlight).toBe(1);
  });
});
