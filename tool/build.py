"""Builds the server as one file that doesn't need Python: dist/transcription-microphone

It only works on the same kind of processor as the one it was built on, and on the
same or a newer version of the operating system.
"""

import subprocess
import sys

import apply_proto

NAME = "transcription-microphone"


def main() -> int:
    if error := apply_proto.main():
        return error
    root = apply_proto.ROOT
    command = [
        *(sys.executable, "-m", "PyInstaller"),
        *("--onefile", "--clean", "--noconfirm", "--log-level=WARN"),
        *("--name", NAME),
        # miniaudio needs it, but PyInstaller can't see that
        *("--hidden-import", "_cffi_backend"),
        *("--paths", str(apply_proto.SOURCE_DIR)),
        *("--distpath", str(root / "dist")),
        *("--workpath", str(root / "build")),
        *("--specpath", str(root / "build")),
        str(apply_proto.SOURCE_DIR / "transcription_microphone" / "__main__.py"),
    ]
    if error := subprocess.run(command).returncode:
        return error
    print(f"Built {root / 'dist' / NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
