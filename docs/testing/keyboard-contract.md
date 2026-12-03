# Keyboard Contract

The expected keyboard behavior of the web app, as a checklist. Each rule has an ID; the
Playwright specs in `web/e2e/` reference these IDs in their test titles, so a failing test
names the rule it broke. Change a rule here first, then the code and its test.

Global principles:

- **Typing is never hijacked.** Keys typed into a text field (input, textarea, select,
  contentEditable) are never treated as shortcuts, except the documented exceptions below.
- **Focused controls act natively.** Space/Enter on a focused button, switch, checkbox or option
  activates that control, and only that control (no app shortcut fires as well).
- **Mouse clicks don't leave stray focus.** After a mouse click in a result row, Space/Enter act
  on the library, not on whatever button or dropdown had focus before.
- **Browser chords stay the browser's.** Ctrl/Cmd/Alt combinations pass through untouched,
  except Alt+1 / Alt+2 (switch tabs), and in the Studio Ctrl/Cmd+S (save), Ctrl/Cmd+Z,
  Ctrl/Cmd+Shift+Z and Ctrl/Cmd+Y (undo / redo, S23) and Alt+ArrowUp / Alt+ArrowDown on a
  focused module row (S22).
- **Held keys don't repeat actions.** Auto-repeat is ignored for one-shot actions (play, save,
  favorite, toggles); only continuous actions (marker nudge, list navigation) repeat.
- **One audio stream** plays at a time. Only the tab in front plays; switching tabs stops
  playback, and each tab keeps its own position.

## Library view

| ID | Context | Key | Expected |
|---|---|---|---|
| L1 | results shown | ArrowDown / ArrowUp | Move selection one row (clamped), scroll it into view. Past the loaded rows, more load. |
| L2 | results shown | Space | Play/pause the selected row at its best-chunk offset. Starting another row stops the first. |
| L3 | results shown | Enter | Toggle the inspector panel. |
| L4 | results shown | F | Toggle favorite on the selected row. |
| L5 | results shown | R | Reveal the selected file. On failure an error toast says so. |
| L6 | anywhere outside a text field | `/` | Focus the search box. |
| L7 | search box focused | Escape | Blur the search box; library shortcuts work again. |
| L8 | results shown | E | Load the selected row into the Studio and switch to the Studio tab; library audio stops. See T4/T5 for what happens to work already in the Studio. |
| L9 | a row button (Play/Edit/Reveal/Similar/Favorite) was mouse-clicked | Space / Enter / arrows | Act on the library selection (focus was released by the click). |
| L10 | a row button is focused by Tab | Space / Enter | Activate that button only. |
| L11 | dropdown option picked by mouse, then a row's waveform clicked | Space | Play/pause; the dropdown does not reopen. |
| L12 | a dropdown (DsSelect) is open | ArrowUp/Down, Home, End | Move between options; the results selection does not move. |
| L13 | a dropdown is open | Escape | Close only the dropdown (inspector stays open); focus returns to its trigger. |
| L14 | a dropdown is open | Enter / Space on an option | Select it, close, focus the trigger. Tab closes it. |
| L15 | Library (folders) modal open | Tab / Shift+Tab | Focus stays inside the modal and wraps; disabled controls are skipped. |
| L16 | Library modal open | Escape | Close the modal; focus returns to the button that opened it. Library shortcuts are inert while open. |
| L17 | Remove root / Rebuild all | click | First click arms ("Confirm …") for ~3 s; only a second click acts. Remove is disabled while a scan runs. |
| L18 | Play from best match switch, Favorites only checkbox | Tab, then Space / Enter | Reachable by Tab and toggled by keyboard; exposes role and checked state. |
| L19 | an error in the Library or the Studio (e.g. reveal failed, render failed) | click × | Errors show as the kit's toast (danger dot, what failed, why), the same in both tabs, above the status bar; one stays until its × dismisses it or a newer error replaces it, and is not repeated in the status line. Status messages (e.g. "Finding sounds similar to …") stay in the status line and clear after ~5 s. The "Similar to …" chip in the search bar is not transient and has an "Exit similarity view" button. |
| L20 | Library modal / first-run screen | click / Enter | "Add folder…" opens the native picker and adds the pick. "or enter a path" reveals an empty, focused path field (no placeholder); Enter adds and hides it; Cancel hides it and returns focus to "or enter a path". |
| L21 | UI opened from another machine on the LAN (`/api/library` reports `is_local: false`) | R | Does nothing (no reveal request). Reveal, Copy path, Add folder, Remove, Scan and Rebuild controls are not rendered; the Folders list is read-only. Search, playback, favorites, Studio and save-to-library work as usual. |

