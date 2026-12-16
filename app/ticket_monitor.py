from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests


PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATION_URL = "https://kyfw.12306.cn/otn/resources/js/framework/station_name.js"
INIT_URL = "https://kyfw.12306.cn/otn/leftTicket/init"
QUERY_BASE = "https://kyfw.12306.cn/otn/"
DEFAULT_UA = "ai-collab-platform/0.4.1 ticket-monitor (personal low-frequency)"
MIN_WATCH_INTERVAL_SECONDS = 30

SEAT_FIELDS: tuple[tuple[int, str], ...] = (
    (20, "优选一等座"),
    (21, "高级软卧"),
    (22, "其他"),
    (23, "软卧"),
    (24, "软座"),
    (25, "特等座"),
    (26, "无座"),
    (27, "硬包"),
    (28, "硬卧"),
    (29, "硬座"),
    (30, "二等座"),
    (31, "一等座"),
    (32, "商务座"),
    (33, "动卧"),
)


class TicketMonitorError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _default_cache_path() -> Path:
    return PROJECT_ROOT / "data" / "cache" / "12306_stations.json"


def _session(session: requests.Session | None = None) -> requests.Session:
    if session is not None:
        return session
    client = requests.Session()
    client.headers.update({"User-Agent": DEFAULT_UA})
    return client


def parse_station_script(script_text: str) -> list[dict[str, str]]:
    match = re.search(r"station_names\s*=\s*'(.*?)'", script_text, re.S)
    if not match:
        raise TicketMonitorError("station_script_invalid", "12306 车站表格式发生变化")
    stations: list[dict[str, str]] = []
    for raw in match.group(1).split("@"):
        parts = raw.split("|")
        if len(parts) < 5 or not parts[1] or not parts[2]:
            continue
        stations.append(
            {
                "short": parts[0].strip(),
                "name": parts[1].strip(),
                "code": parts[2].strip().upper(),
                "pinyin": parts[3].strip().lower(),
                "short_pinyin": parts[4].strip().lower(),
                "city": parts[7].strip() if len(parts) > 7 else "",
            }
        )
    return stations


