import { describe, expect, it } from "vitest";
import { bookingAttempt, isBookingReady, maxReservationDate, restaurantToday } from "./reservations";

const slot = { start_at: "2026-12-02T11:00:00+05:30", end_at: "2026-12-02T12:30:00+05:30", table_name: "T1", table_capacity: 2 };

describe("reservation client helpers", () => {
  it("requires a selected slot, guest details, and explicit confirmation", () => {
    expect(isBookingReady(null, "Ada", "ada@example.test", true)).toBe(false);
    expect(isBookingReady(slot, "", "ada@example.test", true)).toBe(false);
    expect(isBookingReady(slot, "Ada", "ada@example.test", false)).toBe(false);
    expect(isBookingReady(slot, "Ada", "ada@example.test", true)).toBe(true);
  });

  it("calculates the inclusive thirty-day date boundary", () => {
    expect(maxReservationDate("2026-12-01")).toBe("2026-12-31");
    expect(restaurantToday("Asia/Kolkata")).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it("keeps an ambiguous booking retry on the original confirmation key and payload", () => {
    const first = bookingAttempt(null, {
      guest_name: "Ada", guest_contact: "ada@example.test", start_at: slot.start_at, party_size: 2,
    }, "retry-key");
    const retry = bookingAttempt(first, {
      guest_name: "Changed", guest_contact: "changed@example.test", start_at: "2026-12-02T12:30:00+05:30", party_size: 4,
    }, "different-key");

    expect(retry).toEqual(first);
    expect(retry.confirmation_key).toBe("retry-key");
  });
});
