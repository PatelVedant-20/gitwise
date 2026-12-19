import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

type Tone = "info" | "warn" | "bad";

const ruleColor: Record<Tone, string> = {
  info: "border-ink",
  warn: "border-warn",
  bad: "border-bad",
};

type NoticeProps = {
  tone?: Tone;
  title?: string;
  children: ReactNode;
  className?: string;
};

/** A message with a coloured left rule. Errors are announced at once, the rest politely. */
export function Notice({
  tone = "info",
  title,
  children,
  className,
}: NoticeProps) {
  return (
    <div
      role={tone === "bad" ? "alert" : "status"}
      className={cn("border-l-[3px] py-1 pl-4", ruleColor[tone], className)}
    >
      {title ? <p className="font-semibold">{title}</p> : null}
      <div className={cn(title && "text-muted")}>{children}</div>
    </div>
  );
}
