from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import webbrowser
from datetime import datetime
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.ticket_monitor import (  # noqa: E402
    MIN_WATCH_INTERVAL_SECONDS,
    TicketMonitorError,
    check_tickets,
    format_result_text,
    load_stations,
    result_fingerprint,
    search_stations,
    validate_watch_interval,
)


def _split_csv(value: str | None) -> set[str]:
    return {item.strip() for item in str(value or "").replace("，", ",").split(",") if item.strip()}


def _hhmm(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if not match:
        raise TicketMonitorError("invalid_time", f"时间格式应为 HH:MM：{text}")
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        raise TicketMonitorError("invalid_time", f"时间无效：{text}")
    return f"{hour:02d}:{minute:02d}"


def _common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--from", dest="from_station", required=True, help="出发站，例如 北京南")
    parser.add_argument("--to", dest="to_station", required=True, help="到达站，例如 上海虹桥")
    parser.add_argument("--date", default="today", help="乘车日期：YYYY-MM-DD / today / tomorrow")
    parser.add_argument("--trains", default="", help="只看这些车次，用逗号分隔，例如 G1,G3")
    parser.add_argument("--seats", default="", help="只看这些席别，例如 二等座,一等座,商务座")
    parser.add_argument("--no-waitlist", action="store_true", help="不把可候补车次算作命中")
    parser.add_argument("--all", dest="include_unavailable", action="store_true", help="连无票车次也列出")
    parser.add_argument("--include-nearby", action="store_true", help="包含 12306 返回的同城其他车站")
    parser.add_argument("--after", default="", help="只看该时刻之后发车，例如 12:00")
    parser.add_argument("--before", default="", help="只看该时刻之前发车（不含），例如 18:00")
    parser.add_argument("--timeout", type=int, default=15, help="单次 HTTP 超时秒数")
    parser.add_argument("--cache", default="", help="车站表缓存 JSON 路径（可选）")
    parser.add_argument("--json", action="store_true", help="只输出 JSON")
    parser.add_argument("--beep", action="store_true", help="命中时播放系统提示音")
    parser.add_argument("--open-on-hit", action="store_true", help="命中时打开 12306 官方页面（不自动下单）")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="12306 公开余票低频监控与提醒：不登录、不绕过验证码、不自动下单付款。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="查询一次")
    _common_arguments(check)

    watch = sub.add_parser("watch", help="低频轮询，命中后提醒/打开官方页面")
    _common_arguments(watch)
    watch.add_argument("--interval", type=int, default=60, help=f"轮询间隔秒数，最少 {MIN_WATCH_INTERVAL_SECONDS} 秒，默认 60")
    watch.add_argument("--max-rounds", type=int, default=0, help="最多轮询次数，0 表示不限")
    watch.add_argument("--duration-minutes", type=float, default=0, help="最长运行分钟数，0 表示不限")
    watch.add_argument("--stop-on-hit", action="store_true", help="第一次命中并提醒后退出")
    watch.add_argument(
        "--output-dir",
        default=str(PROJECT_ROOT / "data" / "runs" / "ticket_monitor"),
        help="命中时保存 JSON 的目录",
    )

    stations = sub.add_parser("stations", help="搜索车站电报码")
    stations.add_argument("query", nargs="?", default="", help="站名或拼音关键字")
    stations.add_argument("--limit", type=int, default=20)
    stations.add_argument("--timeout", type=int, default=15)
    stations.add_argument("--cache", default="")
    stations.add_argument("--refresh", action="store_true")
    stations.add_argument("--json", action="store_true")
    return parser


def _beep() -> None:
    if os.name == "nt":
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception:
            pass


def _save_hit(result: dict, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = output_dir / f"ticket_hit_{result['travel_date']}_{stamp}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _check(args: argparse.Namespace, client=None) -> dict:
    cache_path = Path(args.cache) if args.cache else None
    return check_tickets(
        from_station=args.from_station,
        to_station=args.to_station,
        travel_date=args.date,
        trains=_split_csv(args.trains),
        seat_classes=_split_csv(args.seats),
        include_waitlist=not args.no_waitlist,
        include_unavailable=args.include_unavailable,
        include_nearby=args.include_nearby,
        departure_after=_hhmm(args.after),
        departure_before=_hhmm(args.before),
        cache_path=cache_path,
        timeout=args.timeout,
        client=client,
    )


def _handle_hit(args: argparse.Namespace, result: dict, *, save_dir: Path | None = None) -> None:
    if args.beep:
        _beep()
    if args.open_on_hit:
        webbrowser.open(result["official_url"])
    if save_dir is not None:
        saved = _save_hit(result, save_dir)
        if not args.json:
            print(f"已保存：{saved}", flush=True)


def run_check(args: argparse.Namespace) -> int:
    result = _check(args)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_result_text(result))
    if result.get("matched"):
        _handle_hit(args, result)
    return 0


def run_watch(args: argparse.Namespace) -> int:
    interval = validate_watch_interval(args.interval)
    output_dir = Path(args.output_dir)
    started = time.monotonic()
    rounds = 0
    last_fingerprint = ""
    while True:
        rounds += 1
        result = _check(args)
        fingerprint = result_fingerprint(result)
        hit = bool(result.get("matched"))
        is_new_hit = hit and fingerprint != last_fingerprint
        if args.json:
            print(json.dumps(result, ensure_ascii=False), flush=True)
        else:
            now = datetime.now().strftime("%H:%M:%S")
            if hit and is_new_hit:
                print(f"[{now}] 命中新结果！", flush=True)
                print(format_result_text(result), flush=True)
            elif hit:
                print(f"[{now}] 结果未变化：命中 {result['matched_count']} 趟", flush=True)
            else:
                print(f"[{now}] 暂无命中（共 {result['total_trains']} 趟）", flush=True)
        if is_new_hit:
            _handle_hit(args, result, save_dir=output_dir)
            last_fingerprint = fingerprint
            if args.stop_on_hit:
                return 0
        if args.max_rounds and rounds >= args.max_rounds:
            return 0
        if args.duration_minutes and (time.monotonic() - started) >= args.duration_minutes * 60:
            return 0
        time.sleep(interval)


def run_stations(args: argparse.Namespace) -> int:
    cache_path = Path(args.cache) if args.cache else None
    stations = load_stations(
        cache_path=cache_path,
        refresh=args.refresh,
        timeout=args.timeout,
    )
    matches = search_stations(args.query, stations, limit=args.limit)
    if args.json:
        print(json.dumps(matches, ensure_ascii=False, indent=2))
    else:
        for item in matches:
            print(f"{item['name']}\t{item['code']}\t{item['pinyin']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        if args.command == "check":
            return run_check(args)
        if args.command == "watch":
            return run_watch(args)
        if args.command == "stations":
            return run_stations(args)
    except TicketMonitorError as exc:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error_type": exc.code, "message": exc.message}, ensure_ascii=False, indent=2))
        else:
            print(f"错误：{exc.message}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n已手动停止。", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
