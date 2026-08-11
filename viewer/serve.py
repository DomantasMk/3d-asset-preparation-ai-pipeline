"""Serve the preview viewer and everything the pipeline has written into work/.

    python viewer/serve.py [--work work] [--port 8765] [--no-browser]

Three routes, which is the whole design:

    /                    the viewer page, from this directory
    /work/<file>         the raw asset, straight off disk
    /api/assets          what is in work/, with each GLB already parsed

The parsing is the point. A directory listing would tell the page a file exists; it would
not tell it whether that file still has its vertex colours, which is the thing that goes
missing. So the server reads every GLB's JSON chunk up front - reusing `glb_inspect` from
`pipeline/`, so the panel and the gate can never disagree about a number - and hands the page
a manifest it can render without fetching a single model.

Standard library only, like the rest of the pipeline's Python. Nothing to install.
"""
import argparse
import base64
import http.server
import json
import os
import struct
import sys
import urllib.parse
import webbrowser

VIEWER_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(VIEWER_DIR)

# The gates already know how to read a GLB. Importing theirs rather than writing a second
# parser is what keeps the viewer's triangle count honest.
sys.path.insert(0, os.path.join(REPO_ROOT, "pipeline"))
import glb_inspect  # noqa: E402

MODEL_EXT = {".glb", ".gltf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
TEXT_EXT = {".txt", ".log", ".json", ".md"}

# Stage names in the order the pipeline writes them, so the sidebar can sort by progress
# instead of alphabetically - `animated` after `normalized` after `rigged` reads as a chain.
STAGE_ORDER = ["raw", "mesh", "rigged", "normalized", "animated"]


def read_glb_chunks(path):
    """Return (gltf_json, bin_chunk). `glb_inspect` reads only the JSON; textures need BIN."""
    with open(path, "rb") as f:
        data = f.read()
    magic, _version, _length = struct.unpack("<III", data[:12])
    if magic != 0x46546C67:
        raise ValueError("not a binary glTF file")
    gltf = None
    blob = None
    offset = 12
    while offset + 8 <= len(data):
        chunk_len, chunk_type = struct.unpack("<II", data[offset:offset + 8])
        body = data[offset + 8:offset + 8 + chunk_len]
        if chunk_type == 0x4E4F534A:
            gltf = json.loads(body)
        elif chunk_type == 0x004E4942:
            blob = body
        offset += 8 + chunk_len
        offset += (-offset) % 4  # chunks are 4-byte aligned
    if gltf is None:
        raise ValueError("no JSON chunk")
    return gltf, blob


def image_bytes(gltf, blob, index, base_dir):
    """Pull one glTF image out, wherever it happens to live."""
    images = gltf.get("images", [])
    if index >= len(images):
        return None, None
    image = images[index]
    mime = image.get("mimeType", "application/octet-stream")

    if "bufferView" in image:
        view = gltf["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        return blob[start:start + view["byteLength"]], mime

    uri = image.get("uri", "")
    if uri.startswith("data:"):
        header, _, payload = uri.partition(",")
        if ";base64" in header:
            return base64.b64decode(payload), header[5:].split(";")[0]
        return urllib.parse.unquote_to_bytes(payload), header[5:].split(";")[0]
    if uri:
        # A sibling file next to the .gltf. Resolve inside base_dir only.
        target = os.path.normpath(os.path.join(base_dir, urllib.parse.unquote(uri)))
        if os.path.commonpath([target, base_dir]) != base_dir:
            return None, None
        if os.path.isfile(target):
            with open(target, "rb") as f:
                return f.read(), mime
    return None, None


def describe_model(path, name):
    """Everything the panel shows about one GLB, read once at listing time."""
    gltf, blob = read_glb_chunks(path)
    nodes = gltf.get("nodes", [])

    attributes = set()
    for mesh in gltf.get("meshes", []):
        for prim in mesh["primitives"]:
            attributes.update(prim.get("attributes", {}).keys())

    skins = gltf.get("skins", [])
    bones = []
    if skins:
        bones = [nodes[j].get("name", "<%d>" % j) for j in skins[0].get("joints", [])]

    animations = [
        {
            "name": anim.get("name", "<unnamed>"),
            "duration": round(glb_inspect.animation_length(gltf, anim), 4),
            "channels": len(anim.get("channels", [])),
        }
        for anim in gltf.get("animations", [])
    ]

    textures = [
        {
            "index": i,
            "name": img.get("name", "image_%d" % i),
            "mime": img.get("mimeType", "?"),
            "url": "/api/texture/%s/%d" % (urllib.parse.quote(name), i),
        }
        for i, img in enumerate(gltf.get("images", []))
    ]

    # The skinned mesh and the armature are nodes too; whatever is left over is usually a
    # socket. Naming them lets the panel show that the weapon socket survived the export.
    joint_indices = set()
    for skin in skins:
        joint_indices.update(skin.get("joints", []))
    mesh_nodes = {i for i, n in enumerate(nodes) if "mesh" in n}
    extras = [
        nodes[i].get("name", "<%d>" % i)
        for i in range(len(nodes))
        if i not in joint_indices and i not in mesh_nodes
    ]

    return {
        "triangles": glb_inspect.triangle_count(gltf),
        "nodes": len(nodes),
        "meshes": len(gltf.get("meshes", [])),
        "materials": len(gltf.get("materials", [])),
        "attributes": sorted(attributes),
        "joints": len(bones),
        "bones": bones,
        "animations": animations,
        "textures": textures,
        "extra_nodes": extras,
        "flags": {
            "skin": bool(skins),
            "color": "COLOR_0" in attributes,
            "uv": "TEXCOORD_0" in attributes,
            "anim": bool(animations),
            "joints": "JOINTS_0" in attributes and "WEIGHTS_0" in attributes,
        },
    }


def split_name(stem):
    """`knight_animated` -> ("knight", "animated"). Anything odd stays whole."""
    if "_" in stem:
        character, _, stage = stem.partition("_")
        return character, stage
    return stem, ""


def scan(work_dir):
    """List work/ as the page wants it: newest first, each GLB already described."""
    assets = []
    if not os.path.isdir(work_dir):
        return assets

    for entry in sorted(os.listdir(work_dir)):
        path = os.path.join(work_dir, entry)
        if not os.path.isfile(path):
            continue
        stem, ext = os.path.splitext(entry)
        ext = ext.lower()

        if ext in MODEL_EXT:
            kind = "model"
        elif ext in IMAGE_EXT:
            kind = "image"
        elif ext in TEXT_EXT:
            kind = "report"
        else:
            continue

        character, stage = split_name(stem)
        asset = {
            "name": entry,
            "kind": kind,
            "url": "/work/" + urllib.parse.quote(entry),
            "size": os.path.getsize(path),
            "mtime": os.path.getmtime(path),
            "character": character,
            "stage": stage,
            "stage_rank": STAGE_ORDER.index(stage) if stage in STAGE_ORDER else len(STAGE_ORDER),
        }

        if kind == "model":
            try:
                asset["model"] = describe_model(path, entry)
            except Exception as exc:  # a half-written export should not blank the list
                asset["error"] = "%s: %s" % (type(exc).__name__, exc)

        assets.append(asset)

    assets.sort(key=lambda a: -a["mtime"])
    return assets


class Handler(http.server.SimpleHTTPRequestHandler):
    work_dir = ""

    def do_GET(self):
        route = urllib.parse.urlparse(self.path).path
        if route == "/api/assets":
            return self.send_json({"work_dir": self.work_dir, "assets": scan(self.work_dir)})
        if route.startswith("/api/texture/"):
            return self.send_texture(route)
        return super().do_GET()

    def send_json(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_texture(self, route):
        parts = route[len("/api/texture/"):].split("/")
        if len(parts) != 2:
            return self.send_error(404)
        name = urllib.parse.unquote(parts[0])
        if os.path.basename(name) != name:
            return self.send_error(403)
        path = os.path.join(self.work_dir, name)
        if not os.path.isfile(path):
            return self.send_error(404)
        try:
            gltf, blob = read_glb_chunks(path)
            data, mime = image_bytes(gltf, blob, int(parts[1]), self.work_dir)
        except (ValueError, KeyError, IndexError):
            return self.send_error(404)
        if data is None:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def translate_path(self, path):
        """Two roots: /work/ is the asset directory, everything else is this one."""
        route = urllib.parse.urlparse(path).path
        if route.startswith("/work/"):
            self.directory = self.work_dir
            path = path[len("/work"):]
        else:
            self.directory = VIEWER_DIR
        return super().translate_path(path)

    def end_headers(self):
        # A re-exported GLB has to show up on reload, not on a cache eviction.
        self.send_header("Cache-Control", "no-store, must-revalidate")
        super().end_headers()

    def log_message(self, fmt, *args):
        if "/api/" in (args[0] if args else "") or self.path.endswith((".glb", ".gltf")):
            super().log_message(fmt, *args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", default=os.path.join(REPO_ROOT, "work"),
                        help="directory of pipeline output to preview (default: work/)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    work_dir = os.path.abspath(args.work)
    if not os.path.isdir(work_dir):
        parser.error("no such directory: %s" % work_dir)

    http.server.SimpleHTTPRequestHandler.extensions_map[".glb"] = "model/gltf-binary"
    http.server.SimpleHTTPRequestHandler.extensions_map[".gltf"] = "model/gltf+json"

    Handler.work_dir = work_dir
    url = "http://127.0.0.1:%d/" % args.port
    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), Handler)

    count = len(scan(work_dir))
    print("[viewer] serving %s" % work_dir)
    print("[viewer] %d asset(s) found" % count)
    print("[viewer] %s   (Ctrl-C to stop)" % url)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[viewer] stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
