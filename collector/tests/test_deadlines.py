"""마감일 규칙 시험. 문장은 실제 공고의 모양만 본떠 짧게 새로 쓴 것(이름·연락처 없음).
python -m unittest discover -s collector/tests"""
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import collect
import conditions

POSTED = "2026-12-22"
# (공고 조각, 마감, 시작)
CASES = [
    # 마감일이 아닌 숫자
    ("지원자격: 국가근로장학금 신청완료자 중 지원구간 9구간 이하 및 직전학기 성적 1.4/4.3(70 점 ) 이상인 재학생", None, None),
    ("신청자격 : 1학기 이상 이수한 성적의 평점평균이 2.4 이상 인 학부 학생", None, None),
    ("그 외 브라우저에서는 신청이 안될 수 있습니다 . 4. 2027학년도 하기방학 모집은 따로 안내", None, None),
    ("신청서 및 증빙자료를 기한 내 제출 하여 주시기 바랍니다 . 3. 2027. 1. 5. 이후 확정", None, None),
    ("접수 문의 버전 3.5 신청 2.1 안내", None, None),
    ("모집일정 ※ 문의: 어린이집(000-1.22-2228) 구분 내용", None, None),
    # 신청이 아닌 기간·날짜
    ("수강생 모집 안내 □ 강좌기간 : 2027. 1. 4.(월) ∼ 1. 14.(목)", None, None),
    ("📌 모집 안내 - 교육기간: 2027.1. 18.(월) ~ 1.21.(목)", None, None),
    ("▪️ 모집대상: 재학생 40명 내외 ▪️ 운영기간: 2027.1. 20. ~ 1.22.", None, None),
    ("(증명서 제출) 졸업예정증명서를 제출하여 합격한 자는 2027.2. 26.(금)까지 졸업(수료)증명서를 낸다", None, None),
    ("- 접수기한: 2027.1. 13.(수)까지 - 선정발표: 2027.1. 21.(목)", "2027-01-13", None),
    ("환불금 발생일(퇴사 신청 기한) 2026. 12. 29.까지", None, None),
    ("수강신청 ○ 2027. 2. 22.(월) 10:00 ~ 2. 24.(수) 17:00 ※ 폐강강좌 공고", None, None),
    # 끝 날짜가 없거나 여러 개라 하나로 못 정하는 것
    ("모집기간 : `26.12.29.( 화 ) ~ 선발 시 2. 근로기간 : 2027. 1. 4. ~ 2. 19.", None, None),
    ("신청 기간 ￭ 1 차 : 2026. 12. 27.( 일 ) 09:00 ~ 2027. 1. 3.( 일 ) ￭ 2 차 : 2027. 1. 4.( 월 ) ~ 종료 안내 시 까지", None, None),
    ("연장신청 기한 입주기간 [ 계속 1] 신청자 2026.12.31.( 목 ) 퇴실 2026.12.30.까지", None, None),
    ("신청 기간 : 12.24.(목) 선착순", None, None),
    ("선착순 수강 신청 기한(2027. 1. 29.(금), 2. 1.(월), 2. 2.(화))에 가능", None, None),
    # 시작일을 마감으로 읽지 않기
    ("응시원서 접수 및 제출서류 안내 □ 접수기간 : 2026. 12. 17.(목) ~ 12. 21.(월) 14:00 □ 접수방법", "2026-12-21", "2026-12-17"),
    ("구분 일시 비고 원서접수 2027.1. 4.(월) 09:00 ~ 1. 7.(목) 18:00", "2027-01-07", "2027-01-04"),
    ("모집공고 2026. 12. 29.(화) ~ 2027. 1. 11.(월)\n\n원서교부 및 신청\n\n 2026. 12. 29.(화) ~ 2027. 1. 11.(월) 09:00 ~ 18:00", "2027-01-11", "2026-12-29"),
    ("신청 기간 : 1 차 2027.1. 6.( 수 ) 까지 8. 문의 : 현장실습 담당", "2027-01-06", None),
    # 제대로 읽던 것
    ("신청방법 : 2027. 1. 5.(화) 18:00 까지 필요서류를 갖추어 소속학과로 신청", "2027-01-05", None),
    ("접수기간 : 2026.12.10.( 목 ) ～ 2026. 12. 28.( 월 )", "2026-12-28", "2026-12-10"),
    ("우편접수 : 2027 년 1 월 4 일(월)~2 월 3 일(수) (응모서류)", "2027-02-03", "2027-01-04"),
    ("졸업신청기간 : 26.12.21(월) ~ 12.30(수)", "2026-12-30", "2026-12-21"),
    ("학업연장 신청 ’27.1. 12.( 화 ) ~ 1.18.( 월 )", "2027-01-18", "2027-01-12"),
    ("( 신청 기간) 20 26.12.15.(화) 9:00~2027.1. 4.(월)", "2027-01-04", "2026-12-15"),
    ("서류 접수 : 2026년 12월 21일(월) - 2027년 1월 3일(일)", "2027-01-03", "2026-12-21"),
    ("원서 접수기간: 2027.01.04.(월) 09:00~2027.01.07.(목)", "2027-01-07", "2027-01-04"),
    ("신청기간: ~ 2027.1. 31.(일)까지", "2027-01-31", None),
    ("학생 신청 마감일: ~ 2027.1. 8.(금)", "2027-01-08", None),
    ("이의(정정) 신청기간 - 2026.12.29.(화) 오전 10시 ~ 2026.12.31.(목) 오후 5시", "2026-12-31", "2026-12-29"),
    ("입주신청 및 서류제출 2027.1. 4.(월) ~ 1.8.(금) 포털", "2027-01-08", "2027-01-04"),
    ("모집 기간 - 2026.12.23.( 수 ) ~ 28.( 월 ) 24시", "2026-12-28", "2026-12-23"),
    ("일정 비고 졸업신청 ( 기수료생 , 조기졸업신청자 ) ’26.12.21.( 월 ) ~ 12.30.( 수 )", "2026-12-30", "2026-12-21"),
    ("졸업신청 (해당자만) 안내 뒤 교육 2027. 1. 4.(월) ~ 1. 14.(목)", None, None),
    ("제출기한 및 제출처 : 2026.12.24.(목)까지 학과에서", "2026-12-24", None),
    # 띄어 쓴 제목
    ("□ 접 수: ’26. 12. 21.(월) ~ 12. 30.(수) 18:00 까지 접수 포털에서 신청", "2026-12-30", "2026-12-21"),
    ("□ 신 청 자 대학 및 학과 학번 2027. 1. 5. 서명", None, None),
    # 무리마다 신청기간이 따로 있으면 앞 무리의 끝을 모두의 마감이라 하지 않는다
    ("- 재학생 1) 입주신청기간 : 2027.1.4(월) 09:00 ~ 1.14(목) 23:00 - 신입생 1) 입주신청기간 : 2027.2.5(금) 13:00 ~ 2.15(월) 14:00", None, None),
    ("재학생 신청 및 서류제출 2027. 1. 4.(월) ~ 1. 14.(목) 발표 신입생 신청 및 서류제출 2027. 2. 5.(금) ~ 2. 15.(월)", None, None),
    # 같은 기간을 두 번 적거나, 다른 일의 기간이 뒤에 오는 것은 그대로 읽는다
    ("신청기간 : 2027. 1. 4.(월) ~ 1. 8.(금) 다시 안내: 신청기간 : 2027. 1. 4.(월) ~ 1. 8.(금)", "2027-01-08", "2027-01-04"),
    ("원서접수 2027. 1. 4.(월) ~ 1. 7.(목) 서류 제출 2027. 1. 4.(월) ~ 1. 12.(화) 등록포기 신청기간 : 2027. 2. 13.(토) ~ 2. 18.(목)", "2027-01-07", "2027-01-04"),
]


