import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

type TableProps = ComponentProps<"table"> & {
  /** Names the table for assistive technology. */
  caption: string;
};

/**
 * Wide tables scroll sideways inside their own region, which is focusable so keyboard
 * users can scroll it.
 */
export function Table({ caption, className, children, ...rest }: TableProps) {
  return (
    <div
      role="region"
      aria-label={caption}
      tabIndex={0}
      className="relative overflow-x-auto"
    >
      <table
        className={cn("w-full border-collapse text-left", className)}
        {...rest}
      >
        <caption className="sr-only">{caption}</caption>
        {children}
      </table>
    </div>
  );
}

type CellProps = { numeric?: boolean };

export function Th({
  numeric,
  scope = "col",
  className,
  ...rest
}: ComponentProps<"th"> & CellProps) {
  return (
    <th
      scope={scope}
      className={cn(
        "border-b border-ink px-3 py-3 text-sm font-semibold text-muted",
        numeric && "text-right",
        className,
      )}
      {...rest}
    />
  );
}

export function Td({
  numeric,
  className,
  ...rest
}: ComponentProps<"td"> & CellProps) {
  return (
    <td
      className={cn(
        "border-b border-rule px-3 py-4 align-top",
        numeric && "text-right tabular-nums",
        className,
      )}
      {...rest}
    />
  );
}
