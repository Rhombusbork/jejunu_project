"""나머지 시험 (12/31): 분류, 겹친 글, 링크, 학사일정, 학식, 버스, 달력 파일. 인터넷에 요청하지 않는다."""
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bus
import check
import collect

SITE = json.loads((collect.ROOT / "site" / "data" / "config.json").read_text(encoding="utf-8"))
DAY = date(2026, 12, 31)


def post(iid, title, day="2026-12-30", **kw):
    sid, n = iid.split(":")[0], iid.split(":")[-1]
    return dict({"id": iid, "source": sid, "source_name": sid, "title": title, "date": day, "category": None, "dept_board": None,
                 "url": f"https://example.com/n.htm?act=view&seq={n}", "deadline": None, "deadline_src": None, "also_posted": [],
                 "first_seen": day + "T09:00:00+09:00"}, **kw)


def cats(title, source="jnu", category="일반"):
    it = post(source + ":1", title, category=category)
    return {c["id"] for c in SITE["categories"] if collect.cat_match(c, it, SITE)}


class Category(unittest.TestCase):
    def test_general_posts(self):
        for title, want in [("사업단 실장 개방형 공개모집 공고", "staff"), ("직장어린이집 신입원아 모집 공고", "staff"),
                            ("[1.4.부터 모집] 입주학생(재학생) 모집 안내", "dorm"), ("대학 연합 창업경진대회 개최 안내", "program"),
                            ("지역 산업 창업 아이디어 공모", "program"), ("세계석학 초청강연 안내", "program"),
                            ("국가근로 장학생 모집", "scholar"), ("서포터즈 모집 안내", "program"), ("급수관 공사 일정 알림", "general")]:
            with self.subTest(title):
                self.assertIn(want, cats(title))

    def test_contest_and_online(self):
        self.assertIn("contest", cats("창업 아이디어 공모 안내"))
        self.assertIn("contest", cats("대학 연합 창업경진대회"))
        self.assertNotIn("contest", cats("학생단체 명의의 대외활동 관련 유의사항 안내"))
        self.assertNotIn("edu", cats("원격교육원 국가근로 장학생 모집"))
        self.assertIn("edu", cats("온라인 교육 과정 수강 안내"))
        self.assertIn("edu", cats("원격 강의 수강생 모집"))


class Dupes(unittest.TestCase):
    def left(self, *items):
        return [i["id"] for i in collect.merge_dupes(list(items), {})]

    def test_repost_same_board(self):
        a, b = post("jnu:11", "아이디어톤 참가자 모집!"), post("jnu:12", "아이디어톤 참가자 모집!")
        self.assertEqual(self.left(b, a), ["jnu:12"])
        self.assertEqual(self.left(a, b), ["jnu:12"])
        self.assertEqual(len(self.left(b, post("jnu:9", "아이디어톤 참가자 모집!", "2026-12-20"))), 2)      # 열흘 뒤는 새 모집일 수 있다
        self.assertEqual(len(self.left(b, post("jnu:13", "아이디어톤 참가자 추가 모집!"))), 2)

    def test_repost_other_department_stays(self):
        a = post("dept:mls:1", "졸업 안내", dept_board="https://mls.example.kr/")
        b = post("dept:abs:2", "졸업 안내", dept_board="https://abs.example.kr/")
        c = post("dept:mls:3", "졸업 안내", dept_board="https://mls.example.kr/")
        self.assertEqual(sorted(self.left(a, b, c)), ["dept:abs:2", "dept:mls:3"])

    def test_dated_notes_in_brackets(self):
        n = collect.norm_title
        self.assertEqual(n("[1.4.부터 모집] 입주학생 모집 안내"), n("입주학생 모집 안내 [1.4.부터 모집]"))
        self.assertEqual(n("[12.21.모집] 입주학생 3차 모집"), n("[12.22. 09:05 기준] 입주학생 3차 모집"))
        self.assertNotEqual(n("[추가모집] 입주학생 모집"), n("입주학생 모집"))
        self.assertNotEqual(n("참가자 모집(~12.6.)"), n("참가자 모집(~12.16.)"))


class Item(unittest.TestCase):
    def test_link_must_be_the_post(self):
        ok, off = post("jnu:285", "가"), dict(post("jnu:286", "나"), url="https://example.com/n.htm?act=view&seq=2860")
        keep, bad = check.check_items([ok, off], collect.deadline_from_title, collect.NOW)
        self.assertEqual([i["id"] for i in keep], ["jnu:285"])
        self.assertEqual(bad[0][3], "링크가 다른 글임")

    def test_unseen_characters(self):
        keep, _ = check.check_items([post("jnu:1", "홍보대사 \ufeff모집\u200b \x0b안내")], collect.deadline_from_title, collect.NOW)
        self.assertEqual(keep[0]["title"], "홍보대사 모집 안내")


