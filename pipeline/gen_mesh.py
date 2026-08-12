"""Stage 1 with arguments: reference image -> low-poly, vertex-coloured GLB.

    python pipeline/gen_mesh.py prep     <src-image> <dst.png>   [--crop x,y,w,h]
    python pipeline/gen_mesh.py generate <prepped.png> <dst.glb> [--shape-only]
    python pipeline/gen_mesh.py decimate <textured.glb> <dst.glb> --tris N --height M

Hunyuan3D-2's own scripts are single-asset files with their paths as module-level
constants: `gen_shape.py` names the reference tree, `gen_textured_tpose.py` names the
knight. Running one unedited overwrites somebody else's output, and none of them can be
driven by a caller at all. This wraps the same three steps behind arguments, so Stage 1
can be re-run for a new character - or from `viewer/serve.py --allow-run` - without
editing anything in the install tree.

**A thin wrapper, deliberately.** The generation itself, the pins that must not drift and
the failure modes stay in the user-level `hunyuan3d` skill; this file only knows how to
call them. The one piece of real logic here is `prep`, which is `prep_input.py`'s
crop -> rembg -> bbox -> square-pad with the constants promoted to flags.

The GPU steps need the Hunyuan3D venv, which is not the interpreter this file is normally
run with. Rather than making the caller know that, each of those steps re-runs *this same
file* under `$HUNYUAN3D_PY` and picks up where it left off. `torch`, `PIL` and `hy3dgen`
are therefore imported inside the step functions, never at module level - so `decimate`,
which only shells Blender, runs fine under any interpreter.

**There is no `all` subcommand, on purpose.** Stage 1's two gates - look at the prepped
image, look at the decimated mesh - are the whole reason the stage is cheap to get right
and expensive to get wrong. A fused armpit is unriggable and costs a full regeneration to
discover at Stage 2, so the steps stay separate and something has to look in between.
"""
import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def need(name):
    """Machine-local tool paths come from .claude/settings.local.json - see CLAUDE.md."""
    value = os.environ.get(name)
    if not value:
        sys.exit("[gen_mesh] %s is not set. Claude Code exports it from "
                 ".claude/settings.local.json; set it by hand in a shell you opened "
                 "yourself." % name)
    return value


def in_hunyuan_venv():
    want = os.environ.get("HUNYUAN3D_PY")
    if not want:
        return False
    return (os.path.normcase(os.path.abspath(sys.executable))
            == os.path.normcase(os.path.abspath(want)))


def rerun_in_venv():
    """Re-invoke this file under the Hunyuan3D interpreter, from the install root.

    Returns its exit code. The child sees `in_hunyuan_venv()` as true and does the work,
    so there is no recursion and no separate entry point to keep in step.
    """
    python, root = need("HUNYUAN3D_PY"), need("HUNYUAN3D_DIR")
    cmd = [python, os.path.abspath(__file__)] + sys.argv[1:]
    print("[gen_mesh] handing off to the Hunyuan3D venv", flush=True)
    return subprocess.call(cmd, cwd=root)


def enter_install_tree():
    """`hy3dgen` is a package in the install root, not something pip put on sys.path."""
    root = need("HUNYUAN3D_DIR")
    os.chdir(root)
    if root not in sys.path:
        sys.path.insert(0, root)


def parse_crop(text):
    if not text:
        return None
    parts = [int(p) for p in text.replace(",", " ").split()]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("--crop wants x,y,w,h")
    x, y, w, h = parts
    return (x, y, x + w, y + h)


# --------------------------------------------------------------------------- prep

def do_prep(args):
    """Crop -> remove background -> trim to the subject -> pad to a centred square.

    Hunyuan3D reconstructs whatever is in the picture, captions and dimension arrows
    included, so this is not optional framing - it is what stops the mesh growing
    lettering. Look at the output before generating.
    """
    if not in_hunyuan_venv():
        return rerun_in_venv()
    enter_install_tree()
    from PIL import Image

    src = Image.open(args.src)
    print("[prep] %s mode=%s size=%dx%d" % (args.src, src.mode, src.width, src.height))

    if args.crop:
        src = src.crop(args.crop)
        print("[prep] cropped to %dx%d" % (src.width, src.height))

    if args.no_rembg:
        # The caller says the image already has a clean alpha. Keep it; do not let
        # convert("RGB") throw it away and leave getbbox() trimming against black.
        img = src.convert("RGBA")
        print("[prep] background removal skipped (--no-rembg)")
    else:
        from hy3dgen.rembg import BackgroundRemover
        img = BackgroundRemover()(src.convert("RGB"))
        print("[prep] background removed")

    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)
        print("[prep] trimmed to subject %dx%d" % (img.width, img.height))
    else:
        print("[prep] WARNING: image is fully transparent - nothing to frame")

    side = int(max(img.size) * args.margin)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.width) // 2, (side - img.height) // 2), img)
    os.makedirs(os.path.dirname(os.path.abspath(args.dst)) or ".", exist_ok=True)
    canvas.save(args.dst)
    print("[prep] wrote %s size=%dx%d" % (args.dst, side, side))
    return 0


# ----------------------------------------------------------------------- generate

