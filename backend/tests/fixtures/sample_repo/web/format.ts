export function formatPrice(cents: number): string {
  return `$${(cents / 100).toFixed(2)}`;
}

export const pad = (n: number): string => (n < 10 ? `0${n}` : `${n}`);
