# ADR 0022: Module Presets Belong To The Module Contract

- **Status:** Accepted
- **Date:** 2026-12-03
- **Relates to:** [ADR 0011](0011-backend-effects-chain.md) (the module contract and registry),
  [ADR 0013](0013-cli-first-agent-interface.md), [ADR 0019](0019-three-knob-row-card-height.md)

## Context

The EQ card had a Presets menu whose settings lived in the card's own code, so nothing else (other
cards, the CLI, MCP) could reach them. Modules with several interacting controls, such as the
Compressor, the Gate and the De-esser, benefit from the same kind of named starting points, and
more such modules are coming. The Normalize card also offered one-click values for a single
parameter, which the code called presets too.

## Decision

1. **A preset is part of the module definition.** `ModuleDef.presets` (`backend/fx/moduledef.py`)
   is a tuple of `Preset(name, params)` in menu order. `params` may be partial; whatever it leaves
   out takes the parameter's default, so a preset sounds the same whatever the module held before.
   Every preset is validated against the module's parameter model when the module is defined, so a
   range change that breaks one fails at import and in the tests.
2. **The registry sends every preset whole.** `GET /api/fx/modules` lists each module's presets with
   all parameters filled in. Clients apply one by replacing the module's parameters and compare
   against it to tell which preset the settings still match. The CLI and MCP take them from the
   same registry when they expose modules (ADR 0013).
3. **One menu for every card.** `web/src/editor/chain/ModulePresets.tsx` sits in the card header,
   after any card-specific header content and before the on/off switch, on every card whose module
   declares presets; no per-card code. Picking a preset is one undo step and never changes the
   on/off switch. The trigger shows the name of the preset the settings still equal, and "Presets"
   once they differ from all of them.
4. **Presets only where they save real work.** Modules with one to three controls get none; a knob
   is as quick as a menu.
5. **Single-parameter values are quick values.** The per-parameter buttons (Normalize's peak
   targets) are `quick_values` in `num_field` and the schema, so the two ideas never share a name.

## Consequences

- A new module adds presets by passing `presets=` to its `ModuleDef`; the card picks them up, and
  `web/e2e/fxModules.json` must be regenerated (`featherfoley.fx.snapshot`).
- Because presets ride in the header, they add no knob row; ADR 0019's height rule is unaffected.
  The trigger's width is capped (`.sfx-preset-trigger` in `web/src/index.css`) so a long preset
  name cannot crowd a narrow card's title.
- Changing a parameter's range or default can change what an existing preset sounds like (left-out
  parameters follow the default); check the presets of a module whenever its parameters change.
- User-saved presets are not covered: they would need storage and naming, and a decision of their
  own.