def do_generate(args):
    """Image -> shape, then shape -> baked texture.

    The texture is an intermediate, not the deliverable: `decimate` bakes it down into
    vertex colours and deletes the UVs, which is what frees the mesh to decimate past the
    UV-seam floor. `--shape-only` skips the paint model (and therefore the
    `custom_rasterizer` extension), but leaves nothing for `decimate` to sample.
    """
    if not in_hunyuan_venv():
        return rerun_in_venv()
    enter_install_tree()
    import time
    import torch
    from PIL import Image
    from hy3dgen.shapegen import Hunyuan3DDiTFlowMatchingPipeline

    image = Image.open(args.image).convert("RGBA")
    print("[gen] %s %dx%d" % (args.image, image.width, image.height))
    print("[gen] cuda=%s arch_ok=%s" % (torch.cuda.is_available(),
                                        "sm_120" in torch.cuda.get_arch_list()))

    shape = Hunyuan3DDiTFlowMatchingPipeline.from_pretrained(
        "tencent/Hunyuan3D-2", subfolder="hunyuan3d-dit-v2-0")
    t0 = time.time()
    mesh = shape(image=image,
                 num_inference_steps=args.steps,
                 octree_resolution=args.octree,
                 generator=torch.manual_seed(args.seed))[0]
    print("[gen] shape %.1fs faces=%d" % (time.time() - t0, len(mesh.faces)))

    os.makedirs(os.path.dirname(os.path.abspath(args.dst)) or ".", exist_ok=True)
    if args.shape_only:
        mesh.export(args.dst)
        print("[gen] wrote %s (untextured)" % args.dst)
        return 0

    # 16 GB is tight for both models at once - drop the shape pipeline before loading paint.
    del shape
    torch.cuda.empty_cache()

    from hy3dgen.texgen import Hunyuan3DPaintPipeline
    paint = Hunyuan3DPaintPipeline.from_pretrained("tencent/Hunyuan3D-2")
    t0 = time.time()
    painted = paint(mesh, image=image)
    print("[gen] texture %.1fs" % (time.time() - t0))
    painted.export(args.dst)
    print("[gen] wrote %s" % args.dst)
    return 0


# ----------------------------------------------------------------------- decimate

def do_decimate(args):
    """Hand the textured mesh to `bl_process_vcol.py` in the install tree.

    That script is already argument-driven and already carries the two findings that make
    it work - voxel remesh before decimating, and bake colour by projection - so this only
    supplies the numbers. Default voxel divisor is 190 (the T-pose knight's), not the
    script's own 130: coarser voxels bridge the gap at the armpits and weld the arms to the
    torso, which is exactly what makes a character unriggable at Stage 2.
    """
    blender, root = need("BLENDER_BIN"), need("HUNYUAN3D_DIR")
    script = os.path.join(root, "bl_process_vcol.py")
    if not os.path.isfile(script):
        sys.exit("[gen_mesh] not found: %s" % script)

    os.makedirs(os.path.dirname(os.path.abspath(args.dst)) or ".", exist_ok=True)
    cmd = [blender, "-b", "-P", script, "--",
           os.path.abspath(args.src), os.path.abspath(args.dst),
           str(args.tris), str(args.height),
           str(args.voxel_divisor), str(args.adaptivity)]
    print("[decimate] %s -> %s  tris=%d height=%g voxel=%g/%g"
          % (args.src, args.dst, args.tris, args.height,
             args.voxel_divisor, args.adaptivity), flush=True)
    code = subprocess.call(cmd, cwd=root)
    if code == 0 and not os.path.isfile(args.dst):
        # Blender exits 0 on a SystemExit inside the script, so the file is the real check.
        print("[decimate] FAILED: Blender exited 0 but wrote no file - read the log above")
        return 1
    return code


# --------------------------------------------------------------------------- cli

def main():
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("prep", help="crop, remove background, square-pad a reference image")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("--crop", type=parse_crop, default=None,
                   help="x,y,w,h panel to cut out of a multi-view sheet first")
    p.add_argument("--margin", type=float, default=1.12,
                   help="square canvas as a multiple of the subject's longest side")
    p.add_argument("--no-rembg", action="store_true",
                   help="the image already has a clean alpha channel")
    p.set_defaults(run=do_prep)

    p = sub.add_parser("generate", help="prepped image -> shape -> baked texture")
    p.add_argument("image")
    p.add_argument("dst")
    p.add_argument("--steps", type=int, default=50)
    p.add_argument("--octree", type=int, default=256)
    p.add_argument("--seed", type=int, default=1234)
    p.add_argument("--shape-only", action="store_true",
                   help="skip the paint model; leaves no albedo for decimate to bake")
    p.set_defaults(run=do_generate)

    p = sub.add_parser("decimate", help="textured mesh -> low-poly with vertex colours")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("--tris", type=int, default=7000,
                   help="final triangle budget (6-8k for a player-facing character)")
    p.add_argument("--height", type=float, default=1.8, help="real-world height in metres")
    p.add_argument("--voxel-divisor", type=float, default=190.0,
                   help="height/divisor is the voxel size; finer keeps armpits open")
    p.add_argument("--adaptivity", type=float, default=1.5)
    p.set_defaults(run=do_decimate)

    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
