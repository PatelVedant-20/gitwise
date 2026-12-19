import { Container } from "@/components/layout/container";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";

/** The default while a page loads: a title, a few lines and a block. Pages can add their own. */
export default function Loading() {
  return (
    <Container className="py-16">
      <LoadingRegion label="Loading the page">
        <Skeleton className="h-9 w-64" />
        <Skeleton className="mt-6 h-4 w-full max-w-xl" />
        <Skeleton className="mt-3 h-4 w-full max-w-lg" />
        <Skeleton className="mt-10 h-40 w-full" />
      </LoadingRegion>
    </Container>
  );
}