## Tabs

| ID | Context | Key | Expected |
|---|---|---|---|
| T1 | anywhere, no dialog open | Alt+1 / Alt+2, or a click on a tab | Switch to the Library / Studio tab. Each tab keeps its state: Library query, filters, folders, scroll and selection; Studio file, edits, loop and variations settings, takes and page. |
| T2 | Studio tab, no file loaded | — | Empty state with Open file, Pick from Library (switches to the Library) and drag-and-drop. Ctrl/Cmd+S is blocked (no browser Save Page). |
| T3 | something is playing | switch tabs | Playback stops; coming back leaves the tab stopped at its position. |
| T4 | Edit in Studio / Open file / drop, Studio holds unsaved work | — | The new file replaces it at once; a toast "Studio now holds …" offers Undo for ~8 s, which restores the previous file with every edit, setting, take and its page. Work done meanwhile in the newer file is not dropped: Undo swaps, and the newer file is held with its own Undo. No toast when the Studio was empty or unedited; replacing unedited work keeps an Undo that is already offered. |
| T5 | Edit in Studio on the library file already loaded | E | Switch to the Studio; its edits are kept. |
| T6 | a dialog is open (Studio output dialog, Library modal) | Alt+1 / Alt+2, click on a tab | Nothing: the dialog keeps the keyboard, and its scrim covers the tab bar (a click there is a backdrop click). |

## Studio

The Studio has a waveform with the trim markers (IN / OUT) and, below it, a panel with two tabs
in the row above it: Edit (the effects chain: a module list, the module cards and the Output
strip) and Create (Loop, Variations and Split, the pages made from the edited sound, which open
as a sheet over the Studio).

