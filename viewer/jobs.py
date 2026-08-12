"""Run one pipeline stage at a time, on a worker thread, and stream its log.

This is the half of `--allow-run` that is not HTTP. It knows five stages, each of which is
already a command somebody could type; nothing here reimplements a stage, and no stage
gains a behaviour it does not have on the command line. If a run misbehaves, reproduce it
with the argv printed at the top of its log - that is the whole contract.

**One job at a time, and that is not a simplification.** Hunyuan3D's paint model wants the
full 16 GB and SkinTokens wants 7-11; two of them at once is an out-of-memory error, not a
slow run. So there is a single worker thread and a queue, never a pool.

**The gates live between the stages, not in them.** Nothing here chains: `prep` does not
run `generate`. Stage 1's two failure modes - a badly framed reference, and arms welded to
the torso by the voxel remesh - are both invisible to every numeric check downstream and
both cost a full regeneration to discover at Stage 2. Something has to look, and the
browser is where the human already is.
"""
import collections
import itertools
import os
import queue
import re
import subprocess
import sys
import threading
import time

VIEWER_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(VIEWER_DIR)

# A character name becomes every filename in work/, so it is the one piece of client input
# that reaches a path. Anything outside this set is rejected rather than sanitised.
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
CROP_RE = re.compile(r"^\d+,\d+,\d+,\d+$")

UPLOAD_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
MAX_UPLOAD = 32 * 1024 * 1024

LOG_TAIL = 400          # lines kept in memory per job; the file on disk keeps all of them


def _num(params, key, default, cast, lo, hi):
    """Read one numeric parameter, clamped. Everything from the page is untrusted."""
    try:
        value = cast(params.get(key, default))
    except (TypeError, ValueError):
        raise ValueError("%s must be a number" % key)
    if not lo <= value <= hi:
        raise ValueError("%s must be between %g and %g" % (key, lo, hi))
    return value


def _pipeline(*args):
    """argv for one of this repo's own scripts, under the interpreter serving the page."""
    return [sys.executable, os.path.join(REPO_ROOT, "pipeline", args[0])] + list(args[1:])


def find_source(work, character):
    """The upload keeps the client's extension, so the prep step has to go looking."""
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        path = os.path.join(work, character + "_source" + ext)
        if os.path.isfile(path):
            return path
    return None


def has_input(work, character, suffix):
    """A stage names its input either exactly ("_prepped.png") or by stem ("_source")."""
    if "." in suffix:
        return os.path.isfile(os.path.join(work, character + suffix))
    return find_source(work, character) is not None


# --------------------------------------------------------------------------- stages
#
# Each builder returns (argv, cwd, output_filename). `work` is absolute; every path handed
# to a subprocess is absolute too, because SkinTokens and Hunyuan3D both run from their own
# install roots and a relative path would resolve against the wrong tree.

def _build_prep(work, name, params):
    src = find_source(work, name)
    if not src:
        raise ValueError("no %s_source image uploaded yet" % name)
    argv = _pipeline("gen_mesh.py", "prep", src, os.path.join(work, name + "_prepped.png"),
                     "--margin", str(_num(params, "margin", 1.12, float, 1.0, 2.0)))
    crop = (params.get("crop") or "").strip()
    if crop:
        if not CROP_RE.match(crop):
            raise ValueError("crop must be x,y,w,h")
        argv += ["--crop", crop]
    if params.get("no_rembg"):
        argv += ["--no-rembg"]
    return argv, REPO_ROOT, name + "_prepped.png"


def _build_generate(work, name, params):
    argv = _pipeline("gen_mesh.py", "generate",
                     os.path.join(work, name + "_prepped.png"),
                     os.path.join(work, name + "_textured.glb"),
                     "--steps", str(_num(params, "steps", 50, int, 1, 200)),
                     "--octree", str(_num(params, "octree", 256, int, 64, 512)),
                     "--seed", str(_num(params, "seed", 1234, int, 0, 2 ** 31 - 1)))
    if params.get("shape_only"):
        argv += ["--shape-only"]
    return argv, REPO_ROOT, name + "_textured.glb"


def _build_decimate(work, name, params):
    argv = _pipeline("gen_mesh.py", "decimate",
                     os.path.join(work, name + "_textured.glb"),
                     os.path.join(work, name + "_mesh.glb"),
                     "--tris", str(_num(params, "tris", 7000, int, 200, 200000)),
                     "--height", str(_num(params, "height", 1.8, float, 0.05, 50.0)),
                     "--voxel-divisor",
                     str(_num(params, "voxel_divisor", 190.0, float, 20.0, 600.0)),
                     "--adaptivity", str(_num(params, "adaptivity", 1.5, float, 0.0, 10.0)))
    return argv, REPO_ROOT, name + "_mesh.glb"


