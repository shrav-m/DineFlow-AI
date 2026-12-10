export type MenuItem = { id: number; name: string; description: string; category: string; price: number; is_available: boolean };
export type OrderLine = { menu_item_id: number; menu_item_name: string; quantity: number; unit_price: number; line_total: number };
export type Order = { id: number; table_number: string | null; channel: string; status: string; total_amount: number; created_at: string; items: OrderLine[] };
export type CartLine = { item: MenuItem; quantity: number };
export type GraphInterrupt = { type?: string; confirmation_key?: string; draft?: Record<string, unknown>; message?: string };
export type GraphResult = {
  thread_id: string; response: string; intent?: string; submission_status?: string | null;
  order_draft?: { items?: OrderLine[]; total_amount?: number } | null; order_id?: number | null;
  interrupt?: GraphInterrupt | null; reservation_operation?: string | null;
  reservation_request?: Record<string, unknown> | null; reservation_slots?: ReservationSlot[];
  reservation_draft?: Record<string, unknown> | null; reservation_result?: Reservation | null;
  errors: string[];
};
export type ReservationSlot = { start_at: string; end_at: string; table_name: string; table_capacity: number };
export type Reservation = { reference: string; guest_name: string; party_size: number; start_at: string; end_at: string; status: "confirmed" | "seated" | "completed" | "cancelled" | "no_show"; table_name: string; table_capacity: number };
export type AdminReservation = Reservation & { guest_contact: string; created_at: string; updated_at: string };
export type RestaurantTable = { id: number; name: string; capacity: number; is_active: boolean };
export type ReservationConfiguration = { time_zone: string };
