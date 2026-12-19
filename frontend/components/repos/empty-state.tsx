const EXAMPLES = [
  "https://github.com/pallets/click",
  "https://github.com/sindresorhus/ky",
  "https://github.com/tj/commander.js",
] as const;

type Props = { onPick: (url: string) => void };

/** First visit: say what to do, and offer small public repositories to start with. */
export function EmptyState({ onPick }: Props) {
  return (
    <section aria-labelledby="empty-heading" className="mt-10 max-w-xl">
      <h2 id="empty-heading" className="font-heading text-section">
        Add your first repository
      </h2>
      <p className="mt-3 text-muted">
        Paste the URL of a public GitHub repository above. GitWise reads it in
        the background, and you can browse the files while it finishes.
      </p>
      <p className="mt-6 text-sm font-semibold text-muted">
        Or start with a small example
      </p>
      <ul className="mt-2 border-t border-rule">
        {EXAMPLES.map((url) => (
          <li key={url} className="border-b border-rule">
            <button
              type="button"
              onClick={() => onPick(url)}
              className="w-full rounded-chip py-3 text-left font-mono text-sm underline-offset-4 hover:underline"
            >
              {url.replace("https://github.com/", "")}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