def _build_rig(work, name, params):
    root = os.environ["SKINTOKENS_DIR"]
    argv = [os.environ["SKINTOKENS_PY"], os.path.join(root, "demo.py"),
            "--input", os.path.join(work, name + "_mesh.glb"),
            "--output", os.path.join(work, name + "_rigged.glb"),
            "--use_transfer", "--use_postprocess"]
    # Runs from the install root: it resolves its configs and checkpoints relatively.
    return argv, root, name + "_rigged.glb"


def _build_normalize(work, name, params):
    argv = [os.environ["BLENDER_BIN"], "-b", "-P",
            os.path.join(REPO_ROOT, "pipeline", "bl_normalize_rig.py"), "--",
            os.path.join(work, name + "_rigged.glb"),
            os.path.join(work, name + "_normalized.glb")]
    return argv, REPO_ROOT, name + "_normalized.glb"


STAGES = collections.OrderedDict([
    ("prep", {
        "label": "Prep image",
        "stage": 1,
        "needs_env": ["HUNYUAN3D_PY", "HUNYUAN3D_DIR"],
        "input": "_source",
        "output": "_prepped.png",
        "gate": "Look at it. One object, centred, square, no background, arms clear of the "
                "torso. Whatever is in this picture is what gets reconstructed.",
        "build": _build_prep,
    }),
    ("generate", {
        "label": "Generate mesh",
        "stage": 1,
        "needs_env": ["HUNYUAN3D_PY", "HUNYUAN3D_DIR"],
        "input": "_prepped.png",
        "output": "_textured.glb",
        "gate": "Dense and textured - an intermediate, not the asset. Roughly two minutes.",
        "build": _build_generate,
    }),
    ("decimate", {
        "label": "Decimate",
        "stage": 1,
        "needs_env": ["BLENDER_BIN", "HUNYUAN3D_DIR"],
        "input": "_textured.glb",
        "output": "_mesh.glb",
        "gate": "Check the armpits and the crotch for daylight. Fused limbs cannot be "
                "rigged at all, and the fix is here, never downstream.",
        "build": _build_decimate,
    }),
    ("rig", {
        "label": "Rig",
        "stage": 2,
        "needs_env": ["SKINTOKENS_PY", "SKINTOKENS_DIR"],
        "input": "_mesh.glb",
        "output": "_rigged.glb",
        "gate": "Predicted bone names carry no information - judge the skeleton by shape "
                "and position. Symmetric? Branching where a body branches?",
        "build": _build_rig,
    }),
    ("normalize", {
        "label": "Normalize rig",
        "stage": 3,
        "needs_env": ["BLENDER_BIN"],
        "input": "_rigged.glb",
        "output": "_normalized.glb",
        "gate": "Asserts internally, so a wrong-shaped skeleton fails loudly here. The "
                "deliverable of this viewer - Stage 4 is authorship, not a button.",
        "build": _build_normalize,
    }),
])


def missing_env(stage_key):
    return [v for v in STAGES[stage_key]["needs_env"] if not os.environ.get(v)]


def check_name(name):
    if not NAME_RE.match(name or ""):
        raise ValueError("character must be lower-case letters, digits, - and _")
    return name


# ----------------------------------------------------------------------------- jobs

class Job:
    _ids = itertools.count(1)

    def __init__(self, stage, character, argv, cwd, output, log_path):
        self.id = next(Job._ids)
        self.stage = stage
        self.character = character
        self.argv = argv
        self.cwd = cwd
        self.output = output
        self.log_path = log_path
        self.state = "queued"
        self.code = None
        self.queued_at = time.time()
        self.started_at = None
        self.ended_at = None
        self.lines = collections.deque(maxlen=LOG_TAIL)

    def elapsed(self):
        if not self.started_at:
            return 0.0
        return (self.ended_at or time.time()) - self.started_at

    def brief(self):
        return {
            "id": self.id, "stage": self.stage, "character": self.character,
            "state": self.state, "code": self.code, "output": self.output,
            "elapsed": round(self.elapsed(), 1),
        }

    def detail(self):
        data = self.brief()
        data["argv"] = self.argv
        data["log"] = list(self.lines)
        return data


