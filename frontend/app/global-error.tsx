"use client";

import "./globals.css";

/** Last resort for an error in the root layout itself, so it has to bring its own page. */
export default function GlobalError({
  reset,
}: {
  error: Error;
  reset: () => void;
}) {
  return (
    <html lang="en">
      <body>
        <main id="main" className="mx-auto max-w-[1280px] px-5 py-20 sm:px-10">
          <title>GitWise could not load</title>
          <h1 className="font-heading text-title">GitWise could not load</h1>
          <p role="alert" className="mt-4 max-w-md text-muted">
            Something went wrong while loading the page. Try again in a moment.
          </p>
          <button
            type="button"
            onClick={reset}
            className="mt-8 inline-flex h-10 items-center rounded-control bg-ink px-4 text-sm font-semibold text-paper"
          >
            Try again
          </button>
        </main>
      </body>
    </html>
  );
}