| ID | Context | Key | Expected |
|---|---|---|---|
| S1 | Studio, nothing focused | Space | Play/pause. After playing through to the end, the next play starts from the top. A mouse-clicked Studio button (outside dialogs) or app tab keeps no focus, so Space plays after it. |
| S2 | Studio | Digit1–5 | Nothing: the number keys do not switch the Edit / Create tabs or open pages (the tabs, the Create buttons and C do). A page opens over the tab in front, and Back shows that tab again. |
| S3 | Studio, edit page (either tab) or Loop page | `[` / `]` | Select the start / end marker (the IN / OUT trim marker on the edit page). Not handled on the Variations and Split pages. |
| S4 | Studio, edit page (either tab) or Loop page | ArrowLeft / ArrowRight | Nudge the active marker 1 ms; Shift = 10 ms; auto-repeat keeps nudging. A focused EQ node or knob takes the arrows itself (S14, S7). |
| S5 | Studio | Ctrl/Cmd+S | Open Save to Library for the current page's output (the source's folder preselected; none for a local file). With no library folders configured: open the Download dialog instead. Never the browser's Save Page dialog, including while audio is still decoding and on auto-repeat. Ctrl+Shift+S and Ctrl+Alt+S are not the save chord. Matched on the typed key, not the physical key. |
| S6 | Studio | S / F / Home | Audition the loop seam / run loop search (both Loop page only; elsewhere not handled, and the Test Seam button is hidden) / restart playback. |
| S7 | slider (range input) or knob focused | ArrowLeft/Right/Up/Down, Home, End, PageUp/Down | Move the slider natively, or the knob a step (Shift: a tenth; PageUp/Down ten steps); no marker nudge. |
| S8 | slider or knob focused | Space, C, Ctrl/Cmd+S | Studio shortcuts still work. |
| S9 | checkbox / radio focused | Space / Enter | Toggle natively, once per press. |
| S10 | text or number input focused | digits / letters | Typed into the input; no module switch or shortcut. Ctrl/Cmd+S still opens save. |
| S11 | Studio | Ctrl/Cmd/Alt + other keys (e.g. Ctrl+1, Cmd+ArrowLeft) | Not handled; not preventDefault'd. |
| S12 | Studio | Escape | Loop, Variations or Split page: close it (Back), settings kept; the tab it opened over is in front again. Edit page: nothing (not prevented). Escape on a focused slider/checkbox blurs it first. |
| S13 | Studio, Variations page | G | Generate the takes. Not handled on other pages. |
| S14 | Tone & EQ, an EQ node focused (Tab, or a click on it) | ArrowLeft/Right, ArrowUp/Down, PageUp/Down | Move that band: frequency a semitone per press (Shift: a quarter), gain 0.5 dB (Shift: 0.1 dB), Q a sixth of an octave. High-/low-pass nodes take Left/Right only; Up/Down and PageUp/Down are not handled there. Auto-repeat keeps moving. |
| S15 | Tone & EQ, an EQ node focused | `0` | Reset the band as a double-click does: bell/shelf bands to 0 dB (frequency, Q, type kept), high-/low-pass to their default cutoff. |
| S16 | Tone & EQ, an EQ node focused | Space, C, Ctrl/Cmd+S | Studio shortcuts still work (as S8). |
| S18 | Studio, Split page | ArrowLeft / ArrowRight, J | The arrows select the previous / next piece (stopping at the first and last; while a piece plays, the newly selected one plays instead). J joins the selected piece with the next. `[` / `]` are not handled there. |
| S19 | Studio, Split page | P | Play the selected piece only; playback stops by itself at the piece's end. P again while it plays stops it. Space still plays the whole sound. |
| S20 | Studio, no text field focused | C | Switch the panel between the Edit and Create tabs (a click on the tab does the same). From Loop, Variations or Split: the page closes and the other tab shows. Auto-repeat does nothing. |
| S21 | Studio, edit page, the IN or OUT field focused | type a time, Enter / Tab / click away; Escape | The field takes seconds ("1.25", "1.25s") or milliseconds ("1250ms") and moves the marker there on Enter or when it loses focus, clamped to the sound and at least 4 samples before the other marker; an invalid entry reverts. Escape reverts the field and blurs it. Typed keys are not shortcuts (S10). |
| S22 | Edit tab, a module row's name focused | ArrowUp / ArrowDown, Alt+ArrowUp / Alt+ArrowDown, Delete / Backspace, Escape | Up / Down select (and focus) the previous / next module; Down from the last one selects the Output row, Up from Output the last module. Alt+Up / Alt+Down move the module one place in the chain, focus staying on it. Delete removes it and focus moves to the neighbour (or Output). Escape selects Output. |
| S23 | Studio, edit page, no text field focused | Ctrl/Cmd+Z; Ctrl/Cmd+Shift+Z or Ctrl/Cmd+Y | Undo / redo a chain edit: adding, removing, moving or switching a module, its settings, the Output fader and the trim. Changes of one control in quick succession (a drag, a burst of nudges, held keys) are one step. Selection and collapsed cards are not undone. In a text field these keys are the field's own. |
| S24 | Edit tab, the module picker open (P15) | typing; ArrowDown / ArrowUp; Enter; Escape | Focus starts in the picker's search box. Nothing is highlighted until a key is used: typing filters the modules by name and highlights the first match, Down / Up move the highlight through the shown modules column by column (wrapping), Enter adds the highlighted one (P12), closes the picker and focuses the new module's row. Typed keys are not Studio shortcuts (S10). Escape closes the picker from anywhere (the search box, blank space, the module list) before anything else acts on it, and focus returns to Add module. Left alone: a dialog above the Studio, a text field or toggle outside the picker (its own Escape first, S21; the next Escape closes the picker), and the Library while it shows (the picker stays open in the Studio). |
| S25 | Tone & EQ, a band's popover open | Tab, Shift+Tab, Escape | Focusing a node (Tab or a click) opens its band's popover. Tab from the node (or from the band's name in the strip that opened it) goes into the popover, Shift+Tab from its first control back to the node, Tab from its last control on to what follows the node (the next node opens its own). Escape closes the popover before anything else acts on it: from inside it focus returns to the node, from the node or the band strip focus stays. While a knob value is being typed, Escape first cancels the typing. Focus or a press anywhere but the popover, a node or the band strip closes it. |
| S27 | Studio, edit page, Edit tab, at least one module in the chain, no text field focused | B | Bypass the whole chain or turn it back on (P18), as its switch does, whatever has focus (a module row, a knob, a button). Not handled with no module, on the Create tab or on another page. Auto-repeat does nothing. |
| S17 | a module card, its Presets menu open | ArrowUp/Down, Home, End, Enter, Escape, Tab | The menu opens on the current preset (or the first). Move between presets (wrapping); Enter picks one, closes the menu and focus returns to the trigger. Escape closes only the menu and focus returns to the trigger; Tab closes it. |

## Studio save dialog

| ID | Context | Key | Expected |
|---|---|---|---|
| D1 | dialog opens | — | Focus lands in the filename field; any old error is cleared. |
| D2 | dialog open | Tab / Shift+Tab | Focus stays inside the dialog and wraps, including from outside it. |
| D3 | dialog open | Escape | Close the dialog only (stay in the Studio); focus returns to the opener. |
| D4 | filename field | Enter | Save once. A second Enter during the save does nothing. |
| D5 | Save to Library button | hold Enter | Opens the dialog; the auto-repeat must **not** also save. |
| D6 | filename field | hold Backspace / letters | Edits repeat normally. |
| D7 | dialog open | Ctrl/Cmd+S (any focus inside) | Blocked (no browser dialog), no second dialog or save. |
| D8 | "Replace file" checkbox | hold Space / Enter | Toggles once per press. |
| D9 | save fails | — | Error shown inside the dialog (role=alert); dialog stays open for retry. |
| D10 | the Studio's file is replaced while open (e.g. a file is opened) | — | Dialog closes; it is not open when Undo brings the old file back. |

## Studio pages and output

Behavior rules for the pages; the e2e tests reference these IDs too.

| ID | Context | Action | Expected |
|---|---|---|---|
| P1 | Loop page | Save to Library / Download | Outputs the loop with the crossfade baked in, named `<name>.loop`, tagged `loop`. |
| P2 | edit page (either tab) | Save to Library / Download | Outputs the edited sound, named `<name>.edit`, never tagged `loop`; no loop and no takes. |
| P3 | Variations page | Generate, take checkboxes | Every new take starts selected. Save and Download act on the selected takes, one file each; the buttons count them ("Download 5 files"). |
| P4 | Variations page, takes exist | the edit changes | "The edit changed after these takes were made." with Regenerate. Loop markers reset to the whole sound whenever the trim or direction changes. |
| P5 | Loop page / a take | Replace source | That output becomes the Studio's file (unsaved, amber dot), on the edit page, as in T4: Undo while the toast shows. |
| P6 | Loop, Variations or Split page | Tab; a click on the dimmed Studio around the sheet; Back | Loop, Variations and Split open as a sheet over the Studio, which stays in view but inert: Tab never lands on it. A click on it, or Back, closes the sheet (as Escape, S12), settings kept. The Create tab holds the three as large buttons. |
| P7 | Tone & EQ | click / drag / double-click / wheel; hover | The card is the graph with a band strip beside it; the spectrum legend and Presets sit in the card header. A press on a node, or on a band's name in the strip, opens that band's popover by its node: type (Bell / Shelf) or slope, the band's on/off and knobs for frequency, gain and Q (a cut band: cutoff). The popover sits above the node, or below it where there is no room, never covers its own node, stays inside the graph sideways and follows the node while it is dragged. A second press on the band's name closes it; hover alone opens nothing. The strip's power toggle switches a band on/off without opening it. Dragging a node moves frequency (and gain for bell/shelf; Shift = fine); double-click resets it (S15); the wheel over a bell/shelf node changes Q. The EQ card's own on/off switch (and its row's in the module list) bypasses all bands; a new EQ has only its Mid band on. Ctrl+click (Cmd+click) on a node or a knob resets it, like a double-click. Clicking a knob's value lets you type it ("1.2k", "-3"). The audio follows every change: renders run on the backend, one at a time with the latest settings queued, and the stage is `aria-busy` (showing "Rendering…" after a moment) while one is pending. |
| P8 | edit page (either tab) | Loop toggle in the transport | Preview repeats the whole edited sound instead of stopping at the end; switching it while playing carries on from the same place. One setting for the edit page. The Loop page has no toggle: it always previews the loop region on repeat. |
| P9 | Split page | pause settings, a click on a cut line, Join next, double-click, drag a cut line, Add cut, Reset cuts | The edited sound is cut where it stays below Threshold for at least Min Pause; head and tail silence is left out. Each piece keeps Padding of the pause on both sides (at most half the pause, so pieces never overlap); pieces shorter than Min Piece merge into the neighbour across the shorter pause (dotted line, not clickable). A click on a cut line joins the pieces there (dashed line); a click on a joined line cuts again. Joins survive setting changes while their pause still exists and are cleared when the edit changes. Cuts by hand (primary colour): a double-click on the waveform (off a cut line) or Add cut (at the playhead) adds one, snapped to the nearest zero crossing within 5 ms; it splits the piece exactly there (no padding, never merged for length). Dragging a cut line moves it (snapped on release); dragging an automatic cut joins it and leaves a cut by hand where it is dropped. A click on a cut by hand removes it. Reset cuts undoes every join and removes the cuts by hand; both are also cleared when the edit changes. On the Split page a double-click does not reset the zoom (Fit does). Pieces are named `<name>_01`, `_02`, ... |
| P10 | Variations or Split page | Download | Several files download as one stored zip by default (`<name>_takes.zip` / `<name>_pieces.zip`, name editable); "Download as one zip file" off downloads each file on its own. The choice is remembered per browser. Save to Library always saves one file each. Each piece has an Include switch: a piece switched off stays listed (dimmed, struck through, still playable) and dimmed on the waveform, but is left out of Download and Save; the others keep the names the list shows (no renumbering). The choice follows the piece through setting changes and is cleared when the edit changes. |
| P11 | Clipper, Gain, Normalize modules | knobs, presets, switches | The Clipper shaves its Peak reduction off the peak of the sound reaching it (the knee sets how soft; 0 is a hard clip): with a hard knee the peak drops by that amount. Gain and Normalize are separate modules, so their order decides the level: a Normalize after the clip lifts the clipped sound to its target (its quick values set common peak targets); a Gain after a Normalize moves the normalized level. 4x oversampling defaults to on; off is a draft at the base rate, and the output dialog then lists "NOT oversampled: draft, may alias". |
| P12 | Edit tab | Add module, the list, cards, Output | The chain starts empty and the Output row is selected. Add module (P15) inserts after the selected module (at the end with Output selected), selects the new one and scrolls its card into view; a module can be added more than once. Selecting a row scrolls its card into view and a click on a card selects its row. A row's switch and its card's switch are one setting (a bypassed module is struck through and dimmed). The × on a row or a card removes the module (undoable). Rows reorder by drag. A card collapses with the same button as the library's panels into an edge tab with its name (a click expands it, and the expanded card scrolls into view whole) and its switch. Cards are as wide as their controls and keep that width as values change (values, their type-in fields and level readouts have fixed widths). The Output strip is a master fader ([ADR 0015](../adr/0015-output-fader-master-range.md)): its fader sets the level after every module, +6 dB down to -inf (double-click or Ctrl/Cmd+click resets it to 0 dB; Home is -inf, End is +6). Beside it, on the same dB scale, a live meter of what plays (one bar per channel: peak, RMS, a hold line). The box above shows the highest live peak and turns red after a sample over 0 dBFS, holding until clicked; until something plays it gives the rendered output's peak, which a faint tick on the meter marks too. Knobs: drag up / down (Shift fine), the wheel, double-click or Ctrl/Cmd+click to reset, a click on the value to type one. The cards scroll sideways, with the mouse wheel and a scrollbar that is always there (an empty track while the cards fit), so a card's height does not depend on how many there are. |
| P13 | module cards | hover / focus a help icon; render | Every control has a tooltip (from the module's parameter descriptions), shown on hover or keyboard focus and drawn above everything, so a card's scrolling cannot clip it. Built-in modules have designed cards: Gain and Normalize show the peak going in and out (Normalize also the gain it applied); the Clipper draws its curve (knee and threshold relative to the peak reaching it) and gives the threshold in dBFS; Fades show each curve's shape and the level envelope over the sound; Utility groups offset and polarity apart from stereo, measures correlation going in and out and the side / mid ratio, and on a mono sound disables what needs two channels. The dynamics modules (Compressor, Gate) draw their transfer curve with the sound's level on it (the playhead's while playing, its loudest moment while stopped); the De-esser draws the spectrum of the sound reaching it with the band above its split and what it takes off (at the playhead while playing, at its most reduction while stopped). Each has a gain-reduction meter (now while playing, the most while stopped), and all of it follows the knobs at once, before any render. Not selected and behind another enabled module, such a card does not guess its input: it asks to be selected, in place of its meter, and keeps its size. A module without a designed card gets generated controls; a control that does nothing in the current state is hidden until it would act, and the card keeps its width. A card's collapse button leads its header. |
| P14 | Edit tab, a module selected (list row or card) | select; the Module / Final output switch; Escape in the list | The waveform shows that module's output (a bypassed one: its input), with its input drawn faintly behind it where it reaches further, and its own overlays at its own scale: a Clipper's threshold lines, a Fades module's curves, a Compressor's, Gate's or De-esser's gain reduction hanging from the top edge. A switch in the waveform's bar ("Showing <module> output | Final output") shows the final output instead while the module stays selected; the choice sticks across selections. The Output row or Escape in the module list select Output (the chain's result). Playback is always the chain's result. A selected EQ's input spectrum is its real input. |
| P15 | Edit tab, Add module | click Add module; hover, click; the help icons | Add module (a click toggles it) shows the module picker in place of the cards, which keep their state; the module list and the Output strip stay beside it, and its bottom edge lines up with theirs. It is the kit's command palette: a search line saying where a pick lands, then one column per category (categories without a match drop out) that wrap into more rows in a narrow window. The keyboard owns the highlight (S24); the mouse only gets the kit's hover, which never moves the highlight and leaves nothing behind, and a click on a row adds that module and closes the picker. Each row ends in a help icon whose Tip gives the module's description on hover or focus of the icon only; a click on it does not add. |
| P16 | a module's knobs, Edit tab | arrows, drag, typed value | What a control draws follows it at once: the Clipper's threshold lines move with every nudge or drag step. The backend render of a changed parameter waits until the value has held still, so a drag or a run of nudges sends none while it goes on and one render after it. Adding, removing, reordering or bypassing a module renders at once. |
| P18 | Edit tab, at least one module in the chain | the All modules switch under Add module; B (S27) | One switch bypasses every module at once; the trim and the Output fader still apply. Each module keeps its own switch, which can still be changed, and the modules come back as they were when the chain is on again. While bypassed, every row greys out whole (its switch still works) and every card body fades; a module off by itself stays struck through, the module view shows each module as bypassed and the Edit tab's dot is off. It is an edit like a module's switch: undone with Ctrl+Z, and what plays is what is saved, exported and used by Loop, Variations and Split; the output dialog lists "All modules bypassed" instead of the modules. The switch shows only while the chain has a module. |
| P19 | Edit tab, a card of a module with presets (Compressor, Gate, De-esser, EQ) | Presets in the card header | The menu lists the module's presets; a pick sets every parameter at once (one undo step) and leaves the on/off switch alone. While the settings equal a preset the trigger shows its name (and the menu marks it); after any change it reads "Presets". Modules without presets have no menu. |
