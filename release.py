#!/usr/bin/env python3
"""release.py: publish a new ccport version and bump the Homebrew tap formula.

Usage: ./release.py 0.2.0

Steps, in order; it stops at the first failure:
1. Check: on master, clean tree, tests pass, tag does not exist.
2. Set __version__ in ccport.py, commit, tag vX.Y.Z, push commit and tag.
3. Download the GitHub tag tarball and hash it.
4. Set url and sha256 in Formula/ccport.rb in the local tap clone
   (`brew --repository ekinertac/tap`), commit, push.
5. `brew upgrade ekinertac/tap/ccport` so this machine runs the release.

The formula's test uses #{version}, so only url and sha256 change here.
Dev-only script, not installed by the formula. Tests: test_release.py.
"""

import hashlib
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TAP = "ekinertac/tap"
REPO = "ekinertac/ccport"
VERSION_RE = re.compile(r'^__version__ = "[^"]*"$', re.M)


def set_version(src, version):
    new, n = VERSION_RE.subn(f'__version__ = "{version}"', src)
    if n != 1:
        raise ValueError("expected one __version__ line in ccport.py")
    return new


def bump_formula(rb, version, sha):
    url = f"https://github.com/{REPO}/archive/refs/tags/v{version}.tar.gz"
    rb, n1 = re.subn(r'^(\s*url )"[^"]*"$', rf'\1"{url}"', rb, flags=re.M)
    rb, n2 = re.subn(r'^(\s*sha256 )"[^"]*"$', rf'\1"{sha}"', rb, flags=re.M)
    if (n1, n2) != (1, 1):
        raise ValueError("expected one url and one sha256 line in the formula")
    return rb


def run(*cmd, cwd=ROOT):
    print("+", " ".join(cmd), file=sys.stderr)
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def main(argv):
    if len(argv) != 1 or not re.fullmatch(r"\d+\.\d+\.\d+", argv[0]):
        sys.exit("usage: ./release.py X.Y.Z")
    version, tag = argv[0], f"v{argv[0]}"

    if run("git", "branch", "--show-current") != "master":
        sys.exit("release: not on master")
    if run("git", "status", "--porcelain"):
        sys.exit("release: working tree is not clean")
    if run("git", "tag", "--list", tag):
        sys.exit(f"release: tag {tag} exists")
    run(sys.executable, "-m", "unittest", "test_ccport.py", "test_release.py")

    src = ROOT / "ccport.py"
    src.write_text(set_version(src.read_text(), version))
    run("git", "commit", "-qam", f"Release {tag}")
    run("git", "tag", tag)
    run("git", "push", "-q")
    run("git", "push", "-q", "origin", tag)

    url = f"https://github.com/{REPO}/archive/refs/tags/{tag}.tar.gz"
    with urllib.request.urlopen(url) as r:
        sha = hashlib.sha256(r.read()).hexdigest()

    tap = Path(run("brew", "--repository", TAP))
    if run("git", "status", "--porcelain", cwd=tap):
        sys.exit(f"release: tap clone {tap} is not clean; {tag} is pushed, bump the formula by hand")
    run("git", "pull", "-q", "--rebase", cwd=tap)
    rb = tap / "Formula" / "ccport.rb"
    rb.write_text(bump_formula(rb.read_text(), version, sha))
    run("git", "commit", "-qam", f"ccport {version}", cwd=tap)
    run("git", "push", "-q", cwd=tap)

    print(f"released ccport {version}")
    # Not fatal: the release is already public; this only updates this machine.
    if subprocess.run(["brew", "upgrade", f"{TAP}/ccport"]).returncode != 0:
        print(f"note: brew upgrade failed; run `brew install {TAP}/ccport`", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
