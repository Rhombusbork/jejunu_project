"""마감·연장·추가 모집 같은 상태 말 시험 (12/31). 제목은 짧게 새로 쓴 것."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check
import collect
import conditions
import status

NOW = datetime(2026, 12, 31, 13, 0, tzinfo=timezone(timedelta(hours=9)))
title_dl = collect.deadline_from_title
CLOSED = ["(마감) 근로장학생 모집", "근로장학생 모집 안내(마감)", "멘토링 참가자 모집(마감완료)", "[신청마감_연수원] 장학생 모집",
          "장학생 추가모집[서류마감]", "[모집마감][사업단] 드론 교육 참여자 모집", "[모집완료] 도우미 모집", "(조기마감) 장학생 추가 선발",
          "지원사업 조기 마감 안내", "독서챌린지(조기종료)", "독서챌린지 행사 조기종료 안내", "교류수학생(10차 조기마감) 선발 안내",
          "【마감】 서포터즈 모집", "[기간연장] 서포터즈 모집 (마감)", "마감) 근로장학생 모집"]
OPEN = ["입주생 모집 마감 임박(2027.1.27.(수)까지)", "통역사 채용 (~2027.1.12 마감)", "추첨 이벤트(마감 1/17, (목))", "참가학생 모집(1. 15. 17:00 마감)",
        "8차(조기마감 대학) 선발 결과", "서포터즈 모집(선착순 마감)", "서포터즈 모집(예산 소진 시 조기마감)", "[마감연장] 서포터즈 모집", "[마감 D-3] 서포터즈 모집",
        "국가장학금 신청 마감 안내(~1.7.)", "2호관 공사 완료 알림", "장학생 추가 모집", "[연장] 공모전", "서포터즈 모집(조기마감될 수 있음)", "모집(1.15.(금) 마감)"]
EXTENDED = ["[기간연장] 창업 아이디어 공모", "[센터] (모집기간 연장)집단상담 참여자 모집", "아이디어 공모 연장 안내", "[마감연장] 서포터즈 모집", "[연장] 공모전",
            "신청기한 연장 안내"]
NOT_EXTENDED = ["학위취득유예 및 학업연장 신청 안내", "도서관 이용 기간 연장 안내", "특별개관 퇴사 및 연장신청 안내", "입주기간 연장 신청 안내", "장학생 추가 모집"]


def it(n, title, date="2026-12-28", dl=None, src="body", ev="접수기한: 2027. 1. 8.(금)까지", **kw):
    base = {"id": f"jnu:{n}", "source": "jnu", "title": title, "url": "https://example.com/1", "date": date, "deadline": dl,
            "deadline_src": src if dl else None, "first_seen": date + "T12:00:00+09:00", "also_posted": [], "category": "장학"}
    if dl and src == "body":
        base["deadline_ev"] = ev
    return dict(base, **kw)


def dls(*items):
    keep, bad = check.check_items(list(items), title_dl, NOW)
    return [i["deadline"] for i in keep]


class Status(unittest.TestCase):
    def test_words(self):
        for t in CLOSED:
            self.assertTrue(status.closed(t), t)
        for t in OPEN:
            self.assertFalse(status.closed(t), t)
        for t in EXTENDED:
            self.assertTrue(status.extended(t), t)
        for t in NOT_EXTENDED:
            self.assertFalse(status.extended(t), t)

    def test_closed_is_not_open(self):
        d = "2027-01-08"
        self.assertEqual(dls(it(1, "장학생 모집", dl=d)), [d])
        self.assertEqual(dls(it(1, "(마감) 장학생 모집", dl=d)), [None])
        self.assertEqual(dls(it(1, "(마감) 장학생 모집(~1.8.)", dl=d, src="title")), [None])
        self.assertEqual(dls(it(1, "교육 참여자 모집", dl=d, src="field", state="접수마감")), [None])
        past = it(1, "(마감) 장학생 모집", dl="2026-12-29", ev="접수기한: 2026. 12. 29.(화)까지")
        self.assertEqual(dls(past), ["2026-12-29"])            # 지난 마감은 화면에 '마감'으로 나오니 둔다
        auto = {"jnu:1": {"title": "장학생 모집", "deadline": d, "deadline_ev": "접수기한: 2027. 1. 8.(금)까지", "cond": {}, "ev": {}}}
        check.check_conds(auto, {"jnu:1": it(1, "장학생 모집(마감)")}, title_dl, NOW)
        self.assertNotIn("deadline", auto["jnu:1"])            # 다시 채워지지도 않는다

    def test_extension_drops_the_old_deadline(self):
        ev = "접수기한: 2027. 1. 8.(금)까지"
        for now_title, left in (("[기간연장] 장학생 모집", False), ("[12.30. 내용수정] 장학생 모집", True)):
            auto = {"jnu:1": {"title": "장학생 모집", "deadline": "2027-01-08", "deadline_ev": ev, "cond": {}, "ev": {}}}
            check.check_conds(auto, {"jnu:1": it(1, now_title)}, title_dl, NOW)
            self.assertEqual("deadline" in auto["jnu:1"], left, now_title)
        ai = {"jnu:1": {"deadline": "2027-01-08", "deadline_ev": ev}}
        check.check_conds(ai, {"jnu:1": it(1, "[기간연장] 장학생 모집")}, title_dl, NOW, titles={"jnu:1": "장학생 모집"})
        self.assertNotIn("deadline", ai["jnu:1"])

    def test_reposts_agree(self):
        d, e = "2027-01-08", "2027-01-15"
        new = it(2, "[기간연장] 장학생 모집(~1.15.)", "2026-12-30", e, "title")
        self.assertEqual(dls(it(1, "장학생 모집", dl=d), new), [None, e])
        self.assertEqual(dls(it(1, "장학생 모집(마감)"), it(2, "장학생 모집", dl=d)), [None, None])
        # 앞 모집이 마감된 뒤 같은 제목으로 새로 올린 모집, 다른 기관의 모집은 그대로 열려 있다
        self.assertEqual(dls(it(1, "(마감)장학생 모집", "2026-12-20"), it(2, "장학생 모집", "2026-12-30", d)), [None, d])
        self.assertEqual(dls(it(1, "[가 유치원] 장학생 모집(마감)"), it(2, "[나 센터] 장학생 모집", dl=d)), [None, d])
        self.assertEqual(dls(it(1, "장학생 모집(마감)"), it(2, "[추가모집] 장학생 모집", dl=d)), [None, d])

    def test_new_round_is_not_merged_away(self):
        for t, n in (("[추가모집] 장학생 모집", 2), ("[기간연장] 장학생 모집", 2), ("[재공고] 장학생 모집", 2), ("[12.26. 내용추가] 장학생 모집", 1), ("[수정] 장학생 모집", 1)):
            got = collect.merge_dupes([it(1, "장학생 모집"), it(2, t, source="dept", dept_board="b")], {"b": "학과"})
            self.assertEqual(len(got), n, t)

    def test_body(self):
        def dl(t):
            return conditions.deadline(t, "2026-12-28", "장학생 모집")[0]
        self.assertEqual(dl("신청기간: 2026. 12. 28. ~ 2027. 1. 8.(금)까지 기간은 변경될 수 있음"), "2027-01-08")
        self.assertEqual(dl("모집기간 연장: 2026. 12. 28. ~ 2027. 1. 8.(금)"), "2027-01-08")
        for t in ("접수기한: 2027. 1. 8.(금) → 2027. 1. 15.(금)까지", "신청기간: 12. 28.(월) ~ 1. 8.(금) (1. 15.(금)까지 연장)",
                  "본 모집은 마감되었습니다. 신청기간: 12. 28.(월) ~ 1. 8.(금)"):
            self.assertIsNone(dl(t), t)
        for ev in ("접수기한: 2027. 1. 8.(금)까지 → 2027. 1. 15.(금)까지", "신청기간: 12. 28.(월) ~ 1. 8.(금) (1. 15.(금)까지 연장)"):
            self.assertTrue(check.why_not_deadline("2027-01-08", ev), ev)

    def test_youth_closed_row_keeps_flag(self):
        row = '<table class="board_list"><tr><td class="caname">모집마감</td><td class="subj"><a href="?wr_id=7">가 기관 / 참가자 모집(~1.8.)</a></td><td>2026-12-28</td></tr></table>'
        got = collect.parse_gnuboard(row, {"name": "청년센터", "view": "https://example.com/"})
        self.assertEqual([g.get("state") for g in got], ["모집마감"])
        self.assertEqual(collect.drop_new_closed(got, {}), [])
        self.assertEqual(dls(*collect.drop_new_closed(got, {"youth:7": {}})), [None])


if __name__ == "__main__":
    unittest.main()
