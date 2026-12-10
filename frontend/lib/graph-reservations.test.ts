import { describe, expect, it } from "vitest";
import { pendingReservationApproval, reservationApprovalLabels, reservationCard } from "./graph-reservations";

const reservation = { reference: "ref-123", guest_name: "Ada", party_size: 2, start_at: "2026-12-02T19:00:00+05:30", end_at: "2026-12-02T20:30:00+05:30", status: "confirmed" as const, table_name: "T1", table_capacity: 2 };
const base = { thread_id: "thread", response: "Ready", errors: [] };

describe("graph reservation presentation", () => {
  it("maps creation, modification, and cancellation drafts to safe cards", () => {
    expect(reservationCard({ ...base, reservation_draft: { ...reservation, status: "draft" } })?.kind).toBe("creation");
    expect(reservationCard({ ...base, reservation_draft: { status: "modification_draft", original: reservation, proposed: { ...reservation, party_size: 4 } } })?.kind).toBe("modification");
    expect(reservationCard({ ...base, reservation_draft: { status: "cancellation_draft", reservation } })?.kind).toBe("cancellation");
  });

  it("binds approval to the exact reservation interrupt key and operation", () => {
    const pending = pendingReservationApproval({ ...base, interrupt: { type: "reservation_cancellation_confirmation", confirmation_key: "cancel-key" } });
    expect(pending).toEqual({ type: "reservation_cancellation_confirmation", key: "cancel-key" });
    expect(reservationApprovalLabels(pending!.type)).toEqual({ approve: "Cancel reservation", reject: "Keep reservation" });
    expect(pendingReservationApproval({ ...base, interrupt: { type: "order_confirmation", confirmation_key: "order-key" } })).toBeNull();
    expect(pendingReservationApproval({ ...base, interrupt: { type: "reservation_confirmation", confirmation_key: "book-key" } })).toEqual({ type: "reservation_confirmation", key: "book-key" });
    expect(pendingReservationApproval({ ...base, interrupt: { type: "reservation_modification_confirmation", confirmation_key: "modify-key" } })).toEqual({ type: "reservation_modification_confirmation", key: "modify-key" });
    expect(reservationApprovalLabels("reservation_modification_confirmation")).toEqual({ approve: "Approve change", reject: "Keep reservation" });
  });

  it("keeps outcome-unknown and completed results as notices until the backend confirms a result", () => {
    expect(reservationCard({ ...base, reservation_operation: "cancel", submission_status: "reservation_cancellation_outcome_unknown" })?.kind).toBe("notice");
    expect(reservationCard({ ...base, reservation_result: { ...reservation, status: "cancelled" } })?.kind).toBe("result");
  });
});
