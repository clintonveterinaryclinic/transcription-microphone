"""Copies the protos that this server uses from local-dev to .github/local-dev

local-dev is another private repo, which the build on GitHub can't read. Run this after
updating local-dev, and commit the changes together. The build fails if you forget it.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL_DEV = ROOT / "local-dev"
COPY_DIR = ROOT / ".github" / "local-dev"

# The ones they import are copied too
PROTOS = ["cvc/transcription/backend/microphone/v1/microphone.proto"]


def git(*arguments: str) -> str:
    """Runs git in local-dev"""
    return subprocess.run(["git", "-C", LOCAL_DEV, *arguments], check=True, capture_output=True, text=True).stdout


def main() -> int:
    if not (LOCAL_DEV / "proto").exists():
        print("There are no protos. Run: git submodule update --init", file=sys.stderr)
        return 1
    shutil.rmtree(COPY_DIR, ignore_errors=True)
    remaining, copied = list(PROTOS), set()
    while remaining:
        name = remaining.pop()
        # protoc has the ones of Google
        if name in copied or name.startswith("google/"):
            continue
        copied.add(name)
        # Only what is committed, because that's what the version stands for
        text = git("show", f"HEAD:proto/{name}")
        path = COPY_DIR / "proto" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        remaining += re.findall(r'^import\s+(?:public\s+|weak\s+)?"([^"]+)";', text, re.MULTILINE)
    (COPY_DIR / "version").write_text(git("rev-parse", "HEAD"))
    print(f"Copied {len(copied)} protos")
    return 0


if __name__ == "__main__":
    sys.exit(main())
