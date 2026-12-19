import { cn } from "@/lib/utils";

/** A grey block standing in for content that is loading. Hidden from assistive technology. */
export function Skeleton({ className }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        "rounded-control bg-rule motion-safe:animate-pulse",
        className,
      )}
    />
  );
}

/**
 * Wraps skeletons so a screen reader hears one "Loading" message instead of nothing.
 * `label` says what is loading, for example "Loading repositories".
 */
export function LoadingRegion({
  label,
  children,
  className,
}: {
  label: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div role="status" className={className}>
      <span className="sr-only">{label}</span>
      {children}
    </div>
  );
}
