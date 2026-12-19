"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { LinkButton } from "@/components/ui/button";
import { UserMenu, type HeaderUser } from "./user-menu";

const underlined = "underline decoration-1 underline-offset-4";

export function HeaderActions({ user }: { user: HeaderUser | null }) {
  const pathname = usePathname();

  if (!user) {
    return (
      <nav aria-label="Main">
        {pathname === "/signin" ? (
          <Link
            href="/"
            className={`rounded-control font-medium ${underlined}`}
          >
            Back to home
          </Link>
        ) : (
          <LinkButton href="/signin" variant="secondary">
            Sign in with GitHub
          </LinkButton>
        )}
      </nav>
    );
  }

  const onRepos = pathname === "/repos" || pathname.startsWith("/repos/");
  return (
    <nav aria-label="Main" className="flex min-w-0 items-center gap-3 sm:gap-6">
      <Link
        href="/repos"
        aria-current={onRepos ? "page" : undefined}
        className={`shrink-0 rounded-control font-medium ${onRepos ? underlined : ""}`}
      >
        Repositories
      </Link>
      <UserMenu user={user} />
    </nav>
  );
}
