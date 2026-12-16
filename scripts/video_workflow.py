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
    parser = argparse.ArgumentParser(description="本地视频工作流：探测、ffmpeg/auto-editor 粗剪、无损切段、精剪交接。默认只预演。")
    sub = parser.add_subparsers(dest="action", required=True)

    def common(command: argparse.ArgumentParser) -> None:
        command.add_argument("input", help="源视频或音频路径（只读）")
        command.add_argument("--output-dir", default=str(PROJECT_ROOT / "data" / "runs" / "cli" / "video_workflow"))
        command.add_argument("--execute", action="store_true", help="真正写出媒体副本；不加则只预演/生成计划")

    common(sub.add_parser("probe", help="读取视频/音频元数据"))

    rough = sub.add_parser("rough-cut", help="按静音、手动片段或场景检测生成粗剪")
    common(rough)
    rough.add_argument("--mode", choices=["silence", "manual", "scenes"], default="silence")
    rough.add_argument("--noise-db", type=float, default=-30.0)
    rough.add_argument("--min-silence", type=float, default=1.0)
    rough.add_argument("--min-clip", type=float, default=0.4)
    rough.add_argument("--clips", default="", help="manual 模式用，例如 0-3,5-8 或 00:00:01-00:00:04")
    rough.add_argument("--threshold", type=float, default=0.3, help="scenes 模式阈值")

    auto_cut = sub.add_parser("auto-cut", help="用 auto-editor 自动识别静音并粗剪，可导出 Shotcut/Kdenlive/EDL")
    common(auto_cut)
    auto_cut.add_argument("--edit", default="audio", help="auto-editor edit 表达式，默认 audio")
    auto_cut.add_argument("--margin", default="0.2s")
    auto_cut.add_argument("--smooth", default="0.2s,0.1s")
    auto_cut.add_argument("--export", choices=["", "shotcut", "kdenlive", "edl"], default="")

    lossless = sub.add_parser("lossless-cut", help="流复制无损切段（关键帧对齐）")
    common(lossless)
    lossless.add_argument("--start", required=True, help="开始时间，如 00:00:03.5")
    lossless.add_argument("--end", required=True, help="结束时间")

    refine = sub.add_parser("refine-handoff", help="生成 Shotcut/Kdenlive 精剪交接包和 EDL")
    common(refine)
    refine.add_argument("--rough-cut", default="", help="粗剪结果路径（可选）")
    refine.add_argument("--clips", default="", help="手动保留片段，用于生成 EDL")
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    params: dict[str, object] = {}
    if args.action == "rough-cut":
        params = {
            "mode": args.mode, "noise_db": args.noise_db, "min_silence": args.min_silence,
            "min_clip": args.min_clip, "clips": args.clips, "threshold": args.threshold,
        }
    elif args.action == "auto-cut":
        params = {
            "edit": args.edit, "margin": args.margin, "smooth": args.smooth, "export": args.export,
        }
    elif args.action == "lossless-cut":
        params = {"start": args.start, "end": args.end}
    elif args.action == "refine-handoff":
        params = {"rough_cut_path": args.rough_cut, "clips": args.clips}
    try:
        result = execute_media_action(
            "video_edit", args.action, args.input, args.output_dir,
            params=params, execute=bool(args.execute),
        )
    except WorkflowError as exc:
        print(json.dumps({"ok": False, "error_type": exc.code, "message": exc.message}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
