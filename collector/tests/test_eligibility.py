"""대상 조건 규칙 시험. 조각은 실제 공고의 꼴을 본떠 짧게 새로 쓴 것(이름·연락처 없음). 틀린 조건은 맞는 학생에게 글을 숨기니 애매하면 비운다."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check       # noqa: E402
import conditions  # noqa: E402

IN = ["재학", "졸업예정"]
CASES = [
    # --- 읽어야 하는 것
    ("1. 지원자격 : '26학년도 2학기 국가근로장학금 신청완료자 중 학자금 지원구간 9 구간 이하 및 직전학기 성적 1.4/4.3(70 점 ) 이상인 재학생 ( 수업연한초과자 제외 ) 2. 선발인원 : 재학생 1 명",
     {"income_max": 9, "status": IN}),
    ("4. 지원자격 ㅇ 우리 대학 학부 재학생으로 국가근로장학금 신청완료자 ㅇ 학자금지원구간 9구간 이하인 재학생 ㅇ 휴학, 졸업, 수료, 자퇴, 조기취업자 등 제외 5. 근로장소 : 3층",
     {"income_max": 9, "status": IN, "level": ["학부"]}),
    ("1. 자격요건 : 요건을 모두 충족하는 학부 재학생 - 지원구간 9구간 이하인 재학생 *27.2 월 졸업예정자 및 수업연한 초과자 제외 - ( 우대사항 ) 컴퓨터 학과 재학생 2. 선발인원 : 2 명",
     {"income_max": 9, "status": ["재학"], "level": ["학부"]}),
    ("1. 신청자격 : 1 학기 이상 이수 한 성적의 평점평균이 2.4 이상 인 학부 학생(재학생 및 복학예정자) 2. 신청방법 : 2027. 1. 5.(화) 까지", {"gpa_min": 2.4, "level": ["학부"]}),
    ("신청자격: 직전학기 평점 3.0/4.5(2.8/4.3) 이상, 대한민국 국적을 가진 재학생 신청기간: 1.5.~1.9.", {"gpa_min": 3.0, "intl": False, "status": IN}),
    ("□ 선발 대상 : 전국대학생 2~3학년(휴학생포함) 2027년 활동기간 중 졸업학기 포함시 지원불가", {"year": [2, 3]}),
    ("- 모집대상: 제주대학교 공학계열 학부생 8명 이내( 선착순 모집! ) - 참여혜택: 교육비", {"level": ["학부"]}),
    ("모집대상: 제주대학교 재학생 40명 내외 ▪️ 운영기간: 2027.1. 20.", {"status": IN}),
    ("○ 지원대상 : 2학년 이상 재학생 ○ 지원내용 : 장학금", {"year": [2, 3, 4, 5], "status": IN}),
    ("신청대상: 외국인 유학생에 한함 신청방법: 방문", {"intl": True}),
    ("모집대상: 제주대학교 재학생(대학원생 포함) 10명 - 신청기간: 12.17.(목)", {"status": IN}),
    ("신청대상 : 재학생, 대학원생 신청방법 : 온라인", {"status": IN}),
    ("신청대상 : 대학원 재학생 신청방법 : 온라인", {"level": ["대학원"], "status": IN}),
    ("모집대상 : 석사 과정 재학생 모집인원 : 3명", {"level": ["대학원"], "status": IN}),
    # --- 읽으면 안 되는 것
    ("▪ 학생생활관은 우리 대학 재학생들의 원활한 학업활동을 위하여 운영 1. 입주대상 가. 재학생 및 휴학생, 대학원 수료연구생", {}),
    ("모집 대상 : 직무를 제공할 수 있는 기업 , 공공기관 2. 실습 내용 : 관련 전공 재학생이 실습", {}),
    ("모집 대상자 및 입주 신청 기간 - 2학년 이상 학부생, 대학원생(신입,재학), 외국인 유학생 예시) 여자 학부 재학생 총모집인원", {}),
    ("신청대상 : 2학년 이상 학부생, 대학원생(신입생, 재학생), 외국인 유학생 신청방법 : 온라인", {}),
    ("- 전기 졸업대상자(재학생, 기수료자) : 졸업신청원 작성 조기졸업 신청 6~7학기 재학자 중 성적 평점평균 4.0 이상", {}),
    ("▪ 응모자격 - 대한민국 국적을 보유했었거나 현재 보유한 재일한국인 - 4 년제 대학생 또는 대학원생으로 잔여 학기가 2 학기 이상인 자", {}),
    ("신청자격 : 본교 학생 제출서류 * 우선선발: 다자녀가정 ( 대한민국 국적의 자녀가 3 명 이상인 가정 )", {}),
    ("※ 우선선발 대상 : 학자금 지원구간 3구간 이하 재학생", {}),
    ("지원대상 : 신입학생 ※ 학부 재학생은 국가장학금 1차 신청이 원칙", {}),
    ("신청자격 : 학자금 지원구간 8구간 이하 또는 직전학기 평점 3.5 이상인 자 신청기간 : 1.5.", {}),
    ("신청자격: 평점 3.0 이상(4.3 만점) 신청기간: 1.5.", {}),
    ("마루 신청자격: 성적 3.0/4.5 이상 재학생 접수방법: 메일 나래 신청자격: 성적 2.5/4.5 이상 재학생 접수방법: 메일", {"status": IN}),
    ("붙임 지원구간 통지서 제출 가능 (단, 3구간 이하만 신청 가능)", {}),
    ("대상 가. 고등학생 나. 대학 재학생 지원자격 확인서 1부 (재학생)", {}),
]


class Extract(unittest.TestCase):
    def test_cases(self):
        for text, want in CASES:
            with self.subTest(text[:50]):
                self.assertEqual(conditions.extract(text)[0], want)

    def test_good_values_pass_the_check(self):
        for text, want in CASES:
            cond, ev = conditions.extract(text)
            for k, v in cond.items():
                with self.subTest(text[:40], k=k):
                    self.assertIsNone(check.why_not_cond(k, v, ev[k], heading=True))
                    self.assertLessEqual(len(ev[k]), 200)

    def test_title_with_several_groups(self):
        t = "신청대상 : 학부 재학생 신청방법 : 온라인"
        self.assertEqual(conditions.extract(t, "입주학생(학부재학생, 대학원생, 외국인) 모집")[0], {})

    def test_body_clause_beats_attachment(self):
        got = conditions.extract_all(["신청자격 : 본교 학생 신청방법 : 방문", "지원자격 : 재학생 지원방법 : 메일"], "")
        self.assertEqual(got[0], {})
        self.assertEqual(conditions.extract_all(["붙임을 보세요", "지원자격 : 재학생 지원방법 : 메일"], "")[0], {"status": IN})


class Stop(unittest.TestCase):
    """예전 규칙이 뽑은 꼴을 그대로 넣어도 저장 전 검사에서 걸리는가"""
    def test_old_values(self):
        for k, v, ev in [
            ("status", ["재학"], "…▪ 학생생활관은 우리 대학 재학생들의 원활한 학업활동을 위하여…"),
            ("status", ["재학"], "신청자격 : 평점평균이 2.4 이상 인 학부 학생(재학생 및 복학예정자)"),
            ("level", ["학부"], "…예시) 여자 학부 재학생 총모집인원(1호관…"),
            ("level", ["대학원"], "응모자격 - 4 년제 대학생 또는 대학원생으로 잔여 학기가"),
            ("level", ["대학원"], "모집대상: 제주대학교 재학생(대학원생 포함) 10명 - 신청기간"),
            ("year", [2, 3, 4, 5], "모집 대상자 및 입주 신청 기간 - 2학년 이상 학부생, 대학원생(신입,재학)"),
            ("year", [2], "지원자격 : 2~3학년 재학생"),
            ("intl", False, "…우선선발: 다자녀가정 자녀 ( 대한민국 국적의 자녀가 3 명 이상인 가정 )…"),
            ("intl", False, "응모자격 - 대한민국 국적을 보유했었거나 현재 보유한 재일한국인"),
            ("gpa_min", 4.0, "…조기졸업 신청 6~7학기 재학자 중 성적 평점평균 4.0 이상을 갖추고…"),
            ("income_max", 3, "…지원구간 통지서 제출 가능 (단, 3구간 이하만 신청 가능)…"),
            ("income_max", 9, "신청자격 : 학자금 지원구간 9구간 초과자"),
        ]:
            with self.subTest(k=k, ev=ev[:40]):
                self.assertIsNotNone(check.why_not_cond(k, v, ev, heading=True))

    def test_old_rule_results_are_cleared(self):
        auto = {"a": {"cond": {"status": ["재학"]}, "ev": {"status": "x"}, "v": 2},
                "b": {"cond": {"status": IN}, "ev": {"status": "y"}, "v": 2, "cv": conditions.COND_V}}
        conditions.drop_stale(auto, [])
        self.assertEqual((auto["a"]["cond"], auto["a"]["ev"], auto["b"]["cond"]), ({}, {}, {"status": IN}))


if __name__ == "__main__":
    unittest.main()