class Runner:
    """A queue, one worker, and the jobs it has seen. Created only when --allow-run."""

    def __init__(self, work_dir):
        self.work_dir = work_dir
        self.log_dir = os.path.join(work_dir, ".jobs")
        os.makedirs(self.log_dir, exist_ok=True)
        self.jobs = {}
        self.order = []
        self.lock = threading.Lock()
        self.q = queue.Queue()
        self.current = None
        threading.Thread(target=self._worker, daemon=True).start()

    # -- submission ---------------------------------------------------------

    def submit(self, stage_key, character, params):
        if stage_key not in STAGES:
            raise ValueError("unknown stage: %s" % stage_key)
        check_name(character)
        gaps = missing_env(stage_key)
        if gaps:
            raise ValueError("%s is not set - see CLAUDE.md" % ", ".join(gaps))

        stage = STAGES[stage_key]
        # Reject a stage whose input does not exist, rather than queueing it. SkinTokens
        # spends 44 seconds loading its models before it notices a missing file, and the
        # queue is single-file - so one doomed job stalls every real one behind it.
        if not has_input(self.work_dir, character, stage["input"]):
            producer = next((k for k, s in STAGES.items()
                             if s["output"] == stage["input"]), None)
            raise ValueError("no %s%s yet%s" % (character, stage["input"],
                                                " - run %s first" % producer if producer
                                                else " - upload a reference image first"))

        argv, cwd, output = stage["build"](self.work_dir, character, params or {})
        log_path = os.path.join(self.log_dir, "%s_%s.log" % (character, stage_key))
        job = Job(stage_key, character, argv, cwd, output, log_path)
        with self.lock:
            self.jobs[job.id] = job
            self.order.append(job.id)
        self.q.put(job)
        return job

    # -- reading ------------------------------------------------------------

    def snapshot(self, limit=12):
        with self.lock:
            ids = self.order[-limit:]
            return [self.jobs[i].brief() for i in reversed(ids)]

    def get(self, job_id):
        with self.lock:
            job = self.jobs.get(job_id)
        return job.detail() if job else None

    def busy(self):
        return self.current is not None

    # -- the worker ---------------------------------------------------------

    def _worker(self):
        while True:
            job = self.q.get()
            self.current = job
            try:
                self._run(job)
            except Exception as exc:                      # never let the worker die
                job.state = "failed"
                job.code = -1
                job.lines.append("[runner] %s: %s" % (type(exc).__name__, exc))
            finally:
                job.ended_at = time.time()
                self.current = None
                self.q.task_done()

    def _run(self, job):
        job.state = "running"
        job.started_at = time.time()
        log = open(job.log_path, "w", encoding="utf-8", errors="replace")

        def emit(line):
            job.lines.append(line)
            log.write(line + "\n")
            log.flush()

        emit("[runner] %s" % subprocess.list2cmdline(job.argv))
        emit("[runner] cwd %s" % job.cwd)
        try:
            proc = subprocess.Popen(
                job.argv, cwd=job.cwd,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                # Blender and torch both write bytes this console cannot decode; replacing
                # is strictly better than a UnicodeDecodeError that kills the run's log.
                encoding="utf-8", errors="replace", bufsize=1, text=True)
        except OSError as exc:
            emit("[runner] could not start: %s" % exc)
            job.state, job.code = "failed", -1
            log.close()
            return

        for line in proc.stdout:
            emit(line.rstrip("\n"))
        job.code = proc.wait()

        produced = os.path.join(self.work_dir, job.output)
        if job.code == 0 and not os.path.isfile(produced):
            # Blender exits 0 after a SystemExit inside the script, so a clean return code
            # is not evidence that anything was written. The file is.
            emit("[runner] exit 0 but %s was not written" % job.output)
            job.state = "failed"
        else:
            job.state = "done" if job.code == 0 else "failed"
        emit("[runner] %s in %.1fs" % (job.state, job.elapsed()))
        log.close()


def save_upload(work_dir, character, content_type, body):
    """Write an uploaded reference image as <character>_source.<ext>.

    The filename comes from the validated character name and a content-type whitelist -
    never from the client's own filename, which is the only reason this is safe to expose.
    """
    check_name(character)
    ext = UPLOAD_TYPES.get((content_type or "").split(";")[0].strip().lower())
    if not ext:
        raise ValueError("upload must be PNG, JPEG or WebP")
    if not body:
        raise ValueError("empty upload")
    if len(body) > MAX_UPLOAD:
        raise ValueError("upload is larger than %d MB" % (MAX_UPLOAD // 1048576))

    for stale in (".png", ".jpg", ".jpeg", ".webp"):
        old = os.path.join(work_dir, character + "_source" + stale)
        if stale != ext and os.path.isfile(old):
            os.remove(old)          # one source per character, whatever it was last time

    name = character + "_source" + ext
    with open(os.path.join(work_dir, name), "wb") as f:
        f.write(body)
    return name
