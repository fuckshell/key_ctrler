"""Build an update for locally customized OCR code without exporting local rules."""
import argparse
import ast
import difflib
import hashlib
from pathlib import Path
import subprocess

VISION_DIGEST = "be3461bd3cb4b3162bbef66e851049df0bdc605674f70ea6b1a9c39bc2ae757b"
PREVIOUS_VISION_DIGEST = "a1d222f4f8b5f855b04452cb8b2cefbd750bceee705795d28b25ebf58bbf7f42"
PREVIOUS_CACHE_DIGEST = "5dde96f2fe206edf9178d586d1ef2da61959fc3b7fdfa29c0f0f2784d48e37e2"
CACHE_DIGEST = "66800e544ee1661738c84b69d8cd7cd6d815b78b34d58f703bf299f05a45a5a3"


def build_patch(root):
    directory = Path(__file__).resolve().parent
    vision = Path("skills/wechat-media/vision_pipeline.py")
    old = (root / vision).read_text(encoding="utf8")
    version = hashlib.sha256(old.encode()).hexdigest()
    if version in {PREVIOUS_VISION_DIGEST, VISION_DIGEST}:
        # Upgrade a previous single-read installation without reapplying the full patch.
        store = root / vision.with_name("image_store.py")
        digest = hashlib.sha256(store.read_bytes()).hexdigest()
        if version == VISION_DIGEST and digest == CACHE_DIGEST:
            return b""
        if version != PREVIOUS_VISION_DIGEST or digest != PREVIOUS_CACHE_DIGEST:
            raise ValueError("Unexpected cache source. Check local modifications before updating.")
        delta = (directory / "cache-guard.patch.in").read_text(encoding="utf8")
        return delta.replace("<SPACE>\n", " \n").encode()
    stub = next(node for node in ast.parse(old).body
                if getattr(node, "name", "") == "schedule_ocr_mapping_complete")
    lines = old.splitlines(keepends=True)
    base = "".join(lines[:stub.lineno] + ["    pass\n"] + lines[stub.end_lineno:])
    template = (directory / "ocr-update.patch.in").read_text(encoding="utf8")
    template = template.replace("<SPACE>\n", " \n")
    # Let git check the surrounding code and apply this hunk to a temporary copy.
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / vision
        target.parent.mkdir(parents=True)
        target.write_bytes(base.encode())
        subprocess.run(["git", "apply", "--include=" + str(vision), "-"],
                       cwd=folder, input=template.encode(), check=True)
        updated = target.read_text(encoding="utf8")
    if hashlib.sha256(updated.encode()).hexdigest() != VISION_DIGEST:
        raise ValueError("Unexpected vision source. Review the OCR proof digest before installing.")
    rest = template[template.index("--- a/skills/wechat-calendar/vision_calendar_bridge.py"):]
    parts = [rest]
    for file, text in [(vision, updated),
                       (vision.with_name("verified_ocr_recovery.py"),
                        (directory / "verified_ocr_recovery.py").read_text(encoding="utf8"))]:
        previous = (root / file).read_text(encoding="utf8")
        if file != vision and hashlib.sha256(previous.encode()).hexdigest() != "0e5bc06119d9f95fc33c54a6baf1c7eb66f72c3ef4c9a080fc493854295d7097":
            raise ValueError("Unexpected recovery source. Check local modifications before updating.")
        parts.extend(difflib.unified_diff(previous.splitlines(True), text.splitlines(True),
                                          "a/" + str(file), "b/" + str(file)))
    return "".join(parts).encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--apply", action="store_true", help="Write files after git apply --check")
    args = parser.parse_args()
    patch = build_patch(args.workspace)
    if not patch:
        print("OCR and cache already current")
        raise SystemExit(0)
    cmd = ["git", "apply"]
    subprocess.run([*cmd, "--check", "-"], input=patch, cwd=args.workspace, check=True)
    if args.apply:
        subprocess.run([*cmd, "-"], input=patch, cwd=args.workspace, check=True)
    print("Applied" if args.apply else "Ready")
