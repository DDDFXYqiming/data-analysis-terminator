"""从 FastAPI 导出 OpenAPI 定义及前端 TypeScript 类型。"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "web" / "openapi.json"
OUT_PATH = ROOT / "web" / "src" / "api-types.gen.ts"


def dump_spec() -> dict:
    """把 FastAPI 的 OpenAPI 文档导出来（不需要起服务）。"""
    sys.path.insert(0, str(ROOT / "src"))
    from terminator.api.app import app  # noqa: PLC0415  —— 需要先插入 sys.path

    return app.openapi()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--spec-only",
        action="store_true",
        help="只导出 openapi.json，不生成 TS",
    )
    args = parser.parse_args()

    spec = dump_spec()
    SPEC_PATH.parent.mkdir(parents=True, exist_ok=True)
    SPEC_PATH.write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"spec -> {SPEC_PATH.relative_to(ROOT)}  ({len(spec['paths'])} paths, "
          f"{len(spec.get('components', {}).get('schemas', {}))} schemas)")

    if args.spec_only:
        return 0

    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if not npx:
        print("找不到 npx —— 装 Node 之后再跑，或手工执行：", file=sys.stderr)
        print(f"  npx openapi-typescript {SPEC_PATH} -o {OUT_PATH}", file=sys.stderr)
        return 1

    cmd = [npx, "-y", "openapi-typescript@7", str(SPEC_PATH), "-o", str(OUT_PATH)]
    print("running:", " ".join(cmd))
    result = subprocess.run(cmd, cwd=str(ROOT / "web"), text=True)
    if result.returncode != 0:
        print("openapi-typescript 失败", file=sys.stderr)
        return result.returncode

    print(f"types -> {OUT_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
