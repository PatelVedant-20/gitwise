import Link from "next/link";
import { StatusDot } from "@/components/ui/status-dot";
import type { RiskItem } from "@/lib/analysis/derive";

type Props = { items: RiskItem[]; unpinned: number; hidden: number };

/** Risks, worst first, each with a plain-text severity as well as a coloured dot. */
export function RisksList({ items, unpinned, hidden }: Props) {
  if (items.length === 0 && unpinned === 0) {
    return (
      <p className="text-muted">
        No risks were found: no secret-looking strings, outdated dependencies or
        untested folders.
      </p>
    );
  }
  return (
    <div>
      <ul role="list" className="border-t border-rule">
        {items.map((item) => (
          <li key={item.id} className="border-b border-rule py-4">
            <div className="flex items-start justify-between gap-4">
              <h4 className="font-medium">
                <StatusDot tone={item.tone}>
                  <span>
                    <span className="sr-only">
                      {item.tone === "bad" ? "High: " : "Medium: "}
                    </span>
                    {item.title}
                  </span>
                </StatusDot>
              </h4>
              {item.href ? (
                <Link
                  href={item.href}
                  className="inline-block shrink-0 py-1 text-sm underline underline-offset-4"
                >
                  {item.linkLabel}
                </Link>
              ) : null}
            </div>
            <p className="mt-1 break-words text-sm text-muted">{item.detail}</p>
            {item.note ? <p className="mt-1 text-sm">{item.note}</p> : null}
          </li>
        ))}
      </ul>
      {unpinned > 0 ? (
        <p className="mt-4 text-sm text-muted">
          {unpinned}{" "}
          {unpinned === 1 ? "dependency allows" : "dependencies allow"} any
          newer version (unpinned). That is common and not counted as a risk.
        </p>
      ) : null}
      {hidden > 0 ? (
        <p className="mt-2 text-sm text-muted">
          {hidden} more findings are not listed here.
        </p>
      ) : null}
    </div>
  );
}
