# Planning checklist

Answer every question in the plan or mark it explicitly "not applicable — reason".

## Scope

- [ ] Which `PROMPT.md` phase / acceptance criteria does this serve?
- [ ] Which files exist today? (verified by listing, not assumed)
- [ ] Which files will be created or edited?
- [ ] Does the change cross layers (protocol / UI / persistence)? If yes, which
      instruction files apply?

## Invariants (from AGENTS.md)

- [ ] Which one-owner rule applies (client factory, write path, node management,
      history update, file transfer, recording writer, async bridge)?
- [ ] Does the change touch a versioned document? Then: format + version keys, older
      versions load, newer refused, unknown keys filtered, atomic write.
- [ ] Does the change touch credentials? Then: memory-only, redaction, refused by
      `assert_no_secrets`.
- [ ] Does the change touch device traffic? Then: read-only by default, guarded and
      confirmed single targets, one send, no retry.
- [ ] Does the change touch layout or panels? Then: machine-local layout, hiding a
      panel causes no device activity.

## Verification

- [ ] Which test proves each increment works? (unit / integration / offscreen GUI /
      recording durability / boundary AST)
- [ ] Which gate command closes the increment? Every increment ends green.
- [ ] Which docs go stale and are updated in the same change?

## Authorization

- [ ] Does anything need operator authorization (commit, tag, live hardware, new
      dependency)? List it explicitly; do not proceed on it silently.