class Academic(unittest.TestCase):
    def read(self, line, year=2027):
        with contextlib.redirect_stderr(io.StringIO()):
            return [(e["start"], e["end"]) for e in collect.parse_academic(f"<div id='sub-main-contents'><p>{line}</p><p>일정</p></div>", year)]

    def test_weekday(self):
        self.assertEqual(self.read("01.04(월) ~ 01. 06(수)"), [("2027-01-04", "2027-01-06")])
        self.assertEqual(self.read("12.28(월) ~ 01. 18(월)", 2026), [("2026-12-28", "2027-01-18")])
        self.assertEqual(self.read("12.28(월) ~ 01. 18(월)", 2027), [("2026-12-28", "2027-01-18")])   # 새해 페이지에 남은 작년 일정
        self.assertEqual(self.read("01.05(월)"), [])

    def test_few_events_at_new_year_is_not_a_failure(self):
        ev = lambda y, n: [{"start": f"{y}-02-{i + 1:02d}", "end": f"{y}-02-{i + 1:02d}", "title": str(i)} for i in range(n)]
        old = {"events": ev(2026, 28) + ev(2027, 8)}
        self.assertFalse(collect.acad_short(ev(2027, 8), old, 2027))      # 새해 첫날: 학교가 아직 8건만 올림
        self.assertFalse(collect.acad_short(ev(2027, 1), None, 2027))     # 지난 기록이 없음
        self.assertTrue(collect.acad_short([], old, 2027))                # 구조가 바뀌어 하나도 못 읽음
        self.assertTrue(collect.acad_short(ev(2027, 2), old, 2027))       # 갑자기 줄어듦
        self.assertTrue(collect.acad_short(ev(2026, 9) + ev(2027, 8), old, 2026))   # 다음 해 건수로 메워지지 않음


class Meals(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(collect, "TODAY", DAY)
        p.start()
        self.addCleanup(p.stop)

    def test_weekday(self):
        rows = "".join(f"<tr><th>{h}</th><td>밥</td></tr>" for h in ("12/31 (목)", "01/01 (금)", "01/02 (금)"))
        page = f"<table><caption>백두관 식단</caption><thead><tr><th>날짜</th><th>중식</th></tr></thead><tbody>{rows}</tbody></table>"
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sorted(collect.parse_meals(page, {"label": "백두관"}, 2026)), ["2026-12-31", "2027-01-01"])

    def test_morning_table_must_match_its_date(self):
        page = "<p>천원의 아침밥</p><table><tr><td>일( 12/27)</td><td>월( 28일)</td></tr><tr><td><p>밥</p></td><td><p>국</p></td></tr></table>"
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sorted(collect.parse_chef_morning(page, date(2026, 12, 27))), ["2026-12-27", "2026-12-28"])
            self.assertEqual(collect.parse_chef_morning(page, date(2026, 12, 28)), {})

    def test_this_week_stays_when_page_moves_on(self):
        old = {d: ["옛"] for d in ("2026-12-25", "2026-12-30", "2026-12-31", "2027-01-01")}
        new = {"2027-01-04": ["새"]}
        self.assertEqual(sorted(collect.keep_week(new, old)), ["2026-12-30", "2026-12-31", "2027-01-01", "2027-01-04"])
        self.assertEqual(sorted(collect.keep_week({"2026-12-28": ["새"]}, old)), ["2026-12-28"])     # 같은 주면 새 표가 맞다

    def test_far_dates(self):
        self.assertEqual(sorted(collect.near_days({"2026-12-31": 1, "2027-01-08": 1, "2027-03-01": 1, "2026-11-01": 1})), ["2026-12-31", "2027-01-08"])


    def test_day_words(self):
        with contextlib.redirect_stderr(io.StringIO()):
            for text, ok in [("12월 31일(목)", True), ("12월 31일(금)", False), ("목( 31일)", True), ("일( 12/31)", False), ("12/31", True), ("12월 31일", True)]:
                self.assertEqual(collect.right_day(DAY, text, "시험"), ok, text)


class Bus(unittest.TestCase):
    def test_times(self):
        self.assertTrue(bus.valid({"A_regular": ["08:05", "18:40"], "B_season": []}))
        for bad in (["08:05", "25:10"], ["08:05", "07:50"], ["08:05", "08:05"], ["8:5"]):
            self.assertFalse(bus.valid({"A_regular": bad}), bad)


class Calendar(unittest.TestCase):
    def test_ics_and_rss(self):
        far = (collect.TODAY + timedelta(days=9)).isoformat()
        it = post("jnu:7", "가" * 70 + ", 모집; <안내> & 첨부", deadline=far, deadline_src="field")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(collect, "OUT_DIRS", [Path(tmp)]), contextlib.redirect_stdout(io.StringIO()):
            (Path(tmp) / "feeds").mkdir()
            (Path(tmp) / "feeds" / "dept-old.xml").write_text("<rss><channel><title>제주대 모아보기 · 옛 &amp; 학과</title><item>마감</item></channel></rss>", encoding="utf-8")
            collect.write_feeds([it], {"source": "https://example.com", "events": [{"start": far, "end": far, "title": "종강"}]}, SITE, [])
            old = (Path(tmp) / "feeds" / "dept-old.xml").read_text(encoding="utf-8")
            raw, rss = (Path(tmp) / "feeds" / "deadlines.ics").read_bytes(), (Path(tmp) / "feeds" / "all.xml").read_text(encoding="utf-8")
        self.assertNotIn("마감", old)
        self.assertIn("옛 &amp; 학과</title>", old)
        self.assertTrue(raw.endswith(b"END:VCALENDAR\r\n"))
        lines = raw.split(b"\r\n")
        self.assertLessEqual(max(map(len, lines)), 75)
        for line in lines:
            line.decode("utf-8")                    # 글자 가운데서 끊기지 않음
        text = re.sub(r"\r\n ", "", raw.decode("utf-8"))
        self.assertIn("SUMMARY:[마감] " + "가" * 70 + "\\, 모집\\; <안내> & 첨부\r\n", text)
        self.assertEqual(text.count("BEGIN:VEVENT"), 2)
        import xml.etree.ElementTree as ET
        self.assertEqual(ET.fromstring(rss.encode()).find("channel/item/title").text, it["title"])


if __name__ == "__main__":
    unittest.main()
