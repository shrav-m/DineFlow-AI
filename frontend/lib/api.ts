import type { AdminReservation, AnalyticsResponse, GraphResult, MenuItem, Order, RecommendationResponse, Reservation, ReservationConfiguration, ReservationSlot, RestaurantTable } from "@/lib/types";

const base = "/api/dineflow";

export class ApiError extends Error {}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${base}${path}`, { ...init, headers: { "Content-Type": "application/json", ...init?.headers } });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null;
    throw new ApiError(body?.detail ?? "The restaurant could not complete that request.");
  }
  return response.json() as Promise<T>;
}

function adminReservationPath(filters: { date?: string; status?: string }): string {
  const query = new URLSearchParams();
  if (filters.date) query.set("date", filters.date);
  if (filters.status) query.set("status", filters.status);
  const suffix = query.toString();
  return `/admin/reservations${suffix ? `?${suffix}` : ""}`;
}

export const api = {
  menu: () => request<MenuItem[]>("/menu"),
  orders: () => request<Order[]>("/orders"),
  createOrder: (payload: { channel: string; table_number: string | null; items: { menu_item_id: number; quantity: number }[]; confirmed: boolean }) => request<Order>("/orders", { method: "POST", body: JSON.stringify(payload) }),
  updateOrderStatus: (id: number, status: string) => request<Order>(`/orders/${id}/status`, { method: "PATCH", body: JSON.stringify({ status }) }),
  createMenuItem: (payload: Omit<MenuItem, "id">) => request<MenuItem>("/menu", { method: "POST", body: JSON.stringify(payload) }),
  updateMenuItem: (id: number, payload: Partial<Omit<MenuItem, "id">>) => request<MenuItem>(`/menu/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  chat: (message: string, history: { role: "user" | "assistant"; content: string }[]) => request<{ response: string }>("/chat", { method: "POST", body: JSON.stringify({ message, history }) }),
  graphChat: (payload: { message: string; history: { role: "user" | "assistant"; content: string }[]; thread_id: string; ordering_channel: "waiter" | "qr" | "phone"; table_number?: string }) => request<GraphResult>("/graph/chat", { method: "POST", body: JSON.stringify(payload) }),
  graphResume: (thread_id: string, decision: "approve" | "reject", confirmation_key?: string) => request<GraphResult>("/graph/resume", { method: "POST", body: JSON.stringify({ thread_id, decision, ...(confirmation_key ? { confirmation_key } : {}) }) }),
  graphState: (thread_id: string) => request<GraphResult>(`/graph/state/${encodeURIComponent(thread_id)}`),
  reservationConfiguration: () => request<ReservationConfiguration>("/reservations/configuration"),
  reservationAvailability: (date: string, party_size: number, signal?: AbortSignal) => request<{ slots: ReservationSlot[] }>(`/reservations/availability?${new URLSearchParams({ date, party_size: String(party_size) })}`, { signal }),
  createReservation: (payload: { guest_name: string; guest_contact: string; start_at: string; party_size: number; confirmation_key: string; confirmed: boolean }) => request<Reservation>("/reservations", { method: "POST", body: JSON.stringify(payload) }),
  lookupReservation: (reference: string, guest_contact: string) => request<Reservation>("/reservations/lookup", { method: "POST", body: JSON.stringify({ reference, guest_contact }) }),
  modifyReservation: (reference: string, payload: { guest_contact: string; start_at?: string; party_size?: number }) => request<Reservation>(`/reservations/lookup/${encodeURIComponent(reference)}`, { method: "PATCH", body: JSON.stringify(payload) }),
  cancelReservation: (reference: string, guest_contact: string) => request<Reservation>(`/reservations/lookup/${encodeURIComponent(reference)}/cancel`, { method: "POST", body: JSON.stringify({ guest_contact }) }),
  adminReservations: (filters: { date?: string; status?: string } = {}) => request<AdminReservation[]>(adminReservationPath(filters)),
  restaurantTables: () => request<RestaurantTable[]>("/admin/restaurant-tables"),
  updateReservationStatus: (reference: string, status: string) => request<AdminReservation>(`/admin/reservations/${encodeURIComponent(reference)}/status`, { method: "PATCH", body: JSON.stringify({ status }) }),
  recommendationCapabilities: () => request<{ retrieval_modes: string[]; embedding_available: boolean; metadata_status: string; warning: string }>("/recommendations/capabilities"),
  recommendations: (payload: Record<string, unknown>) => request<RecommendationResponse>("/recommendations", { method: "POST", body: JSON.stringify(payload) }),
  kitchenOrders: () => request<Order[]>("/kitchen/orders"),
  kitchenStatus: (id: number, status: string) => request<Order>(`/kitchen/orders/${id}/status`, { method: "PATCH", body: JSON.stringify({ status }) }),
  analytics: () => request<AnalyticsResponse>("/admin/analytics"),
  observabilityStatus: () => request<Record<string, unknown>>("/observability/status"),
};
