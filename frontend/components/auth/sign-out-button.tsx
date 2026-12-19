"use client";

import { signOut } from "next-auth/react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { forgetAccessToken } from "@/lib/auth/client-session";

export function SignOutButton() {
  const [pending, setPending] = useState(false);

  async function handleClick() {
    setPending(true);
    forgetAccessToken();
    await signOut({ redirectTo: "/" });
  }

  return (
    <Button
      variant="secondary"
      pending={pending}
      pendingLabel="Signing out…"
      onClick={handleClick}
    >
      Sign out
    </Button>
  );
}
