import { Container } from "@/components/layout/container";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";

export default function Loading() {
  return (
    <Container className="py-12 sm:py-16">
      <LoadingRegion label="Loading repositories">
        <Skeleton className="h-10 w-72" />
        <Skeleton className="mt-10 h-48 w-full" />
      </LoadingRegion>
    </Container>
  );
}
