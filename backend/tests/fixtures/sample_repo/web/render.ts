import type { Client } from "./api";
import { formatPrice } from "./format";

export interface View {
  title: string;
}

export function render(view: View, client: Client, cents: number): string {
  return `${view.title} ${formatPrice(cents)} ${client}`;
}
