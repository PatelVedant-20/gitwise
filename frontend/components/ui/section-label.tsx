import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

type SectionLabelProps = {
  as?: "h2" | "h3" | "p";
  children: ReactNode;
  className?: string;
};

export function SectionLabel({
  as: Tag = "h2",
  children,
  className,
}: SectionLabelProps) {
  return (
    <Tag
      className={cn("font-sans text-sm font-semibold text-muted", className)}
    >
      {children}
    </Tag>
  );
}
