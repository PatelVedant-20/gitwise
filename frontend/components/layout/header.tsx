import Image from "next/image";
import Link from "next/link";
import type { ReactNode } from "react";
import { Container } from "./container";
import { HeaderActions } from "./header-actions";
import type { HeaderUser } from "./user-menu";

function HeaderFrame({
  home,
  children,
}: {
  home: string;
  children?: ReactNode;
}) {
  return (
    <header className="border-b border-rule">
      <Container className="flex h-16 items-center justify-between gap-4">
        <Link
          href={home}
          aria-label="GitWise home"
          className="flex shrink-0 items-center gap-3 rounded-control"
        >
          <Image src="/logo.png" alt="" width={32} height={32} priority />
          <span className="text-[17px] font-semibold max-[379px]:sr-only">
            GitWise
          </span>
        </Link>
        {children}
      </Container>
    </header>
  );
}

/** Site header: logo and wordmark on the left, navigation and the person on the right. */
export function Header({ user }: { user: HeaderUser | null }) {
  return (
    <HeaderFrame home={user ? "/repos" : "/"}>
      <HeaderActions user={user} />
    </HeaderFrame>
  );
}

/** Shown while the session is read, so the logo does not jump when the rest arrives. */
export function HeaderFallback() {
  return <HeaderFrame home="/" />;
}
