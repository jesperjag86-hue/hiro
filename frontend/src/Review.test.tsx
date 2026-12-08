import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EditorName } from "./components/BrandBar";
import { PremiumsPage } from "./components/PremiumsPage";
import { CorrectionForm, CorrectionsList, LetterPanel } from "./components/Review";
import { editorName, nameFromLink, setEditorName } from "./editor";
import type { PremiumIndex, Run } from "./runs";
import { jsonResponse } from "./test-helpers";

function run(overrides: Partial<Run> = {}): Run {
  return {
    id: "hiro-1", task_short_id: null, title: "premieavi.pdf", status: "READY", status_label: "Ready to store",
    source: null, answer: null, result: { summary: "x" }, error: null, reads: 1, history: [], settings_hash: null,
    pdf_sha256: "abc", pdf_url: "/api/runs/hiro-1/pdf", created_at: "2026-12-08T10:00:00+00:00", started_at: null,
    ready_at: null, stored_at: null, letters: [], ...overrides,
  };
}

function api(answer: (url: string, init?: RequestInit) => unknown) {
  const fetchFn = vi.fn(async (url: string | URL | Request, init?: RequestInit) => jsonResponse(answer(String(url), init)));
  return { api: { base: "/api", fetchFn: fetchFn as unknown as typeof fetch }, fetchFn };
}

beforeEach(() => localStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe("who is working", () => {
  it("takes the name from Horizon's link and keeps it", () => {
    nameFromLink("?demo_user=anna%40horizon.demo");
    expect(editorName()).toBe("anna@horizon.demo");
    nameFromLink("?demo_user=peter%40horizon.demo"); // only once: a typed name is not replaced
    expect(editorName()).toBe("anna@horizon.demo");
    render(<EditorName />);
    expect((screen.getByLabelText("Your name") as HTMLInputElement).value).toBe("anna@horizon.demo");
  });
});

describe("corrections", () => {
  const values = { total: 100, currency: "SEK", lines: [{ description: "Lastbil", policy_number: "FOR-1", premium: 50, tax: 0, amount: 50 }] };

  it("sends only what changed, with the name", async () => {
    setEditorName("Anna");
    const { api: options, fetchFn } = api(() => run());
    const saved = vi.fn();
    render(<CorrectionForm run={run()} values={values} api={options} onSaved={saved} />);
    fireEvent.click(screen.getByRole("button", { name: "Correct values" }));
    fireEvent.change(screen.getByLabelText("Line 1 premium"), { target: { value: "45,50" } });
    fireEvent.click(screen.getByRole("button", { name: "Save corrections" }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    const [url, init] = fetchFn.mock.calls[0];
    expect(url).toBe("/api/runs/hiro-1/corrections");
    expect(JSON.parse(String(init?.body))).toEqual({ by: "Anna", changes: [{ field: "lines.0.premium", value: "45,50" }] });
  });

  it("asks for a name first", () => {
    const { api: options, fetchFn } = api(() => run());
    render(<CorrectionForm run={run()} values={values} api={options} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Correct values" }));
    fireEvent.change(screen.getByLabelText("Total"), { target: { value: "99" } });
    fireEvent.click(screen.getByRole("button", { name: "Save corrections" }));
    expect(screen.getByRole("alert").textContent).toContain("Type your name");
    expect(fetchFn).not.toHaveBeenCalled();
  });

  it("lists what was read and what it became", () => {
    render(
      <CorrectionsList
        corrections={[{ read_number: 1, field: "lines.0.premium", read_value: 50, new_value: 45.5, corrected_by: "Anna", corrected_at: "2026-12-08T10:00:00+00:00" }]}
      />,
    );
    const row = screen.getAllByRole("row")[1];
    expect(row.textContent).toContain("Line 1 premium");
    expect(row.textContent).toMatch(/45[.,]50/);
    expect(row.textContent).toContain("Anna");
  });
});

describe("the letter to the policyholder", () => {
  it("shows the draft to edit, and marks it as sent with the name", async () => {
    setEditorName("Peter");
    const draft = { language: "en", subject: "Premium invoice 1 from Aviva", text: "Dear Ashcombe Hotels Ltd,\n\n..." };
    const { api: options, fetchFn } = api(() => run({ letters: [{ subject: draft.subject, text: "edited", sent_by: "Peter", sent_at: "2026-12-08T10:00:00+00:00" }] }));
    const sent = vi.fn();
    render(<LetterPanel run={run({ letter_draft: draft })} api={options} onSent={sent} />);
    expect((screen.getByLabelText("Subject") as HTMLInputElement).value).toBe(draft.subject);
    expect(screen.getByRole("link", { name: "Open in mail program" }).getAttribute("href")).toContain("mailto:?subject=Premium");
    fireEvent.change(screen.getByLabelText("Letter text"), { target: { value: "edited" } });
    fireEvent.click(screen.getByRole("button", { name: "Mark as sent" }));
    await waitFor(() => expect(sent).toHaveBeenCalled());
    expect(JSON.parse(String(fetchFn.mock.calls[0][1]?.body))).toEqual({ by: "Peter", subject: draft.subject, text: "edited" });
  });

  it("is not shown when no premium rose outside the index", () => {
    const { container } = render(<LetterPanel run={run()} api={api(() => null).api} onSent={vi.fn()} />);
    expect(container.textContent).toBe("");
  });
});

describe("editing the premium index", () => {
  const index: PremiumIndex = {
    index_year: 2026, next_year: 2027,
    insurers: [{ name: "Tryg", index_year: 2026, country: "Denmark", increase_min_pct: 3, increase_max_pct: 6, aliases: [], updated_at: null }],
    last_year_premiums: [{ insurer: "Tryg", policy_number: "40-1", year: 2026, premium: 1000, currency: "DKK", policyholder: "X", description: null }],
    next_year_premiums: [{ insurer: "Tryg", policy_number: "40-1", year: 2027, premium: 1045, currency: "DKK", policyholder: "X", description: null }],
    changes: [{ table: "insurers", item: "Tryg 2026", field: "increase_max_pct", old_value: 6, new_value: 7.5, changed_by: "Anna", source: "page", changed_at: "2026-12-08T10:00:00+00:00" }],
  };

  it("saves an insurer's range with the name, and shows the changes", async () => {
    setEditorName("Anna");
    const { api: options, fetchFn } = api((url) => (url.endsWith("/info") ? { app: "HIRO", horizon_url: null } : index));
    render(<PremiumsPage api={options} />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit Tryg" }));
    fireEvent.change(screen.getByLabelText("Tryg highest"), { target: { value: "7,5" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(fetchFn.mock.calls.some(([u]) => String(u).endsWith("/premiums/insurers/Tryg"))).toBe(true));
    const put = fetchFn.mock.calls.find(([u]) => String(u).endsWith("/premiums/insurers/Tryg"))!;
    expect(JSON.parse(String(put[1]?.body))).toEqual({ by: "Anna", increase_min_pct: 3, increase_max_pct: 7.5 });
    const changes = screen.getByRole("table", { name: "Changes" });
    expect(within(changes).getByText("Anna")).toBeTruthy();
    expect(screen.getByRole("table", { name: "Premiums 2027" }).textContent).toMatch(/1[.,\u00a0]?045[.,]00/);
  });
});
