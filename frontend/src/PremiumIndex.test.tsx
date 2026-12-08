import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SmallIndexLamp } from "./components/Lines";
import { PremiumsPage } from "./components/PremiumsPage";
import { InvoiceDetails } from "./components/ResultCard";
import type { PremiumCheck } from "./runs";
import { invoiceResponse, jsonResponse } from "./test-helpers";

const LINES = [
  { cover: "motor", description: "Fordonsförsäkring, lastbil", policy_number: "FOR-118450", premium: 28750 },
  { cover: "motor", description: "Fordonsförsäkring, lastbil", policy_number: "FOR-118451", premium: 27980 },
  { cover: "fee", description: "Aviavgift", policy_number: null, premium: 39 },
];

function check(overrides: Partial<PremiumCheck> = {}): PremiumCheck {
  return {
    issuer: "Länsförsäkringar AB",
    insurer: "Länsförsäkringar",
    year_from: 2026,
    year_to: 2027,
    increase_min_pct: 2.5,
    increase_max_pct: 5.5,
    lines: [
      { line: 0, policy_number: "FOR-118450", premium: 28750, last_year: 25669.64, increase_pct: 12, within: false },
      { line: 1, policy_number: "FOR-118451", premium: 27980, last_year: 26903.85, increase_pct: 4, within: true },
    ],
    checked: 2,
    outside: 1,
    ok: false,
    note: "2 policies checked",
    ...overrides,
  };
}

function premiumInvoice() {
  const base = invoiceResponse();
  return { ...base, invoice: { ...base.invoice, values: { currency: "SEK", lines: LINES } } } as never;
}

describe("the premium index", () => {
  it("shows a red lamp and last year's premium with the increase per policy", () => {
    render(<InvoiceDetails result={premiumInvoice()} premiumCheck={check()} />);
    expect(screen.getByRole("status", { name: /1 of 2 premiums rose outside Länsförsäkringar's index/ })).toBeTruthy();
    const rows = within(screen.getByRole("table", { name: "Lines" })).getAllByRole("row");
    expect(within(rows[1]).getByRole("img", { name: "Outside the index" })).toBeTruthy();
    expect(rows[1].textContent).toContain("+12.0 %");
    expect(within(rows[2]).getByRole("img", { name: "Within the index" })).toBeTruthy();
    expect(within(rows[3]).queryByRole("img")).toBeNull(); // the fee is not checked
  });

  it("is green when every premium rose within the range", () => {
    const lines = check().lines.map((l) => ({ ...l, within: true, increase_pct: 4 }));
    render(<InvoiceDetails result={premiumInvoice()} premiumCheck={check({ lines, outside: 0, ok: true })} />);
    expect(screen.getByRole("status", { name: /Every premium rose within Länsförsäkringar's index/ })).toBeTruthy();
  });

  it("says why when an invoice could not be checked, and lists show a dash", () => {
    const unknown = check({ insurer: null, lines: [], checked: 0, outside: 0, ok: null, note: "Acme is not in the premium index" });
    render(<InvoiceDetails result={premiumInvoice()} premiumCheck={unknown} />);
    expect(screen.getByText(/Acme is not in the premium index/)).toBeTruthy();
    render(<SmallIndexLamp check={unknown} />);
    expect(screen.getAllByText("—").length).toBeGreaterThan(0);
  });

  it("lists the insurers' ranges and last year's premiums", async () => {
    const fetchFn = vi.fn(async (url: string | URL | Request) =>
      String(url).endsWith("/premiums")
        ? jsonResponse({
            index_year: 2026,
            next_year: 2027,
            insurers: [{ name: "Tryg", index_year: 2026, country: "Denmark", increase_min_pct: 3, increase_max_pct: 6, aliases: ["Tryg Forsikring A/S"], updated_at: null }],
            last_year_premiums: [{ insurer: "Tryg", policy_number: "40-118-0233", year: 2026, premium: 36794.26, currency: "DKK", policyholder: "Vesterhavets Byggeselskab A/S", description: "Bygning" }],
            next_year_premiums: [],
            changes: [],
          })
        : jsonResponse({ app: "HIRO", horizon_url: null }),
    );
    render(<PremiumsPage api={{ base: "/api", fetchFn: fetchFn as unknown as typeof fetch }} />);
    const insurers = await screen.findByRole("table", { name: "Insurers" });
    expect(insurers.textContent).toContain("Tryg");
    expect(insurers.textContent).toContain("3 %");
    expect(screen.getByRole("table", { name: "Premiums 2026" }).textContent).toContain("40-118-0233");
  });
});
