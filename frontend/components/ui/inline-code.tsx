import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

/** Code inside a sentence. `cited` gives it the marker highlight used for citations. */
export function InlineCode({
  cited = false,
  className,
  ...rest
}: ComponentProps<"code"> & { cited?: boolean }) {
  return (
    <code
      className={cn(
        "rounded-chip px-1.5 py-0.5 font-mono text-[0.9em]",
        cited ? "bg-marker" : "bg-rule/50",
        className,
      )}
      {...rest}
    />
  );
}
