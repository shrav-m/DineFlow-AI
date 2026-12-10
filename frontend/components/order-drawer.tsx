"use client";
import Link from "next/link";
import { ShoppingBag, X } from "lucide-react";
import { useState } from "react";
import { formatMoney } from "@/lib/money";
import { useOrder } from "./order-context";

export function OrderDrawer() { const [open, setOpen] = useState(false); const { lines, count, total, setQuantity } = useOrder(); if (!count) return null; return <aside className={`order-drawer ${open ? "open" : ""}`} aria-label="Your order"><button className="order-tab" onClick={() => setOpen(!open)} aria-expanded={open}><ShoppingBag size={18} /> {count} selected · {formatMoney(total)}</button>{open && <div className="drawer-body"><div className="drawer-heading"><h3>Your selection</h3><button className="icon-button" aria-label="Close order summary" onClick={() => setOpen(false)}><X size={18}/></button></div>{lines.map(line => <div className="drawer-line" key={line.item.id}><span>{line.item.name}<small>{formatMoney(line.item.price * line.quantity)}</small></span><span className="stepper"><button aria-label={`Remove one ${line.item.name}`} onClick={() => setQuantity(line.item.id, line.quantity - 1)}>−</button>{line.quantity}<button aria-label={`Add one ${line.item.name}`} onClick={() => setQuantity(line.item.id, line.quantity + 1)}>+</button></span></div>)}<p className="drawer-total">Subtotal <strong>{formatMoney(total)}</strong></p><Link className="button" href="/order" onClick={() => setOpen(false)}>Review your bill</Link></div>}</aside>; }
