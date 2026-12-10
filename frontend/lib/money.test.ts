import { describe, expect, it } from "vitest";
import { cartTotal, formatMoney } from "./money";

describe("restaurant money", () => {
  it("formats integer minor units", () => expect(formatMoney(1450)).toContain("14.50"));
  it("calculates an itemized cart total", () => expect(cartTotal([{ item: { price: 1450 }, quantity: 2 }, { item: { price: 800 }, quantity: 1 }])).toBe(3700));
});
