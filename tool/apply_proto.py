"""Generates the Python code for the protos in local-dev/proto

Run it after cloning, and again whenever a .proto file changes.
"""

import shutil
import sys
from importlib.resources import files
from pathlib import Path

from grpc_tools import protoc

ROOT = Path(__file__).resolve().parent.parent
PROTO_DIR = ROOT / "local-dev" / "proto"
SOURCE_DIR = ROOT / "src"
# The generated code imports itself as cvc.transcription, so it can't be moved
GENERATED_DIR = SOURCE_DIR / "cvc"


def main() -> int:
    protos = sorted(str(proto) for proto in PROTO_DIR.rglob("*.proto"))
    if not protos:
        print("There are no protos. Run: git submodule update --init", file=sys.stderr)
        return 1

    # Remove the old generated code
    shutil.rmtree(GENERATED_DIR, ignore_errors=True)
    return protoc.main(
        [
            "protoc",
            f"--proto_path={PROTO_DIR}",
            f"--proto_path={files('grpc_tools') / '_proto'}",
            f"--python_out={SOURCE_DIR}",
            f"--pyi_out={SOURCE_DIR}",
            f"--grpc_python_out={SOURCE_DIR}",
            *protos,
        ]
    )


if __name__ == "__main__":
    sys.exit(main())
