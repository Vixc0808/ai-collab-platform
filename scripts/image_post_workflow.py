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
    parser = argparse.ArgumentParser(description="本地图像后期：检查、尺寸/格式转换、可选去背景和 AI 放大。默认只预演。")
    sub = parser.add_subparsers(dest="action", required=True)
    for name, help_text in (
        ("inspect", "检查图片与可选工具"),
        ("convert", "转换格式/尺寸（原图不变）"),
        ("remove-bg", "用 rembg 去背景（需已安装）"),
        ("upscale", "用本地 Upscayl/realesrgan 放大（需已安装）"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("input", help="源图片路径（只读）")
        command.add_argument("--output-dir", default=str(PROJECT_ROOT / "data" / "runs" / "cli" / "image_post_workflow"))
        command.add_argument("--execute", action="store_true", help="真正写出副本；不加则只预演")
        if name == "convert":
            command.add_argument("--format", default="png", choices=["png", "jpg", "webp"])
            command.add_argument("--width", type=int, default=0)
            command.add_argument("--height", type=int, default=0)
            command.add_argument("--fit", default="keep", choices=["keep", "contain", "cover", "stretch"])
            command.add_argument("--quality", type=int, default=90)
        if name == "upscale":
            command.add_argument("--scale", type=int, default=2)
            command.add_argument("--model-dir", default="")
            command.add_argument("--model-name", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    params: dict[str, object] = {}
    if args.action == "convert":
        params = {
            "format": args.format, "width": args.width or "", "height": args.height or "",
            "fit": args.fit, "quality": args.quality,
        }
    elif args.action == "upscale":
        params = {"scale": args.scale, "model_dir": args.model_dir, "model_name": args.model_name}
    try:
        result = execute_media_action(
            "image_post", args.action, args.input, args.output_dir,
            params=params, execute=bool(args.execute),
        )
    except WorkflowError as exc:
        print(json.dumps({"ok": False, "error_type": exc.code, "message": exc.message}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
