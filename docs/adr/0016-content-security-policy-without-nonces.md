# ADR-0016: Content-Security-Policy without nonces
- Status: Accepted
- Date: 2026-12-19

## Context
The frontend should send a Content-Security-Policy so that a mistake in the app cannot load code from, or send data to, an origin we did not choose. The strictest form uses a fresh nonce on every response: scripts without that nonce do not run, even inline ones.

A nonce has to be generated per request and written into the page's own scripts. With `cacheComponents` and partial prerendering, the static part of each page is built once at deploy time and has no request to take a nonce from. Using nonces would mean every page is rendered on demand, which gives up the prerendered shell and slows the first byte on a free tier.

## Decision
`next.config.ts` sends one fixed policy on every response:

- `default-src 'self'`.
- `script-src 'self' 'unsafe-inline'` and `style-src 'self' 'unsafe-inline'`, because Next.js writes page data into inline scripts and React sets inline styles. `'unsafe-eval'` is added only in development.
- `connect-src 'self'` plus the API's origin, taken from `NEXT_PUBLIC_API_URL`. The browser may talk to nothing else.
- `img-src 'self' data:`, `font-src 'self'` (fonts come from `next/font`, which hosts them with the app).
- `object-src 'none'`, `base-uri 'self'`, `frame-ancestors 'none'`, and `form-action 'self' https://github.com` for the sign-in redirect.

The app has no place where text becomes markup: answers, explanations and file contents are rendered as React text, so there is no `dangerouslySetInnerHTML`. The browser tests fail if any page or flow triggers a policy violation.

## Alternatives considered
- **Nonce on every response:** the strictest, and blocks injected inline scripts. It costs partial prerendering and needs every page to be dynamic.
- **Hashes of the inline scripts:** Next.js inline scripts change with each build and each page, so the list would have to be generated and kept in step by tooling Next.js does not provide for this setup.
- **No policy:** nothing limits where a bug could send data.

## Consequences
- Injected inline script is not blocked by the policy. The defence against that is not building markup from text, which is a rule for new code.
- Everything else in the list is enforced: no third-party script, frame, form target, object or network call.
- Changing the API's address means rebuilding, because the policy is read at build time.
- If prerendering is ever dropped, switch to nonces and tighten `script-src`.
