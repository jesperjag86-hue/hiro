import { describe, expect, it } from "vitest";
import { formatBytes, formatSeconds, formatValue, label } from "./format";

describe("format", () => {
  it("turns keys into labels", () => {
    expect(label("invoice_date")).toBe("Invoice date");
    expect(label("po-number")).toBe("Po number");
    expect(label("total")).toBe("Total");
  });

  it("formats values", () => {
    expect(formatValue(null)).toBe("—");
    expect(formatValue("")).toBe("—");
    expect(formatValue("SEK")).toBe("SEK");
    expect(formatValue(15625)).toMatch(/15.625.00/);
  });

  it("formats seconds and sizes", () => {
    expect(formatSeconds(1.234)).toBe("1.2 s");
    expect(formatSeconds(42.6)).toBe("43 s");
    expect(formatSeconds(null)).toBe("—");
    expect(formatBytes(25 * 1024 * 1024)).toBe("25.0 MB");
  });
});
