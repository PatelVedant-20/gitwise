"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent, type RefObject } from "react";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { ApiError, describeError } from "@/lib/api/error";
import { formatWait } from "@/lib/format";
import { parseRepoUrl } from "@/lib/repo-url";
import { useAddRepo } from "@/lib/repos/queries";

/** Turns what the server said into a sentence that tells the person what to do next. */
export function addRepoMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.isRateLimited) {
      return error.retryAfterSeconds
        ? `Too many imports. Try again in ${formatWait(error.retryAfterSeconds)}.`
        : "Too many imports. Try again later.";
    }
    if (error.isNotFound) {
      return "That repository was not found. Check the URL. Only public repositories are supported.";
    }
  }
  return describeError(error);
}

type Props = {
  value: string;
  onValueChange: (value: string) => void;
  inputRef: RefObject<HTMLInputElement | null>;
};

/** The add-repository form: validates first, then imports and opens the repository. */
export function AddRepoForm({ value, onValueChange, inputRef }: Props) {
  const router = useRouter();
  const add = useAddRepo();
  const [error, setError] = useState<string>();
  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (add.isPending) return;
    const parsed = parseRepoUrl(value);
    if (!parsed.ok) {
      setError(parsed.message);
      inputRef.current?.focus();
      return;
    }
    setError(undefined);
    add.mutate(parsed.url, {
      onSuccess: (result) => {
        onValueChange("");
        // An already indexed commit comes back ready, so this opens it straight away.
        router.push(`/repos/${result.repo_id}`);
      },
      onError: (failure) => {
        setError(addRepoMessage(failure));
        inputRef.current?.focus();
      },
    });
  }

  return (
    <form onSubmit={onSubmit} noValidate className="w-full sm:max-w-xl">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
        <Field
          ref={inputRef}
          name="url"
          label="GitHub repository URL"
          labelHidden
          placeholder="https://github.com/owner/repo"
          mono
          value={value}
          onChange={(event) => {
            onValueChange(event.target.value);
            if (error) setError(undefined);
          }}
          error={error}
          autoComplete="off"
          spellCheck={false}
          className="flex-1"
        />
        <Button
          type="submit"
          size="form"
          pending={add.isPending}
          pendingLabel="Adding…"
        >
          Add repository
        </Button>
      </div>
    </form>
  );
}