class Body(unittest.TestCase):
    def test_cases(self):
        for text, want, start in CASES:
            with self.subTest(text[:50]):
                got, _ = conditions.deadline(text, POSTED)
                self.assertEqual(got, want)
                self.assertEqual(conditions.DEADLINE_START[0], start)

    def test_unclear_is_told_apart(self):
        self.assertEqual(conditions.deadline("모집기간 : 2026.12.29.(화) ~ 선발 시", POSTED), (None, ""))
        self.assertEqual(conditions.deadline("날짜가 없는 글", POSTED), (None, None))

    def test_snippet_hides_contacts(self):
        ev = conditions.deadline("문의 000 접수기한: 2027.1. 8.(금)까지 문의 064-000-0000, a.b@example.ac.kr", POSTED)[1]
        self.assertNotIn("0000", ev)
        self.assertNotIn("@", ev)

    def test_info_session(self):
        t = "○ 제출기간 : (심화) 2027.1. 18.(월) 09:00∼ 1.22.(금)"
        self.assertIsNone(conditions.deadline(t, POSTED, "지역인재 선발시험 설명회")[0])


class Across(unittest.TestCase):
    """본문과 첨부를 함께 본다. 고른 마감보다 이른 "…까지 제출" 이 어디든 있으면 하나로 못 정하니 비운다"""
    FILE = "가. 신청기간 : 2027. 1. 15.(금)까지 나. 배정건물"

    def go(self, *texts):
        return conditions.deadline_all(texts, POSTED)[0]

    def test_earlier_submit_date_wins_nothing(self):
        for body in ("이용 희망자는 신청서를 작성하여 (메일)로 2027. 1. 14.(목) 17:00까지 제출하여 주시기 바랍니다.",
                     "희망 학생은 1월 14일까지 학과 사무실로 신청 바랍니다."):
            self.assertIsNone(self.go(body, self.FILE), body)
            self.assertIsNone(self.go(self.FILE + " " + body), body)
            self.assertIsNone(self.go(self.FILE, body), body)

    def test_other_dates_do_not_blank(self):
        for body in ("붙임을 참고하시기 바랍니다.",
                     "신청서를 2027. 1. 15.(금) 17:00까지 제출하여 주시기 바랍니다.",
                     "합격자는 증명서를 2027. 2. 19.(금)까지 제출하여야 함",
                     "퇴사 신청자는 2027. 1. 4.(월)까지 환불 신청",
                     "2026. 12. 1.까지 제출한 사람은 다시 내지 않아도 됩니다"):
            self.assertEqual(self.go(body, self.FILE), "2027-01-15", body)

    def test_unclear_body_is_not_filled_from_file(self):
        self.assertIsNone(self.go("모집기간 : 2026.12.29.(화) ~ 선발 시", self.FILE))

    def test_start_kept(self):
        self.assertEqual(conditions.deadline_all(["접수기간 : 2027. 1. 4.(월) ~ 1. 7.(목)"], POSTED)[2], "2027-01-04")


