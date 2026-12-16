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
    parser = argparse.ArgumentParser(description="本地字幕工作流：抽音轨、转写、校对、封装、配音。默认只预演。")
    sub = parser.add_subparsers(dest="action", required=True)

    def common(command: argparse.ArgumentParser, help_text: str) -> None:
        command.add_argument("input", help=help_text)
        command.add_argument("--output-dir", default=str(PROJECT_ROOT / "data" / "runs" / "cli" / "subtitle_workflow"))
        command.add_argument("--execute", action="store_true", help="真正执行；不加则只生成计划")

    common(sub.add_parser("extract-audio", help="提取 16k 单声道音轨"), "视频或音频路径")

    transcribe = sub.add_parser("transcribe", help="用 faster-whisper 转写并输出 SRT/JSON")
    common(transcribe, "视频或音频路径")
    transcribe.add_argument("--model-dir", default="", help="本地 Whisper 模型目录（推荐）")
    transcribe.add_argument("--model-size", default="small", help="模型大小；未找到本地缓存时不会自动下载")
    transcribe.add_argument("--language", default="zh")
    transcribe.add_argument("--device", default="cpu")
    transcribe.add_argument("--compute-type", default="int8")
    transcribe.add_argument("--allow-download", action="store_true", help="明确允许下载模型权重，仅配合 --execute 生效")

    validate = sub.add_parser("validate", help="检查 SRT 时间轴、重叠和过长行")
    common(validate, "SRT 字幕路径")
    validate.add_argument("--max-chars", type=int, default=24)

    glossary = sub.add_parser("apply-glossary", help="按术语表生成校对版 SRT")
    common(glossary, "SRT 字幕路径")
    glossary.add_argument("--glossary", required=True, help="术语表路径：JSON 对象或每行“原词=替换词”")

    mux = sub.add_parser("mux-subtitle", help="封装软字幕或烧录硬字幕")
    common(mux, "视频路径")
    mux.add_argument("--subtitle-path", required=True)
    mux.add_argument("--mode", choices=["soft", "burn"], default="soft")

    common(sub.add_parser("dub-plan", help="整理配音稿并检查语速"), "SRT 字幕路径")

    tts = sub.add_parser("tts", help="用 Windows 本机系统语音离线配音（不克隆声音）")
    common(tts, "SRT 字幕路径")
    tts.add_argument("--voice", default="")
    tts.add_argument("--video", default="", help="可选：把时间轴配音替换到视频副本")
    tts.add_argument("--rate", type=int, default=0, help="系统语音语速 -10 到 10")
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    template = "subtitle_workflow"
    params: dict[str, object] = {}
    if args.action == "transcribe":
        params = {
            "model_dir": args.model_dir, "model_size": args.model_size, "language": args.language,
            "device": args.device, "compute_type": args.compute_type, "allow_download": args.allow_download,
        }
    elif args.action == "validate":
        params = {"max_chars": args.max_chars}
    elif args.action == "apply-glossary":
        params = {"glossary": args.glossary}
    elif args.action == "mux-subtitle":
        params = {"subtitle_path": args.subtitle_path, "mode": args.mode}
    elif args.action == "tts":
        params = {"voice": args.voice, "video_path": args.video, "rate": args.rate}
    try:
        result = execute_media_action(
            template, args.action, args.input, args.output_dir,
            params=params, execute=bool(args.execute),
        )
    except WorkflowError as exc:
        print(json.dumps({"ok": False, "error_type": exc.code, "message": exc.message}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
