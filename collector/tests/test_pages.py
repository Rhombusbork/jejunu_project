"""수집 전체를 저장된 페이지로 돌려 보는 시험 (1/2). 페이지는 실제 구조만 본떠 지어낸 글이다. 인터넷에 요청하지 않는다.
목록 읽기 → 공고문 읽기 → 저장 전 검사 → 파일 쓰기까지 main() 을 그대로 지난다."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import collect

CFG = json.loads((collect.ROOT / "collector" / "sources.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 31, 17, 40, tzinfo=collect.KST)
JNU = CFG["boards"][0]["url"]


def board(*posts):
    """학교 게시판 표. posts: (번호, 분류, 제목, 게시일)"""
    return "<table><tbody>" + "".join(
        f'<tr><td>{n}</td><td class="title"><span class="article-category">{cat}</span>'
        f'<a href="?act=view&amp;seq={n}" title="{title}">{title}</a></td><td>학생과</td><td class="nowrap">{day}</td></tr>'
        for n, cat, title, day in posts) + "</tbody></table>"


LIST = board((101, "장학", "2027학년도 국가근로장학생 모집", "2026.12.30"),
             (102, "모집", "겨울 봉사단 모집(~1/8)", "2026.12.29"),
             (103, "모집", "교육 프로그램 참가자 모집", "2026.12.29"))
BODY = {"101": "<p>신청기간: 2027. 1. 4.(월) ~ 2027. 1. 15.(금)</p><p>성적 1.4/4.3 이상인 학생</p><p>근로기간: 2027. 3. 1. ~ 2027. 8. 31.</p>",
        "103": "<p>교육기간: 2027. 1. 11. ~ 2027. 1. 22.</p><p>신청방법: 학생과 방문</p>"}
WEVITY = ('<ul><li><div class="tit"><a href="?c=find&amp;s=1&amp;gbn=view&amp;ix=7">대학생 사진 공모전</a>'
          '<div>분야 : 사진</div></div><div>어느 재단</div><div>D-10</div></li></ul>')
JEDAERO = ("<table><tbody><tr onclick=\"go('PRM_1')\"><td>교육</td><td>산학 교육생 모집</td><td>사업단</td><td>2026-12-28</td>"
           "<td>2027-01-12</td><td>접수중</td><td></td></tr></tbody></table>")
LIBRARY = json.dumps({"data": {"list": [{"id": 5, "title": "도서관 이용 교육", "dateCreated": "2026-12-30 10:00:00"}]}})
JILES = ('<table><tr><td>1</td><td>[ 장학 ]</td><td><a href="?seq=9&amp;act=view">대학생 장학금 신청 안내</a></td><td>2026-12-30</td></tr>'
         '<tr><td>2</td><td>[ 장학 ]</td><td><a href="?seq=8&amp;act=view">대학생 장학금 선정 결과</a></td><td>2026-12-29</td></tr></table>')
YOUTH = ('<table class="board_list"><tr><td class="caname">모집중</td><td class="subj"><a href="?wr_id=3">센터 / 청년 모임(~1/9)</a></td><td>2026-12-30</td></tr>'
         '<tr><td class="caname">모집마감</td><td class="subj"><a href="?wr_id=2">센터 / 지난 모임</a></td><td>2026-12-20</td></tr></table>')
ACAD = '<div id="sub-main-contents">' + "".join(f"<p>{d}</p><p>{t}</p>" for d, t in
                                                  [("12.21(월)", "종강"), ("01.04(월) ~ 01. 06(수)", "수강신청")]) + "</div>"


def meal(label):
    return (f"<table><caption>{label} 식단</caption><thead><tr><th>날짜</th><th>중식</th></tr></thead>"
            "<tbody><tr><th>12/31 (목)</th><td>밥</br>국</td></tr></tbody></table>")


class Pages:
    """주소마다 정해 둔 페이지를 준다. 없는 주소는 끊긴 것으로 친다."""
    down = ()

    def __init__(self, *a):
        self.count, self.dead = 0, {}

    def get(self, url):
        self.count += 1
        if any(url.startswith(d) for d in self.down):
            raise RuntimeError("끊김")
        if "act=view" in url and "jejunu.ac.kr" in url:
            return f'<div class="board-view"><div class="view-contents">{BODY[collect.seq_of(url)]}</div></div>'
        for m in CFG["meals"]:
            if url == m["url"]:
                return meal(m["label"])
        for head, page in ((JNU, LIST), (CFG["wevity"]["url"], WEVITY), (CFG["jedaero"]["url"], JEDAERO), (CFG["library"]["url"], LIBRARY),
                           (CFG["jiles"]["url"], JILES), (CFG["youth"]["url"], YOUTH), (collect.ACAD_URL.split("?")[0], ACAD)):
            if url.startswith(head):
                return page
        raise RuntimeError("없는 주소")

    def get_bytes(self, url, limit):
        raise RuntimeError("없는 첨부")


class WholeRun(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        for n in ("config.json", "departments.json"):
            shutil.copy(collect.ROOT / "site" / "data" / n, self.out / n)
        env = {k: v for k, v in os.environ.items() if k not in ("AI_QUEUE", "DATA_GO_KR_KEY", "YOUTHCENTER_API_KEY")}
        # rules_ok 는 이 시험을 다시 부르므로 꼭 막는다
        for p in (mock.patch.multiple(collect, OUT_DIRS=[self.out], NOW=NOW, NOW_S=NOW.isoformat(), TODAY=NOW.date(), SKIP_SCHOOL=False,
                                      Fetcher=Pages, rules_ok=lambda: True),
                  mock.patch.object(collect.time, "sleep", lambda s: None), mock.patch.dict(os.environ, env, clear=True),
                  mock.patch.object(sys, "argv", ["collect.py"])):
            p.start()
            self.addCleanup(p.stop)

    def run_once(self, down=()):
        with mock.patch.object(Pages, "down", down), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            collect.main()
        self.data = json.loads((self.out / "items.json").read_text(encoding="utf-8"))
        return {i["id"]: i for i in self.data["items"]}

    def test_values_that_reach_the_site(self):
        got = self.run_once()
        self.assertEqual({k: (v["deadline"], v["deadline_src"]) for k, v in got.items()}, {
            "jnu:101": ("2027-01-15", "body"),       # 성적 4.3, 근로기간 끝은 마감이 아님
            "jnu:102": ("2027-01-08", "title"),
            "jnu:103": (None, None),                 # 교육기간만 있음
            "wevity:7": ("2027-01-10", "field"),     # D-10
            "jedaero:PRM_1": ("2027-01-12", "field"),
            "library:5": (None, None),
            "jiles:9": (None, None),                 # 선정 결과 글은 빠짐
            "youth:3": ("2027-01-09", "title")})     # 모집마감 글은 빠짐
        self.assertEqual(got["jnu:101"]["category"], "장학")
        self.assertEqual(got["jnu:101"]["date"], "2026-12-30")
        meals = json.loads((self.out / "meals.json").read_text(encoding="utf-8"))["restaurants"]
        self.assertEqual(meals["baekdu"]["days"], {"2026-12-31": [{"meal": "중식", "menu": ["밥", "국"]}]})
        acad = json.loads((self.out / "academic.json").read_text(encoding="utf-8"))["events"]
        self.assertIn({"start": "2027-01-04", "end": "2027-01-06", "title": "수강신청"}, acad)
        self.assertIn("20270115", (self.out / "feeds" / "deadlines.ics").read_text(encoding="utf-8"))

    def test_second_run_changes_nothing(self):
        self.assertEqual(self.run_once(), self.run_once())

    def test_cut_connection_keeps_old_posts_and_says_so(self):
        first = self.run_once()
        second = self.run_once(down=(JNU, CFG["wevity"]["url"]))
        self.assertEqual({k: v["deadline"] for k, v in first.items()}, {k: v["deadline"] for k, v in second.items()})
        for sid in ("jnu", "wevity"):
            self.assertFalse(self.data["sources"][sid]["ok"], sid)


if __name__ == "__main__":
    unittest.main()
