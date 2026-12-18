import React from "react";

import { formatPrice } from "../format";

export function Button(props: { cents: number }) {
  return <button>{formatPrice(props.cents)}</button>;
}
