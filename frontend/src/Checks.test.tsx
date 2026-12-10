import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ChecksPanel, dueStatus } from "./components/Checks";
import { RulesPage } from "./components/RulesPage";
import { setEditorName } from "./editor";
import type { Checks, Rules } from "./runs";
import { jsonResponse } from "./test-helpers";

const CHECKS: Checks = {
  status: "bad",
  duplicate: { status: "ok", note: "No other run of this invoice", runs: [] },
  payment: {
    status: "bad",
    note: "Payment account differs from Aviva's known account: possible invoice fraud",
    account: "Sort code 30-94-57, account 61004418",
    known: ["Sort code 30-94-57, account 61007720"],
  },
  policy: {
    status: "bad",
    note: "1 line differs from the policy in HIPPO",
    lines: [{ line: 1, policy_number: "CYB-55871-07", found: true, differences: ["premium 2,450.00, policy 2,150.00"], ok: false }],
  },
  tax: { status: "ok", note: "Tax right on all 2 lines checked (United Kingdom)", lines: [] },
  commission: {
    status: "ok", note: "Expected commission GBP 2,667.50 (the invoice states none)", expected: 2667.5, stated: null,
    lines: [{ line: 0, cover: "building", rate_pct: 12.5, commission: 2300 }],
  },
  policies: { status: "none", note: "None of these policies were billed last year", missing: [], new: [] },
  due: { status: "bad", note: "Overdue since 2026-12-01 (7 days) and not stored", due_date: "2026-12-01", days: -7 },
};

beforeEach(() => localStorage.clear());

describe("the checks panel", () => {
  it("shows a lamp and the note per check, with the details of what needs a person", () => {
    render(<ChecksPanel checks={CHECKS} lines={[{ policy_number: "PRP-55871-01" }, { policy_number: "CYB-55871-07" }]} />);
    const rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(7);
    const payment = rows.find((r) => r.textContent?.includes("Payment account"))!;
    expect(within(payment).getByRole("img", { name: "Needs a person" })).toBeTruthy();
    expect(payment.textContent).toContain("Known: Sort code 30-94-57, account 61007720");
    const policy = rows.find((r) => r.textContent?.includes("Policy in HIPPO"))!;
    expect(policy.textContent).toContain("line 2, CYB-55871-07: premium 2,450.00, policy 2,150.00");
    const policies = rows.find((r) => r.textContent?.includes("since last year"))!;
    expect(within(policies).getByRole("img", { name: "Not checked" })).toBeTruthy();
  });

  it("shows where each check is calculated, as the backend says", () => {
    const withSource: Checks = {
      ...CHECKS,
      policy: { ...CHECKS.policy, label: "Policy in HIPPO", source: "backend/invoices/checks/policy.py · check_policy" },
    };
    render(<ChecksPanel checks={withSource} lines={[]} />);
    const policy = screen.getAllByRole("row").find((r) => r.textContent?.includes("Policy in HIPPO"))!;
    expect(within(policy).getByText("backend/invoices/checks/policy.py · check_policy")).toBeTruthy();
    const tax = screen.getAllByRole("row").find((r) => r.textContent?.includes("Tax"))!;
    expect(tax.querySelector(".check-source")).toBeNull(); // a run stored before: no source, its own label
  });

  it("works out the payment date's lamp for lists", () => {
    const today = new Date(2026, 11, 8);
    expect(dueStatus("2026-12-01", false, today)).toBe("bad");
    expect(dueStatus("2026-12-12", false, today)).toBe("warn");
    expect(dueStatus("2027-01-02", false, today)).toBe("ok");
    expect(dueStatus("2026-12-01", true, today)).toBeUndefined(); // stored
  });
});

describe("the rules page", () => {
  const rules: Rules = {
    tax_rules: [
      { country: "Denmark", cover: "motor", rate_pct: 4.2, note: null },
      { country: "Sweden", cover: "motor", rate_pct: null, note: "traffic part only" },
    ],
    commission_rates: [{ insurer: "*", cover: "*", rate_pct: 10 }],
    payment_accounts: [{ insurer: "Tryg", account: "Reg.nr. 5301 Kontonr. 0244 118 734", note: "sample" }],
    changes: [],
  };

  it("changes a tax rate with the name, and shows a rate that is not checked", async () => {
    setEditorName("Anna");
    const fetchFn = vi.fn(async (url: string | URL | Request) =>
      jsonResponse(String(url).endsWith("/info") ? { app: "HIRO", horizon_url: null } : rules),
    );
    render(<RulesPage api={{ base: "/api", fetchFn: fetchFn as unknown as typeof fetch }} />);
    const table = await screen.findByRole("table", { name: "Tax rules" });
    expect(within(table).getByText("not checked")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit Denmark motor" }));
    fireEvent.change(screen.getByLabelText("Denmark motor rate"), { target: { value: "4,5" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(fetchFn.mock.calls.some(([u]) => String(u).endsWith("/rules/tax"))).toBe(true));
    const put = fetchFn.mock.calls.find(([u]) => String(u).endsWith("/rules/tax"))!;
    expect(JSON.parse(String((put as unknown as [string, RequestInit])[1]?.body))).toEqual({
      by: "Anna", country: "Denmark", cover: "motor", rate_pct: 4.5,
    });
  });
});
