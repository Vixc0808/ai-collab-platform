from __future__ import annotations

import unittest
from pathlib import Path

from app.ticket_monitor import (
    TicketMonitorError,
    TicketQueryClient,
    filter_tickets,
    format_result_text,
    normalize_date,
    parse_availability,
    parse_station_script,
    parse_ticket_row,
    resolve_station,
    result_fingerprint,
    validate_watch_interval,
)


def make_ticket_row(
    train_code: str = "G1",
    *,
    button: str = "预订",
    second: str = "有",
    first: str = "无",
    business: str = "3",
    waitlist_flag: str = "0",
) -> str:
    parts = [""] * 59
    parts[1] = button
    parts[2] = "240000G100"
    parts[3] = train_code
    parts[4] = "VNP"
    parts[5] = "AOH"
    parts[6] = "VNP"
    parts[7] = "AOH"
    parts[8] = "06:30"
    parts[9] = "11:24"
    parts[10] = "04:54"
    parts[11] = "Y"
    parts[26] = "无"
    parts[30] = second
    parts[31] = first
    parts[32] = business
    parts[37] = waitlist_flag
    return "|".join(parts)


class FakeResponse:
    def __init__(self, status_code: int, payload=None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeSession:
    def __init__(self) -> None:
        self.headers = {}
        self.calls: list[dict] = []

    def get(self, url: str, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if "leftTicket/init" in url:
            return FakeResponse(200, text="var CLeftTicketUrl = 'leftTicket/queryG';")
        if "leftTicket/queryG" in url:
            return FakeResponse(
                200,
                payload={
                    "status": True,
                    "httpstatus": 200,
                    "data": {"result": [make_ticket_row()]},
                },
            )
        return FakeResponse(404)


class TicketMonitorTests(unittest.TestCase):
    def test_parse_station_script_and_resolve(self) -> None:
        script = "var station_names ='@bjn|北京南|VNP|beijingnan|bjn|0|0357|北京|||@bjx|北京西|BXP|beijingxi|bjx|0|0357|北京|||@shh|上海虹桥|AOH|shanghaihongqiao|shh|0|0712|上海|||';"
        stations = parse_station_script(script)
        self.assertEqual(3, len(stations))
        self.assertEqual("VNP", resolve_station("北京南", stations)["code"])
        self.assertEqual("AOH", resolve_station("shh", stations)["code"])
        with self.assertRaises(TicketMonitorError) as context:
            resolve_station("北京", stations)
        self.assertEqual("station_ambiguous", context.exception.code)

    def test_parse_availability_and_ticket_row(self) -> None:
        self.assertEqual((True, None, "有"), parse_availability("有"))
        self.assertEqual((True, 13, "13"), parse_availability("13"))
        self.assertEqual((False, 0, "无"), parse_availability("无"))
        ticket = parse_ticket_row(make_ticket_row(), {"VNP": "北京南", "AOH": "上海虹桥"})
        self.assertEqual("G1", ticket["train_code"])
        self.assertEqual("北京南", ticket["from_station"])
        self.assertEqual("上海虹桥", ticket["to_station"])
        self.assertIn("二等座", ticket["available_seats"])
        self.assertIn("商务座", ticket["available_seats"])
        self.assertNotIn("一等座", ticket["available_seats"])

    def test_filter_by_train_seat_and_waitlist(self) -> None:
        g1 = parse_ticket_row(make_ticket_row("G1"))
        g3 = parse_ticket_row(make_ticket_row("G3", second="无", first="无", business="无"))
        g5 = parse_ticket_row(make_ticket_row("G5", button="候补", second="无", first="无", business="无", waitlist_flag="1"))
        tickets = [g1, g3, g5]
        matched = filter_tickets(
            tickets,
            trains={"G1", "G3", "G5"},
            seat_classes={"二等座"},
            include_waitlist=False,
        )
        self.assertEqual(["G1"], [item["train_code"] for item in matched])
        waitlisted = filter_tickets(tickets, seat_classes={"二等座"}, include_waitlist=True)
        self.assertEqual(["G1", "G5"], [item["train_code"] for item in waitlisted])
        unavailable = filter_tickets(tickets, include_unavailable=True)
        self.assertEqual(3, len(unavailable))

    def test_query_client_reads_public_endpoint_and_does_not_retry_blocks(self) -> None:
        session = FakeSession()
        client = TicketQueryClient(session=session)  # type: ignore[arg-type]
        payload = client.query_raw("VNP", "AOH", "2026-12-20")
        self.assertTrue(payload["status"])
        self.assertEqual("leftTicket/queryG", client.endpoint)
        self.assertTrue(session.calls[1]["url"].endswith("/leftTicket/queryG"))
        self.assertEqual("VNP", session.calls[1]["params"]["leftTicketDTO.from_station"])

        blocked_session = FakeSession()
        original_get = blocked_session.get

        def blocked_get(url: str, **kwargs):
            blocked_session.calls.append({"url": url, **kwargs})
            if "leftTicket/init" in url:
                return FakeResponse(200, text="var CLeftTicketUrl = 'leftTicket/queryG';")
            return FakeResponse(403, text="blocked")

        blocked_session.get = blocked_get  # type: ignore[method-assign]
        blocked_client = TicketQueryClient(session=blocked_session)  # type: ignore[arg-type]
        with self.assertRaises(TicketMonitorError) as context:
            blocked_client.query_raw("VNP", "AOH", "2026-12-20")
        self.assertEqual("rate_limited_or_blocked", context.exception.code)
        self.assertEqual(2, len(blocked_session.calls))

    def test_interval_guard_and_fingerprint(self) -> None:
        self.assertEqual(60, validate_watch_interval(60))
        with self.assertRaises(TicketMonitorError):
            validate_watch_interval(5)
        result = {
            "from": {"name": "北京南"},
            "to": {"name": "上海虹桥"},
            "travel_date": "2026-12-20",
            "total_trains": 1,
            "matched_count": 1,
            "official_url": "https://kyfw.12306.cn/otn/leftTicket/init",
            "matched": [{
                "train_code": "G1", "button_text": "预订", "depart_time": "06:30",
                "arrive_time": "11:24", "duration": "04:54",
                "matched_seats": {"二等座": "有"}, "waitlist": False,
            }],
        }
        self.assertEqual(result_fingerprint(result), result_fingerprint(result))
        self.assertIn("G1", format_result_text(result))
        self.assertTrue(normalize_date("today"))


if __name__ == "__main__":
    unittest.main()