class Stale(unittest.TestCase):
    """예전 규칙이 저장한 마감은 버리고, 새 규칙이 읽은 것과 본문에서 온 게 아닌 것은 둔다."""
    def test_drop_stale(self):
        V = conditions.RULE_V
        dl = {"deadline": "2027-04-03", "deadline_ev": "성적 1.4/4.3", "apply_start": "2027-01-01"}
        auto = {"a": dict(dl, cond={"year": [1]}, cv=conditions.COND_V), "b": dict(dl, v=V), "c": {"cond": {}, "v": V}}
        body = dict(dl, deadline_src="body")
        items = [dict(body, id="a"), dict(body, id="b", deadline_v=V), dict(body, id="c", deadline_v=V),
                 dict(body, id="gone"), dict(body, id="kept", deadline_v=V),
                 {"id": "t", "deadline": "2027-01-13", "deadline_src": "title"}]
        self.assertEqual(conditions.drop_stale(auto, items), 3)
        self.assertEqual(auto["a"], {"cond": {"year": [1]}, "cv": conditions.COND_V})
        self.assertEqual(auto["b"]["deadline"], "2027-04-03")
        self.assertEqual([i["id"] for i in items if i["deadline"]], ["b", "kept", "t"])
        self.assertNotIn("deadline_ev", items[0])
        self.assertNotIn("apply_start", items[0])
        self.assertIsNone(items[0]["deadline_src"])