def load_stations(
    *,
    cache_path: Path | None = None,
    session: requests.Session | None = None,
    refresh: bool = False,
    timeout: int = 15,
) -> list[dict[str, str]]:
    path = cache_path or _default_cache_path()
    if not refresh and path.exists():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(cached, list) and cached:
                return cached
        except (OSError, json.JSONDecodeError):
            pass
    client = _session(session)
    try:
        response = client.get(STATION_URL, timeout=timeout)
    except requests.RequestException as exc:
        if path.exists():
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(cached, list) and cached:
                    return cached
            except (OSError, json.JSONDecodeError):
                pass
        raise TicketMonitorError("network_error", f"读取 12306 车站表失败：{exc}") from exc
    if response.status_code != 200:
        raise TicketMonitorError("station_request_failed", f"12306 车站表返回 HTTP {response.status_code}")
    stations = parse_station_script(response.content.decode("utf-8", errors="replace"))
    if not stations:
        raise TicketMonitorError("station_script_empty", "12306 车站表为空")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(stations, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
    return stations


def resolve_station(
    query: str,
    stations: list[dict[str, str]],
) -> dict[str, str]:
    text = str(query or "").strip()
    if not text:
        raise TicketMonitorError("station_empty", "车站不能为空")
    upper = text.upper().lower()
    exact = [
        item
        for item in stations
        if item["name"] == text
        or item["code"].lower() == upper
        or item["pinyin"] == upper
        or item["short_pinyin"] == upper
    ]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        names = "、".join(item["name"] for item in exact[:8])
        raise TicketMonitorError("station_ambiguous", f"车站“{text}”有多个匹配：{names}")
    partial = [item for item in stations if text in item["name"] or upper in item["pinyin"]]
    if len(partial) == 1:
        return partial[0]
    if partial:
        names = "、".join(item["name"] for item in partial[:12])
        raise TicketMonitorError("station_ambiguous", f"车站“{text}”不唯一，请写完整站名：{names}")
    raise TicketMonitorError("station_not_found", f"找不到车站：{text}")


def search_stations(query: str, stations: list[dict[str, str]], limit: int = 20) -> list[dict[str, str]]:
    text = str(query or "").strip()
    upper = text.upper().lower()
    result = []
    for item in stations:
        if not text or text in item["name"] or upper in item["pinyin"] or upper in item["code"].lower():
            result.append(item)
        if len(result) >= limit:
            break
    return result


def normalize_date(value: str | None) -> str:
    today = date.today()
    text = str(value or "").strip().lower()
    if text in {"", "today", "今天"}:
        target = today
    elif text in {"tomorrow", "明天"}:
        target = today + timedelta(days=1)
    else:
        try:
            target = datetime.strptime(text, "%Y-%m-%d").date()
        except ValueError as exc:
            raise TicketMonitorError("invalid_date", "日期格式应为 YYYY-MM-DD，或写 today / tomorrow") from exc
    delta = (target - today).days
    if delta < 0:
        raise TicketMonitorError("date_in_past", "日期已经过去")
    if delta > 30:
        raise TicketMonitorError("date_too_far", "日期超过 30 天，12306 通常尚未开售")
    return target.isoformat()


def parse_availability(raw: str | None) -> tuple[bool, int | None, str]:
    value = str(raw or "").strip()
    if value in {"", "--", "*", "无"}:
        return False, 0 if value == "无" else None, value
    if value in {"有", "充足", "多"}:
        return True, None, value
    if re.fullmatch(r"\d+", value):
        count = int(value)
        return count > 0, count, value
    return value not in {"停售", "暂停发售"}, None, value


def parse_ticket_row(row: str, station_names: dict[str, str] | None = None) -> dict[str, Any]:
    parts = row.split("|")
    if len(parts) < 36:
        raise TicketMonitorError("ticket_row_invalid", f"余票行字段数量异常：{len(parts)}")
    station_names = station_names or {}
    seats: dict[str, dict[str, Any]] = {}
    available_seats: dict[str, str] = {}
    for index, label in SEAT_FIELDS:
        raw = parts[index] if index < len(parts) else ""
        available, count, text = parse_availability(raw)
        if raw not in {"", "--"}:
            seats[label] = {"raw": raw, "available": available, "count": count}
        if available:
            available_seats[label] = raw
    button_text = parts[1].strip()
    train_code = parts[3].strip()
    return {
        "train_code": train_code,
        "button_text": button_text,
        "can_buy": parts[11].strip() == "Y",
        "waitlist": ("候补" in button_text) or (len(parts) > 37 and parts[37].strip() == "1"),
        "from_station_code": parts[6].strip(),
        "to_station_code": parts[7].strip(),
        "from_station": station_names.get(parts[6].strip(), parts[6].strip()),
        "to_station": station_names.get(parts[7].strip(), parts[7].strip()),
        "depart_time": parts[8].strip(),
        "arrive_time": parts[9].strip(),
        "duration": parts[10].strip(),
        "seats": seats,
        "available_seats": available_seats,
    }


def filter_tickets(
    tickets: list[dict[str, Any]],
    *,
    trains: set[str] | None = None,
    seat_classes: set[str] | None = None,
    include_waitlist: bool = True,
    include_unavailable: bool = False,
    departure_after: str = "",
    departure_before: str = "",
) -> list[dict[str, Any]]:
    train_filter = {item.strip().upper() for item in (trains or set()) if item.strip()}
    seat_filter = {item.strip() for item in (seat_classes or set()) if item.strip()}
    matched: list[dict[str, Any]] = []
    for ticket in tickets:
        if train_filter and str(ticket.get("train_code") or "").upper() not in train_filter:
            continue
        depart = str(ticket.get("depart_time") or "")
        if departure_after and depart < departure_after:
            continue
        if departure_before and depart >= departure_before:
            continue
        available = dict(ticket.get("available_seats") or {})
        selected = {name: value for name, value in available.items() if not seat_filter or name in seat_filter}
        if seat_filter:
            offered = ticket.get("seats") or {}
            waitlist_ok = bool(
                include_waitlist
                and ticket.get("waitlist")
                and any(name in offered for name in seat_filter)
            )
        else:
            waitlist_ok = bool(include_waitlist and ticket.get("waitlist"))
        if selected or waitlist_ok or include_unavailable:
            item = dict(ticket)
            item["matched_seats"] = selected
            matched.append(item)
    return matched


class TicketQueryClient:
    def __init__(
        self,
        session: requests.Session | None = None,
        *,
        timeout: int = 15,
    ) -> None:
        self.session = _session(session)
        self.timeout = timeout
        self.endpoint = ""

    def initialize(self) -> None:
        try:
            response = self.session.get(INIT_URL, timeout=self.timeout)
        except requests.RequestException as exc:
            raise TicketMonitorError("network_error", f"打开 12306 查询页失败：{exc}") from exc
        if response.status_code != 200:
            raise TicketMonitorError("init_failed", f"12306 查询页返回 HTTP {response.status_code}")
        match = re.search(r"CLeftTicketUrl\s*=\s*'([^']+)'", response.text)
        if not match:
            raise TicketMonitorError("endpoint_changed", "12306 查询页结构变化，已停止，不会尝试绕过")
        self.endpoint = match.group(1).strip()
        if not self.endpoint.startswith("leftTicket/"):
            raise TicketMonitorError("endpoint_unexpected", "12306 返回了未知查询入口，已停止")

    def query_raw(self, from_code: str, to_code: str, travel_date: str) -> dict[str, Any]:
        if not self.endpoint:
            self.initialize()
        params = {
            "leftTicketDTO.train_date": travel_date,
            "leftTicketDTO.from_station": from_code,
            "leftTicketDTO.to_station": to_code,
            "purpose_codes": "ADULT",
        }
        try:
            response = self.session.get(
                QUERY_BASE + self.endpoint,
                params=params,
                headers={"Referer": INIT_URL},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise TicketMonitorError("network_error", f"查询余票失败：{exc}") from exc
        if response.status_code in {403, 412, 418, 429}:
            raise TicketMonitorError(
                "rate_limited_or_blocked",
                f"12306 返回 HTTP {response.status_code}，停止本轮查询；不会绕过风控，请稍后手动打开官方页面",
            )
        if response.status_code != 200:
            raise TicketMonitorError("query_failed", f"12306 余票接口返回 HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise TicketMonitorError(
                "query_response_changed",
                "12306 返回的不是余票 JSON（可能尚未开售、需要浏览器验证或接口变化），已停止，不会尝试绕过",
            ) from exc
        if not payload.get("status") or not isinstance(payload.get("data"), dict):
            raise TicketMonitorError("query_rejected", "12306 余票查询被拒绝，请改用官方页面或候补")
        return payload


def official_query_url(from_name: str, to_name: str, travel_date: str) -> str:
    params = {
        "linktypeid": "dc",
        "fs": f"{from_name},{from_name}",
        "ts": f"{to_name},{to_name}",
        "date": travel_date,
        "flag": "N,N,Y",
    }
    return INIT_URL + "?" + urlencode(params)


def check_tickets(
    *,
    from_station: str,
    to_station: str,
    travel_date: str,
    trains: set[str] | None = None,
    seat_classes: set[str] | None = None,
    include_waitlist: bool = True,
    include_unavailable: bool = False,
    include_nearby: bool = False,
    departure_after: str = "",
    departure_before: str = "",
    client: TicketQueryClient | None = None,
    stations: list[dict[str, str]] | None = None,
    cache_path: Path | None = None,
    timeout: int = 15,
) -> dict[str, Any]:
    stations = stations if stations is not None else load_stations(cache_path=cache_path, timeout=timeout)
    from_info = resolve_station(from_station, stations)
    to_info = resolve_station(to_station, stations)
    normalized_date = normalize_date(travel_date)
    query_client = client or TicketQueryClient(timeout=timeout)
    payload = query_client.query_raw(from_info["code"], to_info["code"], normalized_date)
    data = payload.get("data") or {}
    station_names = {item["code"]: item["name"] for item in stations}
    response_map = data.get("map")
    if isinstance(response_map, dict):
        station_names.update({str(key): str(value) for key, value in response_map.items()})
    rows = data.get("result") or []
    all_tickets = [parse_ticket_row(row, station_names) for row in rows]
    if not include_nearby:
        all_tickets = [
            item
            for item in all_tickets
            if item["from_station_code"] == from_info["code"]
            and item["to_station_code"] == to_info["code"]
        ]
    matched = filter_tickets(
        all_tickets,
        trains=trains,
        seat_classes=seat_classes,
        include_waitlist=include_waitlist,
        include_unavailable=include_unavailable,
        departure_after=departure_after,
        departure_before=departure_before,
    )
    return {
        "from": from_info,
        "to": to_info,
        "travel_date": normalized_date,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "official_url": official_query_url(from_info["name"], to_info["name"], normalized_date),
        "total_trains": len(all_tickets),
        "matched_count": len(matched),
        "matched": matched,
    }


def result_fingerprint(result: dict[str, Any]) -> str:
    compact = []
    for item in result.get("matched") or []:
        compact.append(
            {
                "train": item.get("train_code"),
                "button": item.get("button_text"),
                "seats": item.get("matched_seats") or item.get("available_seats"),
                "waitlist": item.get("waitlist"),
            }
        )
    raw = json.dumps(compact, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def format_result_text(result: dict[str, Any]) -> str:
    lines = [
        f"{result['from']['name']} → {result['to']['name']}　{result['travel_date']}　共 {result['total_trains']} 趟，命中 {result['matched_count']} 趟",
        f"官方页面：{result['official_url']}",
    ]
    if not result.get("matched"):
        lines.append("暂无符合条件的余票或候补。")
        return "\n".join(lines)
    for item in result["matched"]:
        seats = "、".join(f"{name}:{value}" for name, value in (item.get("matched_seats") or {}).items())
        if not seats:
            seats = "无可用席别"
        wait = "（可候补）" if item.get("waitlist") else ""
        lines.append(
            f"{item['train_code']} {item['depart_time']} → {item['arrive_time']}（{item['duration']}） {seats}{wait}"
        )
    return "\n".join(lines)


def validate_watch_interval(interval: int) -> int:
    value = int(interval)
    if value < MIN_WATCH_INTERVAL_SECONDS:
        raise TicketMonitorError(
            "interval_too_short",
            f"轮询间隔不能小于 {MIN_WATCH_INTERVAL_SECONDS} 秒，避免给 12306 造成压力",
        )
    if value > 3600:
        raise TicketMonitorError("interval_too_long", "轮询间隔不能超过 3600 秒")
    return value

