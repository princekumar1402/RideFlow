import { describe, expect, it } from "vitest";
import { formatInrFromPaise } from "@/lib/currency";

describe("formatInrFromPaise", () => {
  it("formats zero and small paise values without floating-point drift", () => {
    expect(formatInrFromPaise(0)).toBe("₹0.00");
    expect(formatInrFromPaise(5)).toBe("₹0.05");
    expect(formatInrFromPaise(99)).toBe("₹0.99");
    expect(formatInrFromPaise(100)).toBe("₹1.00");
    expect(formatInrFromPaise(24500)).toBe("₹245.00");
  });

  it("uses Indian number grouping for larger amounts and handles negatives", () => {
    expect(formatInrFromPaise(100000)).toBe("₹1,000.00");
    expect(formatInrFromPaise(12345678)).toBe("₹1,23,456.78");
    expect(formatInrFromPaise(100000000)).toBe("₹10,00,000.00");
    expect(formatInrFromPaise(-42050)).toBe("-₹420.50");
  });

  it("handles invalid or non-integer inputs safely", () => {
    expect(formatInrFromPaise(Number.NaN)).toBe("₹0.00");
    expect(formatInrFromPaise(Number.POSITIVE_INFINITY)).toBe("₹0.00");
    expect(formatInrFromPaise(12.34)).toBe("₹0.00");
  });
});
