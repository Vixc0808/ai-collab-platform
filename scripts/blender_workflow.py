from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.media_workflows import WorkflowError, execute_media_action  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Blender 本地自动化：检查版本、在工程副本上做多角度渲染。")
    sub = parser.add_subparsers(dest="action", required=True)
    inspect = sub.add_parser("inspect", help="检查 Blender 版本（可带 .blend 文件）")
    inspect.add_argument("input", nargs="?", default="")
    inspect.add_argument("--output-dir", default=str(PROJECT_ROOT / "data" / "runs" / "cli" / "blender_workflow"))
    inspect.add_argument("--execute", action="store_true")
    render = sub.add_parser("render-views", help="复制 .blend 副本并渲染 5 个自检视角")
    render.add_argument("input", help=".blend 工程路径（只读）")
    render.add_argument("--output-dir", default=str(PROJECT_ROOT / "data" / "runs" / "cli" / "blender_workflow"))
    render.add_argument("--execute", action="store_true", help="真正后台渲染；不加只写计划与工作副本")
    render.add_argument("--resolution", type=int, default=640)
    render.add_argument("--samples", type=int, default=8)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    params = {"resolution": getattr(args, "resolution", 640), "samples": getattr(args, "samples", 8)}
    try:
        result = execute_media_action(
            "blender_task", args.action, args.input or None, args.output_dir,
            params=params, execute=bool(args.execute),
        )
    except WorkflowError as exc:
        print(json.dumps({"ok": False, "error_type": exc.code, "message": exc.message}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
