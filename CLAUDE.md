# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this
repository.

## What this is

A **fully local** pipeline that takes a character from a reference image to a rigged, animated
GLB: image → mesh (Hunyuan3D-2) → rig (SkinTokens) → normalize (Blender) → author clips
(Blender). No cloud service, no Adobe account, no browser step; every stage is drivable
headlessly. Proven end to end on a knight, and built to be run again on the next character.

Remote: https://github.com/DomantasMk/3d-asset-preparation-ai-pipeline (branch `main`).

## The boundary — read this before adding anything

**The deliverable is a GLB plus a short report. Nothing in this repo knows what a game
engine is.**

This repo was split out of a Godot game that had grown the whole pipeline inside it. The split
is the point: a game repo should carry finished models and clips, not the machinery that
produced them. So the line is drawn at the export:

| Belongs here | Belongs in the consuming project |
|---|---|
| Mesh generation, rigging, rig normalization | Importing the GLB, its import settings and UID |
| Clip authoring, retiming, pose specs | The animation graph, its state names and transitions |
| Gates that read a **GLB** (`glb_inspect`, `blade_speed`) | Gates that read a **scene** |
| Previewing the GLB (`viewer/`) | Previewing it in the engine |
| "Is the motion right" | "Does the motion drive the game" |

No `res://` paths, no `.tscn`/`.import`/`.gd`, no engine-side assumptions. If a script here
needs to know where a file lands in a game, it is asking the wrong question — pass the path in.

The first consumer is `KnightPrototype`, which is why `clips_knight.py` exists and why the
knight recurs in the docs as the worked example. Its *engine* side lives over there.

## Directory layout

```
pipeline/     the scripts — flat on purpose: bl_author_anims.py puts its own directory on
              sys.path and imports its siblings by name, clip specs included
viewer/       a local web preview of work/ — read-only, stdlib server, vendored JS
.claude/      the skill that orchestrates a run, and the two subagents it delegates to
work/         gitignored — every stage's intermediate GLB and report
local/        gitignored — machine-local notes that name absolute paths
```

| Script | Stage | What it is |
|---|---|---|
| `bl_normalize_rig.py` | 3 | names bones, turns the character to face +Y, rebuilds rolls, adds the weapon socket |
| `bl_author_anims.py` | 4 | the driver — pose maths, keyframe writer, report, export |
| `clips_<name>.py` | 4 | **one character's spec** — stance, poses, easing, clip registry |
| `pose_ops.py` | 4 | the vocabulary the specs are written in |
| `glb_fix_socket.py` | 4 | socket rotation repair; run by the driver as its last act |
| `glb_inspect.py` | gate | did the file survive the last step — skin, colour, joints, tree |
| `blade_speed.py` | gate | a swing's *spacing*: is impact on the speed peak |
| `bl_anim_contact_sheet.py` | gate | the one picture, for what numbers cannot answer |
| `viewer/serve.py` | preview | serves `work/` + a parsed manifest; the page plays the clips |

Stages 1 and 2 have no script here — they are thin wrappers over the two external tools, and
their operating detail lives in the user-level `hunyuan3d` and `skintokens` skills.

## Commands

The external tools are not on `PATH` and their paths are machine-specific, so they live in
`.claude/settings.local.json` (gitignored) rather than in this file — that keeps the repo
machine-agnostic. Claude Code exports them into every session it spawns; set them yourself for
a shell you opened by hand.

| Variable | Tool |
|---|---|
| `BLENDER_BIN` | headless Blender, for `pipeline/bl_*.py` |
| `HUNYUAN3D_DIR` / `HUNYUAN3D_PY` | image→mesh generation (user-level `hunyuan3d` skill) |
| `SKINTOKENS_DIR` / `SKINTOKENS_PY` | mesh→rig auto-rigging (user-level `skintokens` skill) |

**Never move one of these into `.claude/settings.json`** — that file is checked in and shared.

```powershell
# Stage 3 — normalize a predicted rig
& $env:BLENDER_BIN -b -P pipeline/bl_normalize_rig.py -- work/<name>_rigged.glb work/<name>_normalized.glb

# Stage 4 — author the clips (third arg picks clips_<name>.py)
& $env:BLENDER_BIN -b -P pipeline/bl_author_anims.py -- work/<name>_normalized.glb work/<name>_animated.glb <name>

# Gates
python pipeline/glb_inspect.py work/<name>_animated.glb --require skin,color,joints --tree
python pipeline/blade_speed.py work/<name>_animated.glb --clip attack --impact <frame> --gates
& $env:BLENDER_BIN -b -P pipeline/bl_anim_contact_sheet.py -- work/<name>_animated.glb work/sheet.png 5 150 190

# Preview everything in work/ in a browser (read-only; stdlib, nothing to install)
python viewer/serve.py
```

The contact sheet is still the right tool *inside a session* — it answers "do these poses read"
in one image, where driving the viewer costs a screenshot per look. `viewer/` is for the human
at the keyboard, not for the agent.

Blender and the GPU stages are slow. Run them with a generous timeout rather than letting a
call time out and re-running — a re-run costs the whole stage again.

## How a run goes

**Invoke the `rigged-character-pipeline` skill.** It carries the stages, the gates, the two
subagent briefs and the context budget, and several steps in it fail silently. Do not
reconstruct the commands from memory.

The short version: Stages 1–3 run in the `character-mesh-rig` subagent, Stage 4 in
`character-clip-author`, and the main thread orchestrates. That is not a style preference — a
full run is ~170 requests, and three of the first five attempts hit 225–246k against a 200k
limit before the work was split out.

## Conventions

- **Each stage writes a new file; nothing is edited in place.** That is what lets the chain be
  re-entered at any stage. Name intermediates `<name>_<stage>.glb` in `work/`, and **keep them
  when a character ships** — deleting them turns the next small change into a full re-run.
- **No number about one character goes in the driver.** `bl_author_anims.py` and `pose_ops.py`
  are generic; a new character copies an existing `clips_<name>.py`.
- **Gates are numeric, and they assert.** A script that prints for a human to judge is a script
  that will be believed when it is wrong; `blade_speed.py` is the pattern to copy.
- **Keep printed strings ASCII.** The Windows console is cp1252 and mangles em-dashes.
- **Never pipe pip through `tail`/`head`** — the shell reports the pipe's exit status, so a
  failed install reads as success.
