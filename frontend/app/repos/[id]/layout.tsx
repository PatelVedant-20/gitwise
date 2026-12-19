import { Suspense } from "react";
import { RepoRoute, ShellSkeleton } from "@/components/repos/repo-shell";

export default function RepoLayout({
  children,
  params,
}: LayoutProps<"/repos/[id]">) {
  // The id and the current path are only known per request, so the shell streams in.
  return (
    <Suspense fallback={<ShellSkeleton />}>
      <RepoRoute params={params}>{children}</RepoRoute>
    </Suspense>
  );
}
