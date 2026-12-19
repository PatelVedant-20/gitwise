export function SkipLink() {
  return (
    <a
      href="#main"
      className="sr-only rounded-control bg-ink px-4 py-2 font-semibold text-paper focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-50"
    >
      Skip to main content
    </a>
  );
}
