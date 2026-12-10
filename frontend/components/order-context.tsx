"use client";

import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { cartTotal } from "@/lib/money";
import type { CartLine, MenuItem } from "@/lib/types";

type OrderContextValue = { lines: CartLine[]; add: (item: MenuItem) => void; setQuantity: (id: number, quantity: number) => void; clear: () => void; total: number; count: number };
const OrderContext = createContext<OrderContextValue | null>(null);

export function OrderProvider({ children }: { children: React.ReactNode }) {
  const [lines, setLines] = useState<CartLine[]>([]);
  useEffect(() => { const stored = window.sessionStorage.getItem("dineflow-order"); if (stored) setLines(JSON.parse(stored) as CartLine[]); }, []);
  useEffect(() => { window.sessionStorage.setItem("dineflow-order", JSON.stringify(lines)); }, [lines]);
  const value = useMemo<OrderContextValue>(() => ({
    lines, total: cartTotal(lines), count: lines.reduce((sum, line) => sum + line.quantity, 0),
    add: (item) => setLines(current => { const found = current.find(line => line.item.id === item.id); return found ? current.map(line => line.item.id === item.id ? { ...line, quantity: line.quantity + 1 } : line) : [...current, { item, quantity: 1 }]; }),
    setQuantity: (id, quantity) => setLines(current => quantity > 0 ? current.map(line => line.item.id === id ? { ...line, quantity } : line) : current.filter(line => line.item.id !== id)),
    clear: () => setLines([]),
  }), [lines]);
  return <OrderContext.Provider value={value}>{children}</OrderContext.Provider>;
}
export function useOrder() { const value = useContext(OrderContext); if (!value) throw new Error("useOrder must be used within OrderProvider"); return value; }
