"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";

const GIVE_UP_MS = 3000;

/**
 * After a client-side navigation, moves focus to the new page's main heading so keyboard and
 * screen reader users start at the top of the new content. The first load is left alone.
 */
export function FocusOnNavigate() {
  const pathname = usePathname();
  const previous = useRef(pathname);

  useEffect(() => {
    if (previous.current === pathname) return;
    previous.current = pathname;

    const main = document.getElementById("main");
    if (!main) return;

    function focusHeading(): boolean {
      const heading = main?.querySelector<HTMLElement>("h1");
      if (!heading) return false;
      heading.setAttribute("tabindex", "-1");
      heading.focus();
      return true;
    }

    if (focusHeading()) return;
    // The heading may still be streaming in. Wait for it, then stop watching.
    const observer = new MutationObserver(() => {
      if (focusHeading()) observer.disconnect();
    });
    observer.observe(main, { childList: true, subtree: true });
    const timer = setTimeout(() => {
      observer.disconnect();
      main.focus();
    }, GIVE_UP_MS);
    return () => {
      observer.disconnect();
      clearTimeout(timer);
    };
  }, [pathname]);

  return null;
}