class Title(unittest.TestCase):
    def test_titles(self):
        for t, posted, want in [
            ("참여자 모집(~1.13.)", "2026-12-28", "2027-01-13"),
            ("프로젝트 참가학생 모집(12. 15. 17:00 마감)", "2026-12-09", "2026-12-15"),
            ("입주생 모집 마감 임박(2026.11.27.(금)까지)", "2026-11-16", "2026-11-27"),
            ("추첨(마감 12/17, (목))", "2026-12-16", "2026-12-17"),
            ("파견자 모집(모집 기한 ~27년 1월 7일)", "2026-12-24", "2027-01-07"),
            ("참가자 모집(2027년1월27일까지)", "2026-12-24", "2027-01-27"),
            ("신청(~'27.1.7.)", "2026-12-24", "2027-01-07"),
            ("신청서 12.26. 1.5.까지", "2026-12-24", "2027-01-05"),
            ("공익활동 박람회(11.5.~11.6.)", "2026-11-05", None),
            ("성적 2.0~4.3 만점 기준 안내", "2026-12-28", None),
            ("K-런케이션 2차 공모(~2026.12.4.(금) 18:00)", "2026-12-01", "2026-12-04"),
        ]:
            with self.subTest(t):
                self.assertEqual(collect.deadline_from_title(t, posted), want)


class Wevity(unittest.TestCase):
    """위비티 D-N 은 낮 12시(KST)에 바뀐다(수집 95번 대조). 새벽·오전 수집이 하루 늦은 마감을 만들면 안 된다."""
    ROW = '<ul><li><div class="tit"><a href="?c=find&gbn=view&ix=1">공모전</a></div><div>주최</div><div>D-{n} 접수중</div></li></ul>'

    def test_same_deadline_all_day(self):
        kst = timezone(timedelta(hours=9))
        old = collect.NOW
        try:
            got = []
            for hour, n in ((0, 5), (7, 5), (9, 5), (11, 5), (13, 4), (23, 4)):     # 같은 날, 낮 12시에 D-5 → D-4
                collect.NOW = datetime(2026, 12, 24, hour, 0, tzinfo=kst)
                got.append(collect.parse_wevity(self.ROW.format(n=n), {"name": "w", "view": "v"})[0]["deadline"])
        finally:
            collect.NOW = old
        self.assertEqual(got, ["2026-12-28"] * 6)

    def posts(self, *deadlines):
        return [dict(id=f"wevity:{n}", deadline=d, deadline_src="field" if d else None) for n, d in enumerate(deadlines)]

    def steady(self, got, old, hour, minute=0):
        now = datetime(2027, 1, 1, hour, minute, tzinfo=timezone(timedelta(hours=9)))
        got = [dict(x, title="공모전", url="https://a.kr/?ix=" + x["id"][7:], source="wevity", date="2027-01-01",
                    dn=(date.fromisoformat(x["deadline"]) - collect.check.dday_base(now)).days) for x in got]
        got = collect.steady_dday(got, {x["id"]: x for x in old}, now)
        return [x["deadline"] for x in collect.check.check_items(got, collect.deadline_from_title, now, {x["id"] for x in got})[0]]

    def test_near_noon_keeps_old_or_blank(self):
        got, old = self.posts("2027-01-05", "2027-01-09", "2027-01-20"), self.posts("2027-01-04")
        self.assertEqual(self.steady(got, old, 11, 50), ["2027-01-04", None, None])
        self.assertEqual(self.steady(got, old, 12, 40), ["2027-01-05", "2027-01-09", "2027-01-20"])

    def test_all_shifted_by_same_days_is_refused(self):
        """세는 기준이 또 바뀌면 글마다 같은 날수만큼 밀린다. 그러면 저장하지 않고 실패로 알린다"""
        old = self.posts("2027-01-04", "2027-01-10", "2027-01-31", "2027-02-28")
        with self.assertRaises(RuntimeError):
            self.steady(self.posts("2027-01-05", "2027-01-11", "2027-02-01", "2027-03-01"), old, 9, 41)
        one = self.posts("2027-01-05", "2027-01-10", "2027-01-31", "2027-02-28")      # 한 글만 늘린 것은 정상
        self.assertEqual(self.steady(one, old, 9, 41)[0], "2027-01-05")


if __name__ == "__main__":
    unittest.main()
