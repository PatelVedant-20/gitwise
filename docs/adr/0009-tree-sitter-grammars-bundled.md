# ADR-0009: Pin tree-sitter-language-pack below 1.0 so grammars are bundled
- Status: Accepted
- Date: 2026-12-18

## Context
Parsing uses tree-sitter grammars from `tree-sitter-language-pack`. From 1.0 on, the wheel is a small shim and downloads each grammar (compiled native code) from the network the first time it is used. That would add a hidden network call outside the four allowed network modules, a supply-chain exposure, and a cold-start download on a free host with an ephemeral disk.

## Decision
Pin `tree-sitter-language-pack==0.13.0`, which ships every grammar inside the wheel. Verified by loading all six grammars (Python, JavaScript, TypeScript, TSX, Go, Java) with sockets blocked. Grammar access goes through `services/languages.py` only.

## Alternatives considered
- **Latest 2.x:** current grammars, but downloads at runtime (see above).
- **One package per grammar** (`tree-sitter-python` and so on): a few MB instead of 170 MB, and no download. A good fallback if image size becomes a problem; the swap is contained in `services/languages.py`.

## Consequences
- About 170 MB installed, much of it grammars we do not use.
- Grammar versions are frozen at the 0.13.0 release; newer syntax may parse with errors. Parse errors must never fail a file (the chunker falls back to line windows).
- Upgrading means changing the pin and re-checking that nothing is downloaded.
