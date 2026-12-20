# Rooms web: design notes (v6)

The pages are used once, often for the first time, on a laptop or a phone, often standing in a room with other people,
sometimes on a projector. They handle private answers. So the look is calm, precise and plain: paper and ink, one
accent colour, no decoration that does not carry meaning. Everything lives in `styles.css`; there is no build step,
no framework and nothing loaded from outside (no fonts, no images, no icons from a library).

## Colours

One set of tokens in `:root`, a second set under `@media (prefers-color-scheme: dark)`. Pages never name a colour
directly; they use the tokens.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | `#f6f5f1` | `#111315` | page background: warm paper, not pure white (less glare on a projector) |
| `--surface` | `#ffffff` | `#191c1f` | cards, inputs, the header |
| `--surface-2` | `#efeee9` | `#212529` | quiet fills: the mediator's questions, code, info lines |
| `--ink` | `#17191c` | `#ecebe6` | text |
| `--ink-2` | `#4a4f57` | `#a8adb3` | secondary text (7.6:1 light, 8.2:1 dark, on the background) |
| `--line` / `--line-strong` | `#dcdad2` / `#a9a69b` | `#2d3237` / `#4c535a` | borders: quiet / input and control edges |
| `--accent` | `#0e5e56` | `#5cc2b4` | the one accent: deep sea green, the colour of a seal; links, primary buttons, the current stage |
| `--accent-soft` | `#e3efec` | `#15302c` | the chosen option, the "next steps" block |
| `--ok`, `--warn`, `--err` (+ `-bg`) | green, amber, red | lighter tints | status lines and pills only |
| `--focus` | `#b45309` | `#f59e0b` | the focus ring, on every control |

Why: a single, muted accent reads as trustworthy and does not compete with the room code. Green-teal is neither the
blue of a generic app nor the purple of a generic "AI" page. State colours appear only where a state is meant. The
QR code always sits on white (`--qr-bg`), also in dark mode, because phone cameras need the contrast.

All text pairs meet WCAG AA; body text and buttons meet AAA in both schemes.

## Type

System fonts only (`system-ui` stack). The stylesheet may not use `@font-face` (a test pins this), and a shipped font
would add weight on bad wifi. Two more stacks have a job each:

- `--font-doc` (Iowan Old Style, Charter, Cambria, Georgia): the result. A result is a document to read, and a
  serif face makes it look like one, set apart from the controls around it.
- `--font-mono`: the room code, the join link, the build brief and commands. Only data and code, never decoration.

Scale (root 16 to 20 px, grows slightly with the viewport so a projector stays readable):
`--t-xs` 0.8125, `--t-sm` 0.9, `--t-md` 1, `--t-lg` 1.1875, `--t-xl` 1.3 to 1.6, `--t-2xl` 1.75 to 2.6 rem.
The room code has its own size: it follows the width of its column (`16.5cqi`, pinned by a test) so it is never cut.
Headings use weight 650 to 700 and slight negative tracking (never below -0.02em); there are no uppercase labels.

## Spacing and shape

A 4 px step: `--s1` 0.25 to `--s8` 4 rem. Tight inside a group, generous between groups, more space above a heading
than below it. Cards have a 12 px radius, controls 8 px, pills are only for small status chips and the stage track.
Elevation is declared once: cards have a 1 px border; only the invite card (code and QR) also has a soft shadow,
because it is the one thing the host shows to others.

## Components

- **Buttons**: `.btn-primary` (filled accent, one per area), `.btn-secondary` (outlined accent), `.btn-small` (quiet
  outline). `.btn-large` for the two moments that matter: "Create the room" and "Start the room". Height at least
  44 px. After a copy the button turns green and says "Copied" for two seconds; a live region says it too.
- **Status line** (`.status-line` + `.status-ok|info|warn|error`): a tinted box with a dot in the state colour.
  The words carry the meaning; the dot only helps scanning. The dot breathes only while something is under way
  (loading, the mediator at work) and never under reduced motion.
- **Stage track** (`#stage-track`): People join, Interview, Result. The current stage has `aria-current="step"`.
- **Choice cards** (`.choice`): radio and checkbox rows with a title and one line of explanation.
- **Options box** (`details.more`): the advanced choices (mode, next steps, size, passphrase), closed by default,
  with its contents named in the summary. It opens by itself when a field inside it has an error.
- **Result document** (`.doc`, drawn by `CBR.ui.renderDoc` from `CBR.core.parseResultText`): paragraphs, headings,
  lists; "Your next steps" in a tinted block; a `build-brief` fence in a framed code block with its own copy button.
  Every piece is a text node; nothing from the server is parsed as HTML.
- **Conversation** (`.round`, `.qa`): "The mediator asked" on a filled surface, "Your agent answered" on an outlined
  one, side by side from 860 px, stacked below. "I don't know" and "not answered yet" are shown calmly, in italics in
  a dashed box, not as errors.
- **Empty states** (`.empty`): dashed box with centred muted text.

## Layout per page

- **index.html, create**: two columns from 960 px. Left: the title and three short steps that explain the room in
  ten seconds. Right: one card with the form in the order of a decision: the room (title, goal), the kind of room,
  your name, then the options box, then the button with a line that says what comes next.
- **index.html, host**: the room title and the stage track at the top, then the status line in words. Then the
  invite card: the large code with "Copy the code", the join link with "Copy the link", and the QR code of the join
  page. Below, two columns: the room status (count, names, mediator, progress, answers per round as counts, then the
  Start button set apart by a rule) and "take part yourself". The result follows as a document. When the server
  cannot be reached, a "Reload the page" button appears under the status line.
- **my.html**: the title, the room, one line in bold on who can open this page (only the holder of this exact link),
  the status, a live line ("updates by itself every 10 seconds, last checked at ...") with Refresh, then the rounds.
- **join.html, connect.html**: markup unchanged; they take the new tokens and components from the stylesheet.
- **Honest limits**: on every page, at the end, as a quiet two-column list in small type. Not collapsed: the owner
  wanted them on every page, and the shortlist note inside must stay visible when it applies.

## Accessibility

Visible focus ring on every control (3 px, its own colour). Labels on every input. Touch targets at least 44 px.
Works at 360 px and at 200 percent zoom (single column below 720 to 960 px; long links and codes wrap or scale).
Motion only inside `prefers-reduced-motion: no-preference`. Light and dark follow the system setting.
