import axios from "axios";

import { formatPrice } from "./format";

export async function fetchJson(url: string): Promise<unknown> {
  const response = await axios.get(url);
  return response.data;
}

export const priceLabel = (cents: number): string => formatPrice(cents);

export class Client {
  constructor(private readonly base: string) {}

  get(path: string): Promise<unknown> {
    return fetchJson(this.base + path);
  }
}
