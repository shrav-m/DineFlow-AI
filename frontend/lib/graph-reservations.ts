import type { GraphResult, Reservation } from "@/lib/types";

export type ReservationCard = {
  kind: "availability" | "lookup" | "creation" | "modification" | "cancellation" | "result" | "notice";
  title: string;
  reservation?: Reservation;
  original?: Reservation;
  proposed?: Reservation;
};

const isReservation = (value: unknown): value is Reservation => Boolean(value && typeof value === "object" && "reference" in value && "start_at" in value);

export function reservationCard(result: GraphResult): ReservationCard | null {
  const draft = result.reservation_draft;
  if (draft?.status === "draft" && isReservationLike(draft)) return { kind: "creation", title: "Reservation proposal", reservation: draft as unknown as Reservation };
  if (draft?.status === "modification_draft" && isReservation(draft.original) && isReservation(draft.proposed)) return { kind: "modification", title: "Proposed reservation change", original: draft.original, proposed: draft.proposed };
  if (draft?.status === "cancellation_draft" && isReservation(draft.reservation)) return { kind: "cancellation", title: "Proposed cancellation", reservation: draft.reservation };
  if (result.reservation_operation === "retrieve" && result.reservation_result) return { kind: "lookup", title: "Your reservation", reservation: result.reservation_result };
  if (result.reservation_result) return { kind: "result", title: "Reservation update", reservation: result.reservation_result };
  if (result.reservation_slots?.length) return { kind: "availability", title: "Available times" };
  if (result.reservation_operation) return { kind: "notice", title: "Reservation conversation" };
  return null;
}

function isReservationLike(value: Record<string, unknown>): boolean {
  return typeof value.start_at === "string" && typeof value.party_size === "number" && typeof value.table_name === "string";
}

export function pendingReservationApproval(result: GraphResult): { key: string; type: string } | null {
  const type = result.interrupt?.type;
  const key = result.interrupt?.confirmation_key;
  return type && key && ["reservation_confirmation", "reservation_modification_confirmation", "reservation_cancellation_confirmation"].includes(type) ? { type, key } : null;
}

export function reservationApprovalLabels(type: string): { approve: string; reject: string } {
  if (type === "reservation_modification_confirmation") return { approve: "Approve change", reject: "Keep reservation" };
  if (type === "reservation_cancellation_confirmation") return { approve: "Cancel reservation", reject: "Keep reservation" };
  return { approve: "Confirm reservation", reject: "Reject reservation" };
}
