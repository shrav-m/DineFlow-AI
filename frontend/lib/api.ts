import type { MenuItem, Order } from "@/lib/types";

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

export const api = {
  menu: () => request<MenuItem[]>("/menu"),
  orders: () => request<Order[]>("/orders"),
  createOrder: (payload: { channel: string; table_number: string | null; items: { menu_item_id: number; quantity: number }[]; confirmed: boolean }) => request<Order>("/orders", { method: "POST", body: JSON.stringify(payload) }),
  updateOrderStatus: (id: number, status: string) => request<Order>(`/orders/${id}/status`, { method: "PATCH", body: JSON.stringify({ status }) }),
  createMenuItem: (payload: Omit<MenuItem, "id">) => request<MenuItem>("/menu", { method: "POST", body: JSON.stringify(payload) }),
  updateMenuItem: (id: number, payload: Partial<Omit<MenuItem, "id">>) => request<MenuItem>(`/menu/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  chat: (message: string, history: { role: "user" | "assistant"; content: string }[]) => request<{ response: string }>("/chat", { method: "POST", body: JSON.stringify({ message, history }) }),
  graphChat: (payload: { message: string; history: { role: "user" | "assistant"; content: string }[]; thread_id: string; ordering_channel: "waiter" | "qr" | "phone"; table_number?: string }) => request("/graph/chat", { method: "POST", body: JSON.stringify(payload) }),
  graphResume: (thread_id: string, decision: "approve" | "reject") => request("/graph/resume", { method: "POST", body: JSON.stringify({ thread_id, decision }) }),
};
