"use client";

import { useEffect, useId, useRef, useState, type FocusEvent } from "react";
import { SignOutButton } from "@/components/auth/sign-out-button";

export type HeaderUser = { login: string };

/** The signed-in person: an initial and their username, opening a small panel with Sign out. */
export function UserMenu({ user }: { user: HeaderUser }) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
    }
    function onPointerDown(event: PointerEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [open]);

  // Tabbing out of the panel closes it, so it never stays open behind the page.
  function onBlur(event: FocusEvent<HTMLDivElement>) {
    if (open && !root.current?.contains(event.relatedTarget)) setOpen(false);
  }

  return (
    <div ref={root} onBlur={onBlur} className="relative">
      <button
        ref={trigger}
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((value) => !value)}
        className="flex min-h-10 items-center gap-2 rounded-control sm:gap-3"
      >
        <span
          aria-hidden="true"
          className="flex size-8 items-center justify-center rounded-full bg-ink text-sm font-semibold uppercase text-paper"
        >
          {user.login.charAt(0)}
        </span>
        <span
          className="max-w-20 truncate font-medium min-[480px]:max-w-32 sm:max-w-48"
          title={user.login}
        >
          {user.login}
        </span>
      </button>
      {open ? (
        <div
          id={panelId}
          className="absolute right-0 top-full z-40 mt-2 w-56 rounded-control border border-rule bg-paper p-4"
        >
          <p className="mb-3 truncate text-sm text-muted">
            Signed in as {user.login}
          </p>
          <SignOutButton />
        </div>
      ) : null}
    </div>
  );
}
