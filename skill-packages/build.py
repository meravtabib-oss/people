#!/usr/bin/env python3
"""Build standalone .skill files (zip) from skill-packages/<name>/ for claude.ai or ~/.claude/skills.

Each package's script is copied in from tools/ at build time, so the plugin and the
.skill always ship the same code. Output goes to dist/<name>.skill (git-ignored).

Usage:
    python3 skill-packages/build.py            # build every package
    python3 skill-packages/build.py comeet     # build one
"""

import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = Path(__file__).resolve().parent
DIST = ROOT / "dist"

# package name -> {path inside the skill: source path in the repo}
BUNDLED_FILES = {
    "comeet": {"scripts/comeet.py": "tools/comeet/comeet.py"},
}

SKIP = {"__pycache__", ".DS_Store"}


def check_frontmatter(skill_md):
    text = skill_md.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
    if not match:
        sys.exit("{}: missing YAML frontmatter".format(skill_md))
    fields = dict(re.findall(r"^([a-z-]+):\s*(.*)$", match.group(1), re.MULTILINE))
    name, description = fields.get("name", ""), fields.get("description", "")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) or len(name) > 64:
        sys.exit("{}: name must be kebab-case, max 64 chars".format(skill_md))
    if not description or len(description) > 1024 or "<" in description or ">" in description:
        sys.exit("{}: description must be 1-1024 chars with no angle brackets".format(skill_md))
    if len(list(skill_md.parent.rglob("SKILL.md"))) > 1:
        sys.exit("{}: a skill may contain only one SKILL.md".format(skill_md.parent))


def build(name):
    source = PACKAGES / name
    check_frontmatter(source / "SKILL.md")
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / name
        shutil.copytree(source, stage, ignore=shutil.ignore_patterns(*SKIP))
        for inside, repo_path in BUNDLED_FILES.get(name, {}).items():
            target = stage / inside
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / repo_path, target)
        DIST.mkdir(exist_ok=True)
        out = DIST / "{}.skill".format(name)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in sorted(stage.rglob("*")):
                if f.is_file():
                    zf.write(f, f.relative_to(stage.parent))
    print("built {}".format(out.relative_to(ROOT)))
    return out


def main(argv):
    names = argv or sorted(p.name for p in PACKAGES.iterdir() if (p / "SKILL.md").is_file())
    for name in names:
        build(name)


if __name__ == "__main__":
    main(sys.argv[1:])
