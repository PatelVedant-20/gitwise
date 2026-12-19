"use client";

import { useRouter } from "next/navigation";
import { useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { signInUrl } from "@/lib/auth/redirect";
import { parseRepoUrl } from "@/lib/repo-url";

/**
 * The landing page's address field. Visitors here are signed out, so a valid address sends
 * them to sign in and then on to the dashboard, which adds the repository.
 */
export function AnalyzeForm() {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string>();

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const result = parseRepoUrl(
      new FormData(event.currentTarget).get("url")?.toString() ?? "",
    );
    if (!result.ok) {
      setError(result.message);
      input.current?.focus();
      return;
    }
    setError(undefined);
    router.push(signInUrl(`/repos?add=${encodeURIComponent(result.url)}`));
  }

  return (
    <form onSubmit={onSubmit} noValidate className="mt-10 max-w-xl">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
        <Field
          ref={input}
          name="url"
          label="GitHub repository URL"
          labelHidden
          placeholder="https://github.com/owner/repo"
          mono
          error={error}
          autoComplete="off"
          spellCheck={false}
          className="flex-1"
        />
        <Button type="submit" size="form" className="sm:mt-0">
          Analyze
        </Button>
      </div>
      <p className="mt-3 text-sm text-muted">
        Free to use. Private repositories are not supported.
      </p>
    </form>
  );
}
