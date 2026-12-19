"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Button, LinkButton } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import { ApiError, describeError } from "@/lib/api/error";
import { parseCitations, uniqueCitations } from "@/lib/chat/citations";
import { completionAnnouncement, pairMessages } from "@/lib/chat/history";
import { useChatHistory } from "@/lib/chat/queries";
import { useChatStream } from "@/lib/chat/use-chat-stream";
import { suggestions } from "@/lib/repos/overview";
import { useRepoContext } from "@/components/repos/repo-context";
import { AnswerBlock } from "./answer-block";
import { Composer } from "./composer";
import { SessionList } from "./session-list";

const parseId = (value: string | null): number | null =>
  value !== null && /^[1-9]\d{0,9}$/.test(value) ? Number(value) : null;

function Question({ children }: { children: React.ReactNode }) {
  return <h2 className="font-heading text-[1.625rem] leading-9">{children}</h2>;
}

export function ChatView() {
  const { repo } = useRepoContext();
  const router = useRouter();
  const params = useSearchParams();
  const base = `/repos/${repo.id}/chat`;
  const urlSession = parseId(params.get("s"));
  const prefill = params.get("q");

  const [draft, setDraft] = useState(() => prefill ?? "");
  const input = useRef<HTMLTextAreaElement>(null);
  const liveTurn = useRef<HTMLDivElement>(null);

  const stream = useChatStream({
    repoId: repo.id,
    sessionId: urlSession,
    onAnswered: (sessionId) => {
      // The first answer creates the conversation. Put it in the address without leaving.
      if (sessionId !== urlSession)
        router.replace(`${base}?s=${sessionId}`, { scroll: false });
    },
  });
  const { turn } = stream;
  const history = useChatHistory(repo.id, urlSession);

  // Following a link to another conversation, or to New chat, starts that conversation clean.
  // Only a change of the address counts, so our own update after the first answer is ignored.
  const turnSession = useRef(turn.sessionId);
  useEffect(() => {
    turnSession.current = turn.sessionId;
  });
  const reset = stream.reset;
  useEffect(() => {
    if (urlSession !== turnSession.current) reset(urlSession);
  }, [urlSession, reset]);

  // A question linked from the overview fills the box, and is then dropped from the address so
  // a reload does not fill it again. Nothing is sent until the person presses Send.
  useEffect(() => {
    if (prefill === null) return;
    input.current?.focus();
    const rest = new URLSearchParams(params.toString());
    rest.delete("q");
    const query = rest.toString();
    router.replace(query ? `${base}?${query}` : base, { scroll: false });
  }, [prefill, params, router, base]);

  // Bring the new question into view when one is asked.
  useEffect(() => {
    if (turn.status === "sending")
      liveTurn.current?.scrollIntoView({ block: "nearest" });
  }, [turn.status]);

  const exchanges = history.data ? pairMessages(history.data.messages) : [];
  const saved = new Set(history.data?.messages.map((m) => m.id));
  // Once the saved history includes this answer, it is shown from there, not twice.
  const showLive =
    turn.status !== "idle" &&
    !(turn.messageId !== null && saved.has(turn.messageId));
  const finalCitations =
    turn.status === "done"
      ? uniqueCitations(parseCitations(turn.text)).length
      : 0;
  const announcement = completionAnnouncement(turn.status, finalCitations);
  const busy = stream.busy;
  const empty = urlSession === null && turn.status === "idle";

  const notFound =
    history.error instanceof ApiError && history.error.isNotFound;

  return (
    <div className="grid grid-cols-1 gap-10 lg:grid-cols-[17rem_minmax(0,1fr)] lg:gap-0">
      <aside
        aria-label="Conversations"
        className="lg:border-r lg:border-rule lg:pr-8"
      >
        <SessionList repoId={repo.id} activeId={urlSession} />
      </aside>

      <section aria-label="Conversation" className="min-w-0 lg:pl-12">
        <div className="max-w-3xl">
          <p role="status" className="sr-only">
            {announcement}
          </p>

          {urlSession !== null && history.isPending ? (
            <LoadingRegion label="Loading the conversation">
              <Skeleton className="h-8 w-2/3" />
              <Skeleton className="mt-6 h-5 w-full" />
              <Skeleton className="mt-3 h-5 w-5/6" />
            </LoadingRegion>
          ) : null}

          {urlSession !== null && history.isError ? (
            notFound ? (
              <Notice
                tone="info"
                title="That conversation could not be found"
                className="mb-8"
              >
                It may have been removed.{" "}
                <LinkButton href={base} variant="secondary" className="mt-3">
                  Start a new chat
                </LinkButton>
              </Notice>
            ) : (
              <Notice
                tone="bad"
                title="Could not load this conversation"
                className="mb-8"
              >
                <p>{describeError(history.error)}</p>
                <Button
                  variant="secondary"
                  className="mt-3"
                  pending={history.isFetching}
                  pendingLabel="Retrying…"
                  onClick={() => void history.refetch()}
                >
                  Try again
                </Button>
              </Notice>
            )
          ) : null}

          <div className="space-y-12">
            {exchanges.map((exchange) => (
              <article
                key={exchange.key}
                aria-label="Question and answer"
                className="space-y-6"
              >
                {exchange.question ? (
                  <Question>{exchange.question.content}</Question>
                ) : null}
                {exchange.answer ? (
                  <AnswerBlock
                    repoId={repo.id}
                    text={exchange.answer.content}
                    checked
                  />
                ) : (
                  <p className="text-muted">
                    No answer was saved for this question. Ask it again to get
                    one.
                  </p>
                )}
              </article>
            ))}

            {showLive ? (
              <article
                ref={liveTurn}
                aria-label="Question and answer"
                aria-busy={busy}
                className="space-y-6 scroll-mb-40"
              >
                <Question>{turn.question}</Question>
                {turn.status === "sending" && turn.text === "" ? (
                  <p role="status" className="text-muted">
                    Reading the code…
                  </p>
                ) : null}
                {turn.text !== "" ? (
                  <AnswerBlock
                    repoId={repo.id}
                    text={turn.text}
                    checked={turn.status === "done"}
                  />
                ) : null}
                {turn.status === "streaming" ? (
                  <p className="text-sm text-muted">
                    Citations are checked when the answer is complete.
                  </p>
                ) : null}
                {turn.status === "stopped" ? (
                  <p className="text-sm text-muted">
                    Stopped. This partial answer is not saved, so it will not be
                    here after a reload.
                  </p>
                ) : null}
                {turn.status === "error" && turn.error ? (
                  <Notice tone="bad" title="The answer could not be completed">
                    <p>{turn.error.message}</p>
                    {turn.text !== "" ? (
                      <p className="mt-1">
                        The text above is what arrived before it stopped, and it
                        is not saved.
                      </p>
                    ) : null}
                    <Button
                      variant="secondary"
                      className="mt-3"
                      onClick={() => {
                        stream.send(turn.question);
                      }}
                    >
                      Ask again
                    </Button>
                  </Notice>
                ) : null}
              </article>
            ) : null}
          </div>

          {empty ? (
            <div className="mb-10">
              <h2 className="font-heading text-section">
                Ask about this repository
              </h2>
              <p className="mt-3 max-w-xl text-muted">
                Answers come from the repository&apos;s code and point to the
                exact lines they rely on.
              </p>
              <ul role="list" className="mt-5 max-w-xl border-t border-rule">
                {suggestions([]).map((question) => (
                  <li key={question} className="border-b border-rule">
                    <button
                      type="button"
                      onClick={() => {
                        setDraft(question);
                        input.current?.focus();
                      }}
                      className="w-full rounded-chip py-3 text-left underline-offset-4 hover:underline"
                    >
                      {question}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          <div className={exchanges.length > 0 || showLive ? "mt-14" : "mt-6"}>
            <Composer
              value={draft}
              onChange={setDraft}
              onSend={stream.send}
              onStop={stream.stop}
              busy={busy}
              inputRef={input}
            />
          </div>
        </div>
      </section>
    </div>
  );
}
