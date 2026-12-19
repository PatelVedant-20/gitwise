const STEPS = [
  {
    title: "Import the repository",
    text: "Paste a URL. The code is parsed into functions and classes in the background, and you can browse while it finishes.",
  },
  {
    title: "Ask in plain language",
    text: "Answers stream in with references to the exact lines they came from.",
  },
  {
    title: "Check the references",
    text: "Each citation is validated against the code that was retrieved. A reference that does not match is removed.",
  },
];

export function HowItWorks() {
  return (
    <section aria-labelledby="how-heading" className="mt-20 max-w-3xl">
      <h2 id="how-heading" className="font-heading text-section">
        How it works
      </h2>
      <ol role="list" className="mt-6 border-t border-rule">
        {STEPS.map((step, index) => (
          <li key={step.title} className="flex gap-6 border-b border-rule py-6">
            <span
              aria-hidden="true"
              className="w-8 shrink-0 pt-0.5 font-mono text-muted"
            >
              {String(index + 1).padStart(2, "0")}
            </span>
            <div>
              <h3 className="font-sans font-semibold">{step.title}</h3>
              <p className="mt-1 max-w-xl text-muted">{step.text}</p>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
