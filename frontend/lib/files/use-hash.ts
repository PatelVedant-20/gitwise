"use client";

import { useSyncExternalStore } from "react";

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  window.addEventListener("popstate", onChange);
  return () => {
    window.removeEventListener("hashchange", onChange);
    window.removeEventListener("popstate", onChange);
  };
}

/** The address's #fragment. Empty on the server, so the first paint matches. */
export function useLocationHash(): string {
  return useSyncExternalStore(
    subscribe,
    () => window.location.hash,
    () => "",
  );
}

/**
 * Sets the #fragment without adding a history entry for every click. `replaceState` sends no
 * event, so the change is announced to `useLocationHash` by hand.
 */
export function setLocationHash(hash: string): void {
  const { pathname, search } = window.location;
  window.history.replaceState(
    window.history.state,
    "",
    `${pathname}${search}${hash}`,
  );
  window.dispatchEvent(new Event("hashchange"));
}
