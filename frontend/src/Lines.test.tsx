import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SmallLamp } from "./components/Lines";
import { InvoiceDetails } from "./components/ResultCard";
import { invoiceResponse } from "./test-helpers";

const LINES = [
  {
    cover: "building",
    description: "Bygningsforsikring, erhverv",
    policy_number: "40-118-0233",
    insured_object: "Havnegade 12, 6700 Esbjerg",
    period_start: "2027-01-01",
    period_end: "2027-12-31",
    premium: 38450,
    tax: 422.95,
    amount: 38872.95,
    calculated: 38872.95,
    line_ok: true,
  },
  {
    cover: "motor",
    description: "Motorkøretøj, varebil",
    policy_number: "51-220-7781",
    insured_object: "Ford Transit, reg. AB 12 345",
    period_start: "2027-01-01",
    period_end: "2027-12-31",
    premium: 9640,
    tax: 404.88,
    amount: 10044.88,
    calculated: 10044.88,
    line_ok: true,
  },
];

function insurance(values: Record<string, unknown>) {
  const base = invoiceResponse();
  return { ...base, invoice: { ...base.invoice, values: { currency: "DKK", total: 48917.83, ...values } } } as never;
}

describe("lines and the lamp", () => {
  it("lights green when every line and the total add up, and shows each line's calculation", () => {
    render(<InvoiceDetails result={insurance({ lines: LINES, lines_total: 48917.83, difference: 0, adds_up: true })} />);
    const lamp = screen.getByRole("status", { name: "The lines add up to the total" });
    expect(lamp).toHaveClass("lamp-ok");
    expect(lamp.querySelector(".lamp")).toHaveClass("lamp-on-green");

    const table = screen.getByRole("table", { name: "Lines" });
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Building");
    expect(rows[1]).toHaveTextContent("40-118-0233 · Havnegade 12, 6700 Esbjerg");
    expect(rows[1]).toHaveTextContent("2027-01-01 – 2027-12-31");
    expect(within(rows[1]).getByLabelText("Adds up")).toHaveTextContent("✓");
    expect(within(table).getByText("Sum of the lines").closest("tr")).toHaveTextContent(/48.917.83/);
    // the line values are not repeated in the plain values table
    expect(screen.queryByRole("rowheader", { name: "Lines" })).toBeNull();
    expect(screen.queryByRole("rowheader", { name: "Adds up" })).toBeNull();
  });

  it("lights red with the difference, and marks the line that does not add up", () => {
    const wrong = [LINES[0], { ...LINES[1], amount: 10144.88, line_ok: false }];
    render(<InvoiceDetails result={insurance({ lines: wrong, lines_total: 49017.83, difference: -100, adds_up: false })} />);
    const lamp = screen.getByRole("status", { name: /The lines do not add up \(difference -100.00\)/ });
    expect(lamp.querySelector(".lamp")).toHaveClass("lamp-on-red");
    const rows = within(screen.getByRole("table", { name: "Lines" })).getAllByRole("row");
    expect(rows[2]).toHaveClass("line-bad");
    expect(within(rows[2]).getByLabelText("Does not add up")).toHaveTextContent("✗");
  });

  it("shows no lamp and no lines for an invoice without lines", () => {
    render(<InvoiceDetails result={invoiceResponse()} />);
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByRole("table", { name: "Lines" })).toBeNull();
  });

  it("has a small lamp for lists", () => {
    const { rerender } = render(<SmallLamp addsUp={true} />);
    expect(screen.getByRole("img", { name: "Adds up" })).toHaveClass("lamp-on-green");
    rerender(<SmallLamp addsUp={false} />);
    expect(screen.getByRole("img", { name: "Does not add up" })).toHaveClass("lamp-on-red");
    rerender(<SmallLamp addsUp={null} />);
    expect(screen.queryByRole("img")).toBeNull();
  });
});
