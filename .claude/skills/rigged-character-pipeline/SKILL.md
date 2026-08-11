---
name: rigged-character-pipeline
description: Use when taking a character from nothing to a rigged, animated GLB — generating or rigging a humanoid mesh, predicting a skeleton, normalizing bone names and rolls, authoring in-place animation clips in Blender, and handing the result to a game. Covers the four local stages, what to delegate, and the traps each stage hides. Triggers on "rig this model", "animate a character", "new enemy/character asset", "add animations to", "model to rig to animation".
---

# The rigged-character pipeline

Takes a humanoid mesh to a rigged, animated GLB. **Fully local** — no cloud service, no Adobe
account, no browser step, every stage drivable headlessly. Proven once end to end on a knight;
built to be run again.

**You are the orchestrator.** All four stages run in subagents; you brief them, read their
reports, and hand off the result. Read only this file. Do **not** read `stages/mesh-and-rig.md`,
`stages/clips.md` or `stages/traps.md` — those are for the agents, and pulling them in here is
the exact cost this structure exists to avoid.

## Why this is delegated — the measured reason

A full run is **~170 requests**, each adding ~1k tokens to context. Nothing is individually
large; the biggest single tool result ever recorded was 6.4k. But three of the first five
pipeline sessions hit **225k, 243k and 246k** against a 200k limit, and the fixed baseline
(system + tools + CLAUDE.md) is already 38–43k before any work starts.

The grind is the cost: Stage 1's regenerate-and-look loop and Stage 4's tune-run-read loop are
each 40–80 requests of small calls whose *intermediate* detail you never need — only the
verdict. A subagent absorbs the whole loop into its own 200k window and hands back a
twenty-line report. Break-even is about three requests, so every loop below clears it easily.

**Budget check:** you should finish a whole character at **~60–80k**. If you are past 120k as
the orchestrator, you have absorbed work that belonged in an agent — stop and delegate the
rest rather than pushing on.

Two rules that follow, and are not negotiable:

- **Never inline a stage to "just check something quickly."** One quick check is how a 40k
  loop lands in your window. Re-spawn the agent with a narrower brief instead.
- **Never write a HANDOFF.md.** Handoff docs were how earlier runs fought the limit, and they
  cost ~25k of context to produce — more than the delegation they were substituting for. The
  agent reports below *are* the handoff.

## Before you start

Machine-local tool paths come from `.claude/settings.local.json` (gitignored) and are exported
into every session started from the repo root — subagents inherit them:

```powershell
$env:BLENDER_BIN         # headless Blender
$env:HUNYUAN3D_PY        # image->mesh venv interpreter    (see the `hunyuan3d` skill)
$env:SKINTOKENS_PY       # mesh->rig venv interpreter      (see the `skintokens` skill)
```

Install layouts, version pins and their failure modes live in the **user-level** `hunyuan3d`
and `skintokens` skills, not here — this repo stays machine-agnostic.

Intermediates go in **`work/`** (gitignored). Stage 1 is the exception: the Hunyuan3D scripts
are hardcoded to write into their own install tree.

**Decide the clip names and durations before Stage 4 starts.** They become the consuming
game's animation-graph state names and its state durations, so they are the handoff contract.
Renaming afterwards means re-running Stage 4 *and* an edit in four places downstream.

## The four stages

| # | Stage | Tool | Runs in | Gate |
|---|---|---|---|---|
| 1 | image → T-pose mesh | Hunyuan3D-2 | `character-mesh-rig` | look at the preview render |
| 2 | mesh → rig | SkinTokens | `character-mesh-rig` | `glb_inspect.py --tree`, judge the skeleton |
| 3 | normalize the rig | `bl_normalize_rig.py` | `character-mesh-rig` | assertions inside the script |
| 4 | author clips | `bl_author_anims.py` | `character-clip-author` | printed numbers, `blade_speed.py --gates` for anything with a moment of contact, then **one** contact sheet |

Stages 1–2 are gated: each proves the next is worth attempting. Stage 4 is the long pole —
hand-authored keyframes are real work and quality is the limiting factor on the whole chain.

## Delegating: the two briefs

