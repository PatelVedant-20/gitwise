import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import type { SignInProblem } from "@/lib/auth/errors";

type SignInViewProps = {
  problem: SignInProblem | null;
  /** Starts the GitHub sign-in. Runs on the server. */
  action: () => Promise<void>;
};

/** The part of the sign-in page that depends on the request: the alert and the button. */
export function SignInView({ problem, action }: SignInViewProps) {
  return (
    <>
      {problem ? (
        <Notice tone={problem.tone} title={problem.title} className="mt-8">
          {problem.message}
        </Notice>
      ) : null}
      <form action={action} className="mt-8">
        <Button type="submit" size="form" className="w-full max-w-md">
          Continue with GitHub
        </Button>
      </form>
    </>
  );
}

type Row = { title: string; detail?: string; requested: boolean };

const ROWS: Row[] = [
  {
    title: "Your public profile",
    detail: "Name, username and avatar, to show who is signed in.",
    requested: true,
  },
  {
    title: "Your public repositories",
    detail: "So you can pick one to analyze. Public only.",
    requested: true,
  },
  { title: "Private repositories", requested: false },
  {
    title: "Permission to write or change anything on GitHub",
    requested: false,
  },
];

/** What the sign-in asks GitHub for, and what it does not. */
export function PermissionList() {
  return (
    <section aria-labelledby="asks-heading">
      <h2 id="asks-heading" className="font-heading text-section">
        What GitWise asks for
      </h2>
      <ul className="mt-6 border-t border-rule">
        {ROWS.map((row) => (
          <li key={row.title} className="flex gap-4 border-b border-rule py-4">
            <span
              aria-hidden="true"
              className={
                row.requested
                  ? "w-4 shrink-0 text-ok"
                  : "w-4 shrink-0 text-muted"
              }
            >
              {row.requested ? "✓" : "×"}
            </span>
            {row.requested ? (
              <div>
                <p className="font-medium">
                  <span className="sr-only">Requested: </span>
                  {row.title}
                </p>
                <p className="text-muted">{row.detail}</p>
              </div>
            ) : (
              <p className="text-muted">Not requested: {row.title}</p>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
