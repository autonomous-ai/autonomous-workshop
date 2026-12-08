---
name: brainstorm-concepts
description: Brainstorm how a toy or product could look in quick Concept Rounds of generated Concept Images, shown side by side for the human to pick from and react to, round after round, until they mark one chosen. Use when the human wants shape or style ideas, a new look for an existing product, or concepts redrawn in another concept's style, before any Design Contract exists.
---

# Brainstorm concepts

A Concept Round is a batch of Concept Images (both terms are in `CONTEXT.md`)
for the human to look at and react to. Their reaction shapes the next round.
The human picks by picture, so pictures are the only thing you ask them to
judge. The skill ends when they mark a concept chosen. It decides no
dimension, writes no contract and hands nothing off.

## When to use, in Tam's words
Tam asks for concept images before anything is built:
- "Tìm concept khác" ("find other concepts"), 10-17
- "Làm concept thôi chưa build gì hết" ("just make concepts, don't build anything yet"), 10-31
- "bạn dựng concept đi, based trên topic nào wow, dễ sell, ấn tượng ngay từ lần đầu nhìn thấy" ("set up concepts on a topic that wows, sells easily and impresses at first sight"), 11-09
- "Làm concept đồ chơi cối xoay gió kiểu lắp ghép nhìn độc lạ đi" ("make concepts for an unusual-looking windmill assembly toy"), 11-28

Often he sends a MakerWorld, Etsy or YouTube link and a style word ("độc lạ" unusual, "cute", "wow", "dễ sell" sells easily).
Not for: a new toy *from a trend*, which goes to `brainstorm-trend`. Not for building the chosen concept, which goes to `t3d` (see Corrections).

## Why each step exists
| Step | Why |
|---|---|
| Setup: read the facts yourself | Tam's time goes to decisions, not to facts I can look up. |
| Constraints and the Rejections log | Without them, a rejected element comes back in the next round. |
| Novelty check before planning | Ideas that already exist cost a round and Tam's trust (round N1, the KiwiCo claw). |
| Plan: a shared block plus one line per concept | Every image then honours the same constraints, and each concept stays distinct. |
| Generate in parallel | A round is judged side by side, so all the images must be ready together. |
| Check every image | The model drifts on counts and solids. A bad picture misleads the pick. |
| Page and standalone copy | Tam picks from the picture on his phone, so the page must open anywhere. |
| Notes | The next round is briefed by this round's reaction. |
| Stop at the pick | Tam picks the concept. A build launched on my own pick was rejected (11-23). |

## Setup, once per subject

1. **Facts are your job.** Read what exists about the subject yourself: its
   product page, its folder under `toys-spec/` and auto-memory. Ask the human
   only for decisions, such as which product they mean.
2. Work in `toys-spec/<subject>/`. Write the **constraints** every image must
   honour at the top of `NOTES.md`. They come from the subject's job (for
   example, a phone taps it, so it needs a solid tap area of at least 28 mm),
   its size and its weight. Under them, start an empty **Rejections** log.

Done when: `NOTES.md` states the subject, its job and its constraints, and
has a Rejections log.

## A Concept Round

1. **Plan.** Make 6–8 concepts unless the human names a count or a split
   ("6 tech, 6 not"). Every concept is a distinct idea. Give the round a
   letter prefix not used before (`K1`, `R1`, `C1`…) so every concept keeps
   a unique name. Write one shared prompt block and one line per concept:
   - The **shared block** carries the constraints and a studio shot: one
     standalone object fully inside the frame with margin, a plain surface,
     soft daylight, a three-quarter view from above, and no text or other
     objects. It also carries an explicit exclusion for everything the human
     has rejected, from the Rejections log in `NOTES.md`.
   - The shared block also limits **plastic to the stocked filaments**: list
     the colours in `src/workshop/wish/catalogues/filaments.json` by name and
     say that every plastic surface is one flat colour from that list
     (ADR 0092). Paper areas - pictures, book covers and spines, wallpaper,
     skies, notices - may use any colour, because they are printed.
   - The **concept line** names the idea, its form, its colours and the
     detail that makes it this concept. Each plastic colour it names is one
     from the list.
