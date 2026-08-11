# viewer — look at what the pipeline just wrote

```powershell
python viewer/serve.py            # http://127.0.0.1:8765, opens a browser
python viewer/serve.py --work some/other/dir --port 9000 --no-browser
```

Everything in `work/` shows up in the sidebar: GLBs render, PNG contact sheets display, `.txt`
reports open as text. Pick a model and its clips appear as buttons — play, pause, scrub, or
drop to 0.1x speed.

**Preview only.** Nothing here writes a file. If something looks wrong, the fix belongs in
`pipeline/`, not in a viewer control.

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
