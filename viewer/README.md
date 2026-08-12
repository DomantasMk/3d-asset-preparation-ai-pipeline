# viewer — look at what the pipeline just wrote

```powershell
python viewer/serve.py            # http://127.0.0.1:8765, opens a browser
python viewer/serve.py --work some/other/dir --port 9000 --no-browser
python viewer/serve.py --allow-run                # ...and drive stages 1-3 from the page
```

Everything in `work/` shows up in the sidebar: GLBs render, PNG contact sheets display, `.txt`
reports open as text. Pick a model and its clips appear as buttons — play, pause, scrub, or
drop to 0.1x speed.

**Preview only, unless you ask otherwise.** Without `--allow-run` there is no POST handler at
all and nothing here writes a file. If something looks wrong, the fix belongs in `pipeline/`,
not in a viewer control.

## Why it is built this way

**No build step, no `npm install`, no dependencies.** `serve.py` is standard library, like the
rest of the pipeline's Python. The one third-party file is `model-viewer.min.js` — vendored,
not pulled from a CDN, because "fully local" is the repo's claim and a CDN tag would quietly
break it offline.

**The server parses the GLBs, the page just draws them.** `serve.py` imports `glb_inspect`
from `pipeline/` rather than re-implementing the glTF read, so the triangle count in the panel
and the triangle count in the gate come from the same function and cannot drift apart. The
panel is `glb_inspect --tree` with a render attached.

**The frame counter is the point.** Clips are read at the fps in the header (30 by default,
which is what `bl_author_anims.py` writes), so the readout is in the same frame numbers as
`blade_speed.py`. When that gate says impact is on frame 10, you can park on frame 10 and see
what it saw. The scrub is the visual half of a numeric gate — it does not replace it.

## `--allow-run` — the stages that are already just commands

Passed, the sidebar grows a run panel: name a character, upload a reference image, and step
it through **prep → generate → decimate → rig → normalize**. One button per stage, one job at
a time, with the log streaming underneath.

| Stage | Writes | Roughly |
|---|---|---|
| Prep image | `<name>_prepped.png` | seconds |
| Generate mesh | `<name>_textured.glb` | ~2 min on the GPU |
| Decimate | `<name>_mesh.glb` | a Blender pass |
| Rig | `<name>_rigged.glb` | ~2 min, 7–11 GB VRAM |
| Normalize rig | `<name>_normalized.glb` | seconds |

**Why here and not in a script.** Stages 2 and 3 are already single commands and Stage 3
asserts its own correctness. Stage 1 is a command plus two gates that no numeric check can
stand in for — *is the prepped image a clean, centred T-pose*, and *did the voxel remesh weld
the arms to the torso* — and both cost a full regeneration to discover late. So after every
run the page selects the file that was just written and prints, in amber, what to look for in
it. The person is the gate; this just puts them next to the evidence.

**Nothing chains.** `prep` does not call `generate`. That is the same decision, enforced.

**Stage 4 is not here and is not coming.** Authoring clips means writing pose maths in
`pipeline/clips_<name>.py`. It is not a command with arguments and does not become one by
growing a button.

### What it is, plainly

`--allow-run` is local code execution behind a localhost port, on purpose. It is off by
default. The exposure is deliberately narrow: uploads are capped at 32 MB and accepted only as
PNG/JPEG/WebP, every filename derives from a character name matched against
`^[a-z0-9][a-z0-9_-]{0,39}$` rather than from anything the client sends, numeric parameters are
range-checked before they reach argv, argv is always a list and never a shell string, and the
server still binds `127.0.0.1` only. A stage whose input file does not exist is rejected at
submit rather than queued — SkinTokens spends 44 seconds loading its models before noticing a
missing file, and the queue is single-file.

One job at a time is not a simplification either: Hunyuan3D's paint model wants the full 16 GB
and SkinTokens wants 7–11, so two at once is an out-of-memory error rather than a slow run.

## Reading the checks

The chips along the top of the panel are the same assertions `glb_inspect --require` makes:

| Chip | Meaning |
|---|---|
| `skin` / `joints+weights` | red means the mesh cannot deform — the rig did not survive export |
| `COLOR_0` | red means **the model will render pure white**; albedo lives in vertex colours here |
| `no UVs (expected)` | grey, informational. This pipeline deletes UVs on purpose |
| `N clips` | how many animations came through |

`extra nodes` under the rig is where `WeaponSocket` shows up. If it is missing, the socket did
not export.

## Things that are not bugs

- **`run` looks like a treadmill.** Every clip is in-place by design; translation belongs to
  the consuming game's movement code.
- **One-shot clips loop.** `attack`, `roll` and `jump` replay rather than holding the last
  pose. For review that is usually what you want.
- **Clip switching does not crossfade.** `animation-crossfade-duration` is 0 on purpose — a
  blend means the first frames of a clip are not really that clip.

## Limits

`<model-viewer>` draws the model, not the rig. There is no skeleton overlay and no axes gizmo
on the weapon socket, so a socket whose *rotation* is wrong looks fine here — that is what
`glb_fix_socket.py` and `blade_speed.py` are for. Adding those overlays means dropping from
`<model-viewer>` to three.js directly, which is a bigger viewer than this one is trying to be.

Vendored: [`@google/model-viewer`](https://github.com/google/model-viewer) 4.3.1, Apache-2.0.
