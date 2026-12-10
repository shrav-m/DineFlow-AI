export type MenuItem = { id: number; name: string; description: string; category: string; price: number; is_available: boolean };
export type OrderLine = { menu_item_id: number; menu_item_name: string; quantity: number; unit_price: number; line_total: number };
export type Order = { id: number; table_number: string | null; channel: string; status: string; total_amount: number; created_at: string; items: OrderLine[] };
export type CartLine = { item: MenuItem; quantity: number };
export type GraphResult = { thread_id: string; response: string; submission_status?: string | null; order_draft?: { items?: OrderLine[]; total_amount?: number } | null; order_id?: number | null; errors: string[] };
