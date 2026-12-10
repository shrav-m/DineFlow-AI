import type { Metadata } from "next";
import Link from "next/link";
import { Sparkles } from "lucide-react";
import { ConciergeLauncher } from "@/components/concierge-launcher";
import { OrderDrawer } from "@/components/order-drawer";
import { OrderProvider } from "@/components/order-context";
import "./globals.css";

export const metadata: Metadata = { title: "DineFlow | Timeless Elegance", description: "A refined digital restaurant experience." };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body><OrderProvider><header className="site-header"><div className="shell header-row"><Link className="brand" href="/"><span className="emblem"><Sparkles size={15} aria-hidden="true" /></span>DineFlow</Link><nav className="nav" aria-label="Main navigation"><Link href="/menu">The Menu</Link><Link href="/reservations">Reservations</Link><Link href="/order">Your Table</Link><Link href="/concierge">Le Concierge</Link><Link href="/admin">Service Ledger</Link></nav></div></header>{children}<OrderDrawer/><ConciergeLauncher/><footer className="site-footer"><div className="shell">DineFlow · A considered table, one conversation at a time.</div></footer></OrderProvider></body></html>;
}
