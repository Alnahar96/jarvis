"""Offline installation of the multilingual embedding model (0.5, AUDIT-005).

On a computer WITH internet access (any OS, same pinned fastembed version):
    python scripts/embedding_model.py fetch --out jarvis-embedding-model.zip
On the JARVIS computer (no access to Hugging Face needed):
    python scripts/embedding_model.py install jarvis-embedding-model.zip
    python scripts/verify_embeddings.py          # measure real multilingual retrieval
Then set JARVIS_EMBEDDINGS=local in .env.

`fetch` downloads the model through fastembed (from Hugging Face), writes manifest.json (model name, fastembed
version, embedding size, SHA-256 of every file) and zips the model folder. `install` refuses a zip whose files do
not match the manifest, unpacks it into data/models/<model>/, and loads it with local_files_only=True plus one
test embedding - proving it works without any download.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.files.embeddings import DEFAULT_MODEL, safe_name  # noqa: E402


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(model: str, out: Path) -> int:
    import fastembed
    from fastembed import TextEmbedding

    with tempfile.TemporaryDirectory() as tmp:
        emb = TextEmbedding(model_name=model, cache_dir=tmp)
        vector = list(emb.embed(["test"]))[0]
        onnx = [p for p in Path(tmp).rglob("*.onnx")]
        if not onnx:
            print("no ONNX file found in the download", file=sys.stderr)
            return 1
        folder = onnx[0].parent
        files = sorted(p for p in folder.rglob("*") if p.is_file())
        manifest = {"model": model, "fastembed": fastembed.__version__, "dim": len(vector),
                    "files": {p.relative_to(folder).as_posix(): sha(p) for p in files}}
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in files:
                zf.write(p, p.relative_to(folder).as_posix())
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    print(f"wrote {out} ({out.stat().st_size / 1e6:.0f} MB), {len(files)} files, dim {manifest['dim']}")
    return 0


def install(archive: Path, data_dir: Path) -> int:
    with zipfile.ZipFile(archive) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        model = manifest["model"]
        target = data_dir / "models" / safe_name(model)
        with tempfile.TemporaryDirectory() as tmp:
            for name in manifest["files"]:
                if name.startswith("/") or ".." in Path(name).parts:
                    print(f"refused: unsafe path {name}", file=sys.stderr)
                    return 1
            zf.extractall(tmp, members=[*manifest["files"], "manifest.json"])
            for name, expected in manifest["files"].items():
                if sha(Path(tmp) / name) != expected:
                    print(f"refused: {name} does not match the manifest", file=sys.stderr)
                    return 1
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(tmp, target)
    import fastembed
    from fastembed import TextEmbedding

    if fastembed.__version__ != manifest["fastembed"]:
        print(f"warning: packed with fastembed {manifest['fastembed']}, installed {fastembed.__version__}")
    emb = TextEmbedding(model_name=model, cache_dir=str(data_dir / "models"), specific_model_path=str(target),
                        local_files_only=True)
    vector = list(emb.embed(["Datenbank", "قاعدة بيانات"]))
    ok = len(vector) == 2 and len(vector[0]) == manifest["dim"]
    print(f"installed {model} into {target}; offline test embedding: {'OK' if ok else 'FAILED'}")
    print("next: python scripts/verify_embeddings.py   and set JARVIS_EMBEDDINGS=local")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--model", default=DEFAULT_MODEL)
    f.add_argument("--out", default="jarvis-embedding-model.zip")
    i = sub.add_parser("install")
    i.add_argument("archive")
    i.add_argument("--data-dir", default=None)
    args = parser.parse_args()
    if args.cmd == "fetch":
        return fetch(args.model, Path(args.out))
    from app.config import Settings

    data_dir = Path(args.data_dir) if args.data_dir else Settings().resolved_data_dir
    return install(Path(args.archive), data_dir)


if __name__ == "__main__":
    raise SystemExit(main())
