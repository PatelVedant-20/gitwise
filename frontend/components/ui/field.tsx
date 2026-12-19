import { useId, type ComponentProps } from "react";
import { cn } from "@/lib/utils";

type FieldProps = Omit<ComponentProps<"input">, "id"> & {
  label: string;
  /** Keeps the label for assistive technology but does not show it. */
  labelHidden?: boolean;
  hint?: string;
  error?: string;
  mono?: boolean;
  id?: string;
};

export function Field({
  label,
  labelHidden = false,
  hint,
  error,
  mono = false,
  id,
  className,
  ...rest
}: FieldProps) {
  const generated = useId();
  const inputId = id ?? generated;
  const hintId = `${inputId}-hint`;
  const errorId = `${inputId}-error`;
  const describedBy = [hint ? hintId : null, error ? errorId : null]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={cn("flex flex-col gap-1.5", className)}>
      <label
        htmlFor={inputId}
        className={cn("text-sm font-medium", labelHidden && "sr-only")}
      >
        {label}
      </label>
      <input
        id={inputId}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy || undefined}
        className={cn(
          "h-11 w-full rounded-control border bg-paper px-3 text-[15px] text-ink",
          error ? "border-bad" : "border-control",
          mono && "font-mono text-sm",
        )}
        {...rest}
      />
      {hint ? (
        <p id={hintId} className="text-sm text-muted">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p
          id={errorId}
          role="alert"
          className="flex items-center gap-2 text-sm text-ink"
        >
          <span
            aria-hidden="true"
            className="size-2 shrink-0 rounded-full bg-bad"
          />
          {error}
        </p>
      ) : null}
    </div>
  );
}
