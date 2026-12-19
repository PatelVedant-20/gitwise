"use client";

import Link from "next/link";
import type { ComponentProps, MouseEvent } from "react";
import { cn } from "@/lib/utils";

type Variant = "primary" | "secondary";
type Size = "default" | "form";

type StyleOptions = { variant?: Variant; size?: Size };

export function buttonClasses({
  variant = "primary",
  size = "default",
}: StyleOptions = {}) {
  return cn(
    "inline-flex min-w-6 items-center justify-center gap-2 rounded-control px-4 text-sm font-semibold transition-colors aria-disabled:cursor-not-allowed aria-disabled:opacity-60 disabled:cursor-not-allowed disabled:opacity-60",
    size === "form" ? "h-11" : "h-10",
    variant === "primary" &&
      "border border-ink bg-ink text-paper hover:bg-black hover:border-black",
    variant === "secondary" &&
      "border border-control bg-transparent text-ink hover:border-ink hover:bg-ink/5",
  );
}

type ButtonProps = ComponentProps<"button"> &
  StyleOptions & {
    /** While true the button stays focusable but ignores clicks, and shows `pendingLabel`. */
    pending?: boolean;
    pendingLabel?: string;
  };

export function Button({
  variant,
  size,
  pending = false,
  pendingLabel,
  type = "button",
  className,
  onClick,
  children,
  ...rest
}: ButtonProps) {
  const handleClick = (event: MouseEvent<HTMLButtonElement>) => {
    if (pending) {
      event.preventDefault();
      return;
    }
    onClick?.(event);
  };

  return (
    <button
      type={type}
      aria-disabled={pending || undefined}
      onClick={handleClick}
      className={cn(buttonClasses({ variant, size }), className)}
      {...rest}
    >
      {pending && pendingLabel ? pendingLabel : children}
    </button>
  );
}

type LinkButtonProps = ComponentProps<typeof Link> & StyleOptions;

export function LinkButton({
  variant,
  size,
  className,
  ...rest
}: LinkButtonProps) {
  return (
    <Link
      className={cn(buttonClasses({ variant, size }), className)}
      {...rest}
    />
  );
}
