import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

/** The page column: at most 1280px wide, with the same gutter as the logo. */
export function Container({ className, ...rest }: ComponentProps<"div">) {
  return (
    <div
      className={cn("mx-auto w-full max-w-[1280px] px-5 sm:px-10", className)}
      {...rest}
    />
  );
}
