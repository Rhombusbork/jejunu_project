"""저장 전 검사(check.py) 시험. 뽑는 규칙이 예전처럼 틀려도 여기서 걸려야 한다. 문장은 짧게 새로 쓴 것(이름·연락처 없음)."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai_merge
import check
import collect
import conditions
from test_deadlines import CASES, POSTED

NOW = datetime(2026, 12, 31, 13, 0, tzinfo=timezone(timedelta(hours=9)))
title_dl = collect.deadline_from_title

# (틀린 마감, 그때의 근거 조각)
WRONG = [
    ("2027-04-03", "지원구간 9구간 이하 및 직전학기 성적 1.4/4.3(70 점 ) 이상인 재학생 신청"),
    ("2027-02-04", "신청자격 : 이수한 성적의 평점평균이 2.4 이상 인 학부 학생"),
    ("2027-04-20", "신청이 안될 수 있습니다 . 4. 2027학년도 하기방학 모집"),
    ("2027-03-20", "기한 내 제출 하여 주시기 바랍니다 . 3. 2027. 1. 5. 이후"),
    ("2027-01-05", "기한 내 제출 하여 주시기 바랍니다 . 3. 2027. 1. 5. 이후"),
    ("2027-01-14", "수강생 모집 안내 □ 강좌기간 : 2027. 1. 4.(월) ∼ 1. 14.(목)"),
    ("2027-01-21", "모집 안내 - 교육기간: 2027.1. 18.(월) ~ 1.21.(목)"),
    ("2027-01-20", "모집대상: 재학생 40명 내외 운영기간: 2027.1. 20. ~ 1.22."),
    ("2027-01-21", "- 접수기한: 2027.1. 13.(수)까지 - 선정발표: 2027.1. 21.(목)"),
    ("2027-02-26", "제출하여 합격한 자는 2027.2. 26.(금)까지 졸업(수료)증명서를 낸다"),
    ("2027-01-04", "원서접수 2027.1. 4.(월) 09:00 ~ 1. 7.(목) 18:00"),
    ("2026-12-29", "모집기간 : `26.12.29.( 화 ) ~ 선발 시"),
    ("2027-01-03", "신청 기간 1 차 : 2026. 12. 27.( 일 ) ~ 2027. 1. 3.( 일 ) 2 차 : 2027. 1. 4.( 월 ) ~ 종료 안내 시"),
    ("2027-04-26", "신청 기간 : 1 차 2027.1. 6.( 수 ) 까지 4. 26 현장실습 문의"),
    ("2026-12-29", "환불금 발생일(퇴사 신청 기한) 2026. 12. 29.까지"),
    ("2027-01-08", "접수기한: 2026.1. 8.(목)까지"),          # 연도가 다름
    ("2027-01-08", "접수기한: 1. 8.(목)까지"),               # 요일이 안 맞음(2027-01-08 은 금)
    ("2027-01-08", ""),
]


def it(**kw):
    base = {"id": "jnu:1", "source": "jnu", "title": "장학생 모집", "url": "https://example.com/1", "date": POSTED,
            "deadline": None, "deadline_src": None, "first_seen": POSTED + "T12:00:00+09:00"}
    return dict(base, **kw)


def run(*items, **kw):
    return check.check_items(list(items), title_dl, NOW, **kw)


class Deadline(unittest.TestCase):
    def test_known_errors_are_stopped(self):
        for dl, ev in WRONG:
            with self.subTest(ev[:45]):
                keep, bad = run(it(deadline=dl, deadline_src="body", deadline_ev=ev, deadline_v=2))
                self.assertIsNone(keep[0]["deadline"])
                self.assertIsNone(keep[0]["deadline_src"])
                self.assertNotIn("deadline_ev", keep[0])
                self.assertEqual([b[1] for b in bad], ["deadline"])

    def test_good_values_pass(self):
        """뽑는 규칙이 맞게 읽는 문장은 저장하는 근거 조각째로 검사도 지난다"""
        for text, want, _ in CASES:
            if want:
                with self.subTest(text[:45]):
                    dl, ev = conditions.deadline(text, POSTED)
                    self.assertIsNone(check.why_not_deadline(dl, ev))

    def test_time_range_and_dash(self):
        self.assertIsNone(check.why_not_deadline("2027-01-11", "신청 2026. 12. 29.(화) ~ 2027. 1. 11.(월) 09:00 ~ 18:00"))
        self.assertIsNone(check.why_not_deadline("2026-12-30", "졸업신청기간 : 26. 12. 21(월) ~ 12. 30(수) - 학업연장 신청 : 27. 1. 12(화)"))

    def test_info_session(self):
        ev = "○ 제출기간 : (심화) 2027.1. 18.(월) 09:00∼ 1.22.(금)"
        keep, _ = run(it(title="선발시험 설명회 안내", deadline="2027-01-22", deadline_src="body", deadline_ev=ev))
        self.assertIsNone(keep[0]["deadline"])

    def test_range_and_order(self):
        for dl in ("2026-12-01", "2027-12-01", "2027-02-30", "1월 5일"):
            self.assertIsNone(run(it(deadline=dl, deadline_src="field"))[0][0]["deadline"], dl)
        keep, bad = run(it(deadline="2027-01-05", deadline_src="field", apply_start="2027-01-09"))
        self.assertEqual((keep[0]["deadline"], "apply_start" in keep[0], len(bad)), ("2027-01-05", False, 1))
        self.assertEqual(run(it(source="wevity", deadline="2027-12-25", deadline_src="field"))[0][0]["deadline"], "2027-12-25")

    def test_title_wins(self):
        ev = "접수기한: 2027.1. 21.(목)까지"
        keep, _ = run(it(title="참여자 모집(~1.13.)", deadline="2027-01-21", deadline_src="body", deadline_ev=ev))
        self.assertEqual((keep[0]["deadline"], keep[0]["deadline_src"]), ("2027-01-13", "title"))
        self.assertIsNone(run(it(title="모집(~1.13.(금))", deadline="2027-01-13", deadline_src="title"))[0][0]["deadline"])

    def test_wevity_day_count(self):
        w = it(id="wevity:1", source="wevity", deadline_src="field")
        morning = NOW.replace(hour=9, minute=41)         # 낮 12시 전의 D-5 는 하루 전부터 센다
        for dl, dn, want in (("2027-01-05", 5, None), ("2027-01-04", 5, "2027-01-04"), ("2027-01-04", None, None)):
            x = dict(w, deadline=dl, **({} if dn is None else {"dn": dn}))
            keep, _ = check.check_items([x], title_dl, morning, fresh={"wevity:1"})
            self.assertEqual(keep[0]["deadline"], want)
            self.assertNotIn("dn", keep[0])


class Item(unittest.TestCase):
    def test_item(self):
        keep, bad = run(it(title=" "), it(url="javascript:x"), it(id=None), it(date="2031-01-01"), it(date=None), it())
        self.assertEqual([k["date"] for k in keep], [POSTED] * 3)
        self.assertEqual(len(bad), 5)

    def test_conditions(self):
        a = {"jnu:1": {"title": "t", "cond": {"income_max": 12, "gpa_min": 4.8, "year": [0, 7], "level": ["학부"]},
                       "ev": {"income_max": "12구간", "gpa_min": "4.8 이상", "year": "7학년", "level": "학부생"}},
             "jnu:2": {"title": "t", "cond": {"income_max": 9, "gpa_min": 2.4, "year": [2, 3]},
                       "ev": {"income_max": "지원구간 9 구간 이하", "gpa_min": "평점 2.4 이상", "year": "2~3학년"}},
             "jnu:3": {"title": "t", "cond": {"income_max": 8, "gpa_min": 3.0}, "ev": {"income_max": "9구간 이하"}}}
        self.assertEqual(len(check.check_conds(a, {}, title_dl)), 5)
        self.assertEqual(a["jnu:1"]["cond"], {"level": ["학부"]})
        self.assertEqual(a["jnu:2"]["cond"], {"income_max": 9, "gpa_min": 2.4, "year": [2, 3]})
        self.assertEqual((a["jnu:3"]["cond"], a["jnu:3"]["ev"]), ({}, {}))

    def test_log_has_no_text_and_keeps_first_day(self):
        prev = [{"id": "a", "field": "deadline", "value": "x", "why": "w", "at": "2026-12-01"}, {"id": "gone", "field": "f", "value": 1, "why": "w", "at": "2026-12-01"}]
        log = check.merge_log(prev, [("a", "deadline", "x", "w"), ("b", "year", [7], "w")], {"a", "b"}, "2026-12-31")
        self.assertEqual([(r["id"], r["at"]) for r in log], [("b", "2026-12-31"), ("a", "2026-12-01")])
        self.assertEqual(set(log[0]), {"id", "field", "value", "why", "at"})


class Wiring(unittest.TestCase):
    """검사가 실제 저장 길에 붙어 있는가"""
    def test_ai_merge_goes_through_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            d, q = Path(tmp) / "data", Path(tmp) / "q"
            (q / "out").mkdir(parents=True)
            d.mkdir()
            (d / "items.json").write_text(json.dumps({"items": [it(id="jnu:1"), it(id="jnu:2")]}))
            (d / "conditions.json").write_text("{}")
            for n, dl, ev in ((1, "2027-01-21", "교육기간: 2027.1.18.(월) ~ 1.21.(목) 모집"), (2, "2027-01-13", "접수기한: 2027.1.13.(수)까지")):
                (q / f"{n}.txt").write_text(f"id: jnu:{n}\n")
                (q / "out" / f"{n}.json").write_text(json.dumps({"cond": {}, "deadline": dl, "deadline_ev": ev}))
            old, ai_merge.DATA = ai_merge.DATA, d
            try:
                ai_merge.main(q)
            finally:
                ai_merge.DATA = old
            self.assertEqual([i["deadline"] for i in json.loads((d / "items.json").read_text())["items"]], [None, "2027-01-13"])

    def test_failed_write_keeps_the_old_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, collect.OUT_DIRS = collect.OUT_DIRS, [Path(tmp)]
            try:
                collect.write_json("x.json", {"a": 1})
                with self.assertRaises(UnicodeEncodeError):
                    collect.write_json("x.json", {"a": "\ud83d"})
                self.assertEqual(collect.load_prev("x.json"), {"a": 1})
            finally:
                collect.OUT_DIRS = old

    def test_split_emoji_is_joined(self):
        self.assertEqual(conditions.clean_text("\ud83d\ude00"), "😀")
        conditions.clean_text("\ud83d x").encode("utf-8")


if __name__ == "__main__":
    unittest.main()
