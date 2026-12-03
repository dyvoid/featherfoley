# ADR 0021: Chain Bypass Is Part Of The Edit

- **Status:** Accepted
- **Date:** 2026-12-03
- **Amends:** [ADR 0011](0011-backend-effects-chain.md), Chain model and UI item 1 (the chain
  document)

## Context

Comparing a sound with and without its processing means switching every module off and back on
one by one, and remembering which ones were off to begin with. A single switch for the whole
chain can either be a monitoring aid (only playback changes) or an edit (everything downstream
follows it).

## Decision

1. **The chain document gains `bypassed`**, beside the modules and the Output fader. It bypasses
   every module; each module keeps its own `enabled`, so turning the chain back on restores them
   as they were. The trim and the Output fader are not modules and still apply.
2. **It is an edit, not a monitoring aid:** what plays is what is saved, exported and handed to
   Loop, Variations and Split, and it is undone like a module's switch. The output dialog says
   so ("All modules bypassed"), so a bypass left on is visible before a save.
3. **One derived chain for everything downstream.** `playedChain` (`web/src/editor/chain/model.ts`)
   turns the document into the chain as it plays, with every module off while bypassed. The
   Studio renders, measures, views and saves that; only the chain panel edits the document
   itself. The backend chain spec is unchanged: it receives the modules switched off.
4. **Keys and rules:** Keyboard Contract P18 and S27.

## Consequences

- Monitoring-only listening aids (the module view's Final output switch, a module's delta) stay
  view state; a bypassed chain leaves them nothing to act on, as a bypassed module does.
- Code that needs a module's effective state reads the played chain, never `doc.bypassed` and
  `enabled` separately.
