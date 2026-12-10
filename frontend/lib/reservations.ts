import type { ReservationSlot } from "@/lib/types";

export function restaurantToday(timeZone: string): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(new Date()).reduce((result, part) => ({ ...result, [part.type]: part.value }), {} as Record<string, string>);
  return `${parts.year}-${parts.month}-${parts.day}`;
}

export function maxReservationDate(today: string): string {
  const date = new Date(`${today}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + 30);
  return date.toISOString().slice(0, 10);
}

export function formatReservationTime(value: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-IN", { timeZone, hour: "numeric", minute: "2-digit" }).format(new Date(value));
}

export function formatReservationDate(value: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-IN", { timeZone, weekday: "long", month: "long", day: "numeric", year: "numeric" }).format(new Date(value));
}

export function isBookingReady(slot: ReservationSlot | null, name: string, contact: string, confirmed: boolean): boolean {
  return Boolean(slot && name.trim() && contact.trim() && confirmed);
}

export type BookingAttempt = {
  guest_name: string;
  guest_contact: string;
  start_at: string;
  party_size: number;
  confirmation_key: string;
  confirmed: true;
};

export function bookingAttempt(
  existing: BookingAttempt | null,
  details: Omit<BookingAttempt, "confirmation_key" | "confirmed">,
  key = newConfirmationKey(),
): BookingAttempt {
  return existing ?? { ...details, confirmation_key: key, confirmed: true };
}

export function newConfirmationKey(): string {
  return crypto.randomUUID();
}