2. **Redraw from images** when the human asks for one concept in another's
   style, or sends a picture. Attach images with `--ref`, the concept to keep
   first and the style to copy second, and say so in the prompt ("the first
   image is the concept to keep…"). Save every image the human pasted into
   `concepts/round<N>/inputs/`. Only the human's images and your own Concept
   Images are ever attached; an image found on the web is looked at only.
3. **Generate** every concept in parallel, each with its own prompt file:
   ```
   uv run --no-project --with pillow python \
     .claude/skills/brainstorm-trend/scripts/generate_image.py \
     --prompt-file <prompt.txt> --out toys-spec/<subject>/concepts/round<N>/<id>_<slug>.png \
     --env <.env> [--ref <concept> --ref <style>]
   ```
   The `.env` holds `OPENROUTER_API_KEY` and `OPENROUTER_IMAGE_MODEL`. A
   worktree has none, so point `--env` at the main checkout's `.env`. Never
   print the key. Read the printed path, because the suffix follows the
   decoded format.
4. **Check every image** against its concept line: put them all on one contact
   sheet and look. If an image misses the point of its concept (the wrong count
   or layout, a hollow tap area, a banned element), regenerate it once. Then
   take the image as it stands and write its flaw into its caption and
   `NOTES.md`.
5. **Page.** `toys-spec/<subject>/CONCEPTS.html` is one page in Vietnamese,
   with the newest round on top and earlier rounds below it. Each concept is
   one card: its picture, its id and name, an approximate size, one line on the
   idea, any flaw, and a **Đã chọn** badge on chosen concepts. Publish it with
   the Artifact tool, and republish the same file path so the link stays the
   same. If the artifact was deleted, ask before publishing a new link.
   If the Artifact tool is off, skip the publish; the standalone copy below still
   happens.
6. **Standalone copy, every time the page changes, unasked.** The human opens
   pages from the main checkout, where the artifact's relative image paths may
   not resolve. Write a copy with every image inlined next to the page:
   ```
   uv run --no-project --with pillow python \
     .claude/skills/brainstorm-concepts/scripts/embed_page.py \
     toys-spec/<subject>/CONCEPTS.html toys-spec/<subject>/CONCEPTS-standalone.html
   ```
   Do not commit or push it; run `tools/sync-to-main.sh` so it reaches the
   main checkout now. In the report, give its absolute path in the main
   checkout, never a relative path.
7. **Notes.** Append a round section to `NOTES.md`:
   - the human's ask, in their words;
   - each concept id with its idea;
   - the source of every image (text only, or which `--ref` inputs);
   - every flaw.
8. **Do not commit the round's sources.** New files under `toys-spec/` are
   gitignored; `tools/sync-to-main.sh` (the project's Stop hook) copies them
   into the main checkout. Only files Git already tracks are committed and
   pushed.
9. **Report** in the human's language, briefly: a table of id, name and idea,
   then the flaws, two or three picks with a one-line reason each, and one
   question.

Done when: every planned image exists and was checked, every flaw is written
down, and the page and `NOTES.md` reflect the round.

## Between rounds

The human's reaction is the brief for the next round. Before planning it,
write any **rejection** into the Rejections log in `NOTES.md` with its reason
("too childish", "a snowflake key is someone else's idea"). Every later
round's shared block excludes it. Then run the round again.

## Riding a trend without its IP

When the human wants concepts that ride a film, book or game trend, the
scene stays generic and the source shows only through **Hidden References**:
small props a fan decodes and nobody else needs.

- **IP stays out.** Write no names, inscriptions or crests, and none of the
  source's signature colours, characters or one-of-a-kind objects. List them
  as exclusions in the shared block and in the `NOTES.md` constraints.
- **Every Hidden Reference passes two tests:**
  1. *Same place*: it comes from a moment in the source that happens in this
     very room or activity. A prop borrowed from another scene fails, however
     famous.
  2. *Staged as the moment*: it is shown mid-story (thrown, dropped, caught,
     spilled, half-done), not set on a shelf. A loose prop reads as
     decoration.
- **Name the moment.** The concept line names the source moment it stages.
  Each card adds a "Reference kín" line saying which moment it is, so a human
  who does not know the source can still judge whether the room points at it.

## When the human picks

Mark each chosen concept: a **Đã chọn** badge on its card and a dated line in
`NOTES.md` with any changes the human asked for. Republish the page, refresh
the standalone copy (step 6), and stop. Brainstorming continues only if the human asks for more.

The chosen Concept Image goes on to `design-a-toy` Stage 1, which owns two
steps that start there: it redraws the chosen Concept Image from three
sides, and it shows the human true-size ways to make each fine detail that
may not print or read at the print minimums (solid at the minimum, on a
Print Sheet, enlarged, left out) for the human to pick. If the human starts
on either here, follow that stage.

## Prompt gotchas

These are what the image model gets wrong, and how to steer it:

- **Rejected elements return** unless the shared block excludes them by name
  (a keyring, a face, snowflakes).
- **Exact counts and layouts drift** (rows of glyphs, the number of teeth).
  Use a straight-on top-down view, state each count ("row 2 has exactly 2"),
  and give the first draft as a `--ref` for a redraw.
- **Flat areas get drawn hollow or domed.** Say "solid" and "flat" for the
  area that must stay so.
- **Tilted slabs get drawn standing near upright.** Give the height the back
  edge rises, not just an angle.

## Check before you send the round
Each check catches a mistake Tam has already flagged. Answer each one yes, or fix it first:
1. **Original?** Each idea was searched on MakerWorld, Printables, KiwiCo, Etsy and Amazon (`t3d.novelty` plus web search, with short 1–3 word queries). The closest match goes into the message. (Why: 3 of 8 in round N1 already existed.)
2. **Useful?** Each concept has an everyday job, a theme and a one-line story, and the picture shows the item in use. (Why: Tam wants Bridge Dock-style products, not display pieces.)
3. **Not slop?** None of them is on the /root/taste.md slop list. Each passes the themed-skin test: remove the theme, and a common product must not be left.
4. **Right method?** The images came from the media gateway (`/root/docs/gen.sh image`) or a three.js page, never the OpenRouter script. The page is under /root/shared-reports/<slug>/.
5. **Looked at?** Every picture was opened and checked against its concept line, and each flaw is written on its card.

## Corrections (dated, newest first; Tam's words)
- 2026-11-29 windmill WC: "cối xay gió làm dễ thương kiểu này nè. concept lại đi dùng AI gen cho đẹp" ("make the windmill cute like this; redo the concepts with AI gen so they look nice"). When Tam sends a mood reference, generate AI images in that style. This overrides the three.js default for that subject.
- 2026-11-28 windmill W: "concept nhìn xấu quá. không có gì hấp dẫn" ("the concepts look really ugly, nothing attractive"). Historical replicas, thin sticks, and an item bolted on all fail. Use chunky, round, saturated forms with one surprise motion each.
- 2026-11-25: "remeber when i want to create concept you need to seach on amazon to confirm the idea is difference, no where selling it" ("remember: before a concept, search Amazon to confirm nobody sells the idea"). Amazon is part of the check.
- 2026-11-23: "Ai kêu bạn build cad cho piano valet vậy?" ("who told you to build CAD for the piano valet?"). The round ends at Tam's pick. Never pick a concept and launch its build yourself.
- 2026-11-22 round FM: "dễ bị sụp" ("it collapses easily"). On floating or tensegrity concepts, the item sits in the rigid base and never on the floating piece.
- 2026-11-22: "Bạn dùng html, JavaScript vẽ concept đi gen AI image nhìn xấu và không đúng" ("draw the concepts in HTML/JS; the AI images look ugly and wrong"). Draw the concepts as smooth three.js meshes (template /root/shared-reports/trend-concepts/tc.js). Voxel renders were "chán" ("boring"). Vary the category within a round.
- 2026-11-22: "độc lạ, có chủ đề, story, lại kết hợp sử dụng được" ("unusual, themed, with a story, and also usable"). Every concept gets a real job.
- 2026-11-18: "KiwiCo đang bán rồi thì mình làm giống họ để làm gì?" ("KiwiCo already sells it, so why copy them?"). Check against the market, not only our own catalogue.
- 2026-11-09: "lồng nhiều chi tiết vào in sẽ khó hơn và tốn nhựa" ("packing in lots of detail makes it harder to print and uses more plastic"). Detail must do work.
- 2026-11-02: "Tại sao concept lạ vậy? Không làm kiểu… đặc biệt dễ bán?" ("why are the concepts so strange? why not something special that sells easily?"). Sellable is the goal; strange is not.
- 2026-10-18: "làm lại concept cho đúng với sản phẩm đang có" ("redo the concepts so they match the existing product"). Add-on concepts match the product they extend.
- 2026-10-17: "Mấy cái này có tồn tại chưa?" ("do these already exist?"). Run the novelty check before generating anything.

**Note:** the Generate step's OpenRouter script and the Artifact publish in step 5 are superseded on this VM by correction 4 above. Keep them for other hosts.
