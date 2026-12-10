export function formatMoney(minor: number): string {
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(minor / 100);
}

export function cartTotal(lines: { item: { price: number }; quantity: number }[]): number {
  return lines.reduce((total, line) => total + line.item.price * line.quantity, 0);
}
