# 3d-asset-preparation-ai-pipeline

A **fully local** pipeline that turns a reference image into a rigged, animated GLB you can
drop into a game engine — no cloud service, no Adobe account, nothing leaving the machine,
every stage drivable headlessly from a script. There is a browser UI that previews the output
and can optionally drive stages 1–3, but it serves from `127.0.0.1`, it is off by default, and
nothing in the chain depends on it.

```
  reference image                                                    animated GLB
        │                                                                  ▲
        ▼                                                                  │
   ┌─────────┐    ┌──────────┐    ┌───────────┐    ┌──────────┐            │
   │ 1 mesh  │───▶│  2 rig   │───▶│3 normalize│───▶│ 4 clips  │────────────┘
   │Hunyuan3D│    │SkinTokens│    │  Blender  │    │ Blender  │
   └─────────┘    └──────────┘    └───────────┘    └──────────┘
     T-pose         skeleton +     humanoid bone     in-place
      mesh          skin weights   names, rolls,     keyframed
                                   facing, socket    animations
```

Every stage writes a **new** file rather than editing in place, so the chain can be re-entered
anywhere: retime a clip without re-rigging, move a weapon socket without regenerating the mesh.

## What it produces

A single GLB carrying the mesh, its skeleton, its skin weights, a bone-parented weapon socket,
and one Action per animation clip — plus a short report of the numbers each stage was gated on.
Nothing engine-specific: the consuming project owns import settings, the animation graph and
scene wiring. That boundary is deliberate and is documented in `CLAUDE.md`.

## Requirements

| | |
|---|---|
| **Blender** | 5.x, headless (`-b`). Stages 3 and 4, and the contact sheet. |
| **[Hunyuan3D-2](https://github.com/Tencent/Hunyuan3D-2)** | Stage 1, image → mesh. Its own venv; needs a CUDA GPU. |
| **[SkinTokens](https://github.com/VAST-AI-Research)** | Stage 2, mesh → rig. Its own venv; 7–11 GB VRAM. |
| **Python 3** | The GLB tools and the preview server. **Standard library only — nothing to `pip install`.** |
| **A browser** | Optional, for `viewer/`. No build step, no `npm`; the one JS dependency is vendored. |

The scripts in `pipeline/` take every path as an argument and read tool locations from
environment variables, so the repo itself is machine-agnostic. Point `BLENDER_BIN`,
`HUNYUAN3D_PY` and `SKINTOKENS_PY` at your install; with Claude Code they come from
`.claude/settings.local.json`, which is gitignored.

## Running it

```powershell
# 1  image -> T-pose mesh          (wraps Hunyuan3D-2; look at the output of each step)
python pipeline/gen_mesh.py prep     ref.png work/<name>_prepped.png
python pipeline/gen_mesh.py generate work/<name>_prepped.png work/<name>_textured.glb
python pipeline/gen_mesh.py decimate work/<name>_textured.glb work/<name>_mesh.glb --tris 7000 --height 1.8

# 2  mesh  -> rig                  (SkinTokens, from its own install root)
#    python demo.py --input work/<name>_mesh.glb --output work/<name>_rigged.glb --use_transfer --use_postprocess

# 3  normalize the rig: humanoid bone names, +Y facing, flexion rolls, weapon socket
blender -b -P pipeline/bl_normalize_rig.py -- work/<name>_rigged.glb work/<name>_normalized.glb

# 4  author the clips; the third argument selects pipeline/clips_<name>.py
blender -b -P pipeline/bl_author_anims.py -- work/<name>_normalized.glb work/<name>_animated.glb <name>
```

Gates, in the order they are worth running:

```powershell
python  pipeline/glb_inspect.py  work/<name>_animated.glb --require skin,color,joints --tree
python  pipeline/blade_speed.py  work/<name>_animated.glb --clip attack --impact <frame> --gates
blender -b -P pipeline/bl_anim_contact_sheet.py -- work/<name>_animated.glb work/sheet.png 5 150 190
```

Every gate exits non-zero on failure. That is the design: a pose report will happily describe a
swing that reads as floaty, so `blade_speed.py` runs forward kinematics over the *exported*
file and asserts that impact lands on the blade's speed peak.

## Previewing the result

```powershell
python viewer/serve.py     # http://127.0.0.1:8765
```

A local web preview of everything in `work/` — models render with their clips as buttons, PNG
contact sheets and `.txt` reports open alongside them. Scrub a clip frame by frame at the same
frame numbers `blade_speed.py` reports, so you can park on the frame a gate is talking about
and look at it.

Because it lists the whole directory rather than one file, it previews **every stage**, not
just the last one — which is the payoff for keeping the intermediates around. The sidebar
orders them along the chain, so a rig that broke somewhere can be walked forward until it does.

Read-only by default: without `--allow-run` there is no POST handler at all and nothing in
`viewer/` writes a file. `serve.py` is standard library and reuses `glb_inspect` from
`pipeline/`, so the panel and the gates report the same numbers. See `viewer/README.md`.

## Driving stages 1–3 from the browser

```powershell
python viewer/serve.py --allow-run
```

The sidebar grows a run panel: name a character, upload a reference image, and step it through
**prep → generate → decimate → rig → normalize**, one job at a time with the log streaming
underneath. Stages 2 and 3 are single commands already; the reason to put them in a page is
Stage 1, which is a command plus two gates that no numeric check can stand in for — *is the
prepped image a clean, centred T-pose*, and *did the voxel remesh weld the arms to the torso*.
Both are someone looking, and both cost a full regeneration to discover late, so nothing chains
and after every run the page selects the file just written and prints what to look for in it.

Stage 4 is deliberately absent. Authoring clips means writing pose maths in
`pipeline/clips_<name>.py`; it is not a command with arguments and does not become one by
growing a button.

`--allow-run` is local code execution behind a localhost port, on purpose. Uploads are capped
and type-checked, filenames derive from a validated character name rather than from the client,
numeric parameters are range-checked before reaching argv, and argv is always a list — never a
shell string.

## Authoring a new character

Copy `pipeline/clips_knight.py` to `clips_<name>.py` and edit it — the stance, the clip poses,
the easing and the clip registry. The driver and `pose_ops.py` are generic and stay untouched;
`pose_ops.py` documents the pose vocabulary the specs are written in (world axes, `twist` /
`bend`, layering, mirroring, per-key easing).

Motion is written **directly onto the rig that will play it**, so there is no retargeting step
at all — no BoneMap, no mocap library, no retarget addon. All clips are in-place; translation
belongs to the game's movement code.

## With Claude Code

`.claude/` carries a skill that orchestrates a full run and two subagents that absorb its two
long iteration loops (generate-and-look, tune-run-read). Start a session in the repo root and
ask for the character you want; `CLAUDE.md` is the entry point.

## Provenance

Split out of [Knight-godot-prototype](https://github.com/DomantasMk/Knight-godot-prototype),
where the whole pipeline was originally built and proven on that game's player character. The
knight remains the worked example throughout; the game keeps the finished models and clips.