Spawn with `Agent`, `subagent_type` as named. Both write only into `work/`, and only the clip
author edits a tracked file (its character's clip spec).

### `character-mesh-rig` — Stages 1–3

**Give it:** character name (used for every filename); the reference image path, or the brief
to build one; triangle budget (~6–8k for a player-facing character, far less for scenery);
which hand carries a weapon and roughly how it should sit.

**It returns (~20 lines):** the path to `<name>_normalized.glb`; bone count and the humanoid
names assigned; the socket's bone and rest position; the `glb_inspect --require` result; and
any place it had to deviate from the stage doc.

### `character-clip-author` — Stage 4

**Give it:** the path to `<name>_normalized.glb`; the clip names *and durations*; the
character's height and weapon length so it can calibrate the gate numbers; and, if the game
has told you one, the attack hitbox to pass to `blade_speed.py --hitbox`.

**It returns (~25 lines):** the path to `<name>_animated.glb`; the per-clip gate table
(head / toe / blade extremes); the clip names and lengths **in seconds as exported**; which
clips loop; where the attack's impact falls in seconds; and any deviation.

### Reading the report

The report is the whole interface. If it does not answer a question you need for the handoff,
`SendMessage` the same agent — its context is still warm and it still has the numbers. Do
**not** re-derive the answer yourself by opening the intermediates; that is the inlining
mistake in a different costume.

## The handoff — where this repo stops

The deliverable is `work/<name>_animated.glb` plus the facts the consuming project cannot read
off the file:

| Hand over | Why the game needs it |
|---|---|
| the GLB | it is the asset |
| clip names and lengths **in seconds** | glTF stores seconds; they become state names and state durations |
| which clips loop | glTF carries no loop mode at all — the importer has to be told |
| where the attack's impact falls, in seconds | glTF carries no event tracks either |
| the socket's bone and name | the weapon attaches under it |
| character height, triangle count | collision sizing, budget |

**Do not wire it into the game from here.** Import settings, the animation graph, scene
structure and engine-side gates belong to the consuming project and are documented there. The
one thing worth saying out loud in the handoff: `bl_normalize_rig.py` already baked the 180°
Blender→engine turn into the mesh *and* the rest bones, so a correction transform in the scene
will cancel against it and the character will moonwalk.

## Keep every intermediate — re-entry is the normal case

Each stage writes a **new file** rather than editing in place, so the chain can be re-entered
anywhere without redoing what came before. Name them so the stage is obvious:

```
<name>_tpose_lowpoly.glb    Stage 1   in the Hunyuan3D install tree
<name>_rigged.glb           Stage 2   work/
<name>_normalized.glb       Stage 3   work/   <-- re-enter here to retune motion
<name>_animated.glb         Stage 4   work/   <-- the deliverable
```

**Do not delete `work/` when a character ships.** The knight's intermediates were cleaned up
once, which looked like it made every downstream change a full re-run from Stage 1 — i.e. a
different mesh, a different rig, a different knight.

**A shipped character is not stuck, though.** A GLB this pipeline exported *is* a normalized
rig plus clips, so `bl_author_anims.py` takes it as its own input and `strip_animation()` drops
the previous run's Actions on load. Re-authoring the knight from its shipped GLB reproduced all
four original clips with identical report numbers and a glTF diff of exactly one added
animation, which is what makes it safe to trust. This is how `jump` was added.

| What you want | Re-run | Delegate to |
|---|---|---|
| Tune a pose, retime a clip | 4. Input is `_normalized.glb`, or the shipped GLB. | `character-clip-author` |
| **Add a clip** to a character that already shipped | 4, then tell the game — it has four places to update (graph state, loop-mode table, and two gate constant lists) and missing any one fails silently. | `character-clip-author`, then the game |
| Move the weapon socket, fix bone rolls | 3 → 4. Stage 4's poses are expressed in world axes, so they mostly survive a re-normalize — but re-read the printed numbers, do not assume. | `character-mesh-rig`, then `character-clip-author` |
| Re-rig (bad skeleton, re-roll sampling) | 2 → 4. | both |
| Change the mesh at all | 1 → 4. A new mesh means new skin weights means everything downstream. | both |

## Where each half is documented

| Half | Lives in | Why |
|---|---|---|
| Orchestration, budget, delegation, handoff | this file | the only thing the main thread loads |
| Stages 1–3 mechanics | `stages/mesh-and-rig.md` | loaded by `character-mesh-rig` only |
| Stage 4 pose vocabulary and review | `stages/clips.md` | loaded by `character-clip-author` only |
| Blender traps, rough edges | `stages/traps.md` | loaded by both agents |
| Deeper Stage 3/4 mechanics | `pipeline/*.py` docstrings | next to the code they constrain |
| Install layouts, version pins, VRAM | user-level `hunyuan3d` + `skintokens` skills | machine-local, absolute paths |
| Import, scene wiring, engine gates | the consuming project | not this repo's business |

## Stage 4 is three files

| File | Owner | What it holds |
|---|---|---|
| `pipeline/bl_author_anims.py` | machinery | `Pose`, the keyframe writer, the report, the export |
| `pipeline/clips_<name>.py` | **the Stage 4 agent** | one character's stance, poses, easing, `CLIPS` |
| `pipeline/pose_ops.py` | machinery | `layered`, `swap_sides`, easing validation |

The driver takes the spec name as its third argument (`-- <src> <dst> knight`), so a new
character copies an existing spec rather than editing the driver. Proved a no-op when it
landed: re-running over the knight's shipped GLB before and after produced an identical BIN
chunk and identical JSON.

Two things came with it. **Per-key easing** — a clip key may carry a third element, and it
governs the interval *leaving* that key, matching Blender's own semantics. And
**`pipeline/blade_speed.py`**, which runs FK on the weapon socket over the exported GLB and
asserts a swing's shape, because the pose report can only see positions and the knight's first
swing failed on *spacing*: it landed its hit at 42 % of peak blade speed and nothing in the
pipeline could catch it.

Still not taken, and still cheap: having `bl_author_anims.py` itself assert the head/toe/blade
ranges rather than printing them for a human to judge. `blade_speed.py` is the pattern to copy.
