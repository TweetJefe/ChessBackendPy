"""Generate checked-in gRPC bindings using the project's locked grpcio-tools."""

from pathlib import Path

import grpc_tools
from grpc_tools import protoc

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
OUTPUT = ROOT / "src"
INCLUDE = Path(grpc_tools.__file__).resolve().parent / "_proto"


def main() -> None:
    package = OUTPUT / "cg_backend" / "v1"
    package.mkdir(parents=True, exist_ok=True)
    result = protoc.main(
        [
            "grpc_tools.protoc",
            f"-I{CONTRACTS}",
            f"-I{INCLUDE}",
            f"--python_out={OUTPUT}",
            f"--grpc_python_out={OUTPUT}",
            str(CONTRACTS / "cg_backend" / "v1" / "match_results.proto"),
        ]
    )
    if result:
        raise SystemExit(result)


if __name__ == "__main__":
    main()
