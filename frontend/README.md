# GitWise web app

The Next.js front end for GitWise: sign in with GitHub, add a public repository, then read its
summary, files, dependency graph and analysis, and chat with answers that cite exact lines.
It talks to the FastAPI backend in `../backend` directly from the browser.

## Requirements

- Node 24 (see `../.nvmrc`) and pnpm 12.
- The backend running on `http://localhost:8000` for real data (`docker compose up -d --wait`
  in the repository root, then `make api` and `make worker`). The tests do not need it.

## Set up

```powershell
pnpm install
Copy-Item .env.example .env.local   # then fill in the blanks
pnpm dev                            # http://localhost:3000
```

`.env.local` is git-ignored. `AUTH_SECRET` must be exactly the same value as in the backend's
`.env`, because the API verifies the session token with it. It stays on the server and is never
exposed to the browser. Sign-in needs a GitHub OAuth app whose callback URL is
`http://localhost:3000/api/auth/callback/github`.

## Commands

| Command                     | What it does                                                                            |
| --------------------------- | --------------------------------------------------------------------------------------- |
| `pnpm dev`                  | Development server.                                                                     |
| `pnpm lint`                 | ESLint.                                                                                 |
| `pnpm typecheck`            | Generates route types, then TypeScript in strict mode.                                  |
| `pnpm test`                 | Unit and component tests (Vitest, jsdom, Testing Library, axe).                         |
| `pnpm e2e`                  | Browser tests (Playwright, axe). See below.                                             |
| `pnpm contrast`             | Checks every text and background colour pair against WCAG AA.                           |
| `pnpm build` / `pnpm start` | Production build and server.                                                            |
| `pnpm api:types`            | Regenerates `lib/api/schema.d.ts` from the backend's OpenAPI schema. Commit the result. |
| `pnpm check:auth`           | Checks that a token signed here is accepted by the running backend.                     |
| `pnpm icons`                | Rebuilds the favicon and app icons from the logo.                                       |

## Tests

**Unit and component tests** live in `tests/unit`. They render components with a fresh query
client and a mocked API, and run axe on the main states. Shared helpers are in `tests/helpers`.

**Browser tests** live in `tests/e2e` and use a real Chrome, so they check what jsdom cannot:
colour contrast, focus, layout and sideways scrolling at 1280px and 320px wide.

- The API is answered by the tests (`tests/e2e/mock-api.ts`), so no Docker, database or GitHub
  account is needed, and nothing leaves the machine.
- The app is built into `.next-e2e` and served on port 3100, so a running dev server is left
  alone. The first run builds the app, which takes a minute.
- Without a browser installed, run `pnpm exec playwright install chromium` once. To use the
  Chrome you already have, set `PW_CHANNEL=chrome` (`$env:PW_CHANNEL = "chrome"` in PowerShell).
- Every page is checked for WCAG 2.2 AA violations, a single `main` and `h1`, no sideways
  scroll, and no Content-Security-Policy violation. Flows cover adding a repository, asking a
  question, browsing files by keyboard, copying a line link, the graph, and re-running the
  analysis.

CI runs lint, typecheck, unit tests, the contrast check, a production build and the browser
tests on every push.

## How it is organised

```text
app/          routes: /signin, /repos, /repos/[id] and its chat, files, graph and analysis pages
components/   ui (buttons, fields, tables), layout, and one folder per feature
lib/          api (client, endpoints, generated types), auth, sse, and one folder per feature
tests/        unit, e2e, helpers
```

The ideas worth knowing before changing something:

- **Auth.** Auth.js keeps a 24-hour session cookie. A short-lived (15 minute) plain HS256 token
  for the API is minted from it, held in memory only (never in storage), and refreshed once on a
  401 before signing out. See `../docs/adr/0007-session-jwt-claims.md`.
- **API access.** Components call functions in `lib/api/endpoints.ts`, never `fetch`. Errors
  arrive as `ApiError` with plain messages; 429 carries the retry time.
- **Live progress and chat** use a `fetch`-based event stream reader (`lib/sse`), not
  `EventSource`, so it can send the token, be aborted, and handle events split across chunks.
  Progress streams reconnect with a backoff. Chat is never retried automatically.
- **A repository's state** decides which tabs are open (`lib/repos/availability.ts`): the
  overview always, files, graph and analysis once the code is parsed, chat once it is ready.
- **Citations.** An answer's text is parsed for `[path:L10-L42]` markers. The saved text from the
  server replaces the streamed text when the answer completes, so only citations the server
  checked become buttons.
- **No graph or chart library.** The dependency graph is drawn as SVG from a layout in
  `lib/graph/layout.ts`.
- **Security headers and CSP** are set in `next.config.ts`; the reasoning is in
  `../docs/adr/0016-content-security-policy-without-nonces.md`.
- **Accessibility** is part of the definition of done: keyboard use, visible focus, 24px minimum
  targets, and no information carried by colour alone.
