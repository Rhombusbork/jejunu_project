"""조용히 멈춘 정보원 시험 (12/31). 모으기 전체(main)를 가짜 응답으로 돌린다. 인터넷에 요청하지 않는다."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import collect
import conditions
import health

CFG = json.loads((collect.ROOT / "collector" / "sources.json").read_text(encoding="utf-8"))
NOW, AGO = collect.NOW, lambda **k: (collect.NOW - timedelta(**k)).isoformat()
NAMES = health.configured(CFG)
DAY = collect.TODAY.isoformat()
BOARD = "https://pharmacy.example.kr/board.htm"
OTHER = "https://zoo.example.kr/board.htm"


def post(sid, n, **kw):
    return dict({"id": f"{sid}:{n}", "source": sid, "source_name": NAMES[sid], "title": f"안내 {sid} {n}", "url": f"https://example.com/{sid}/{n}",
                 "date": DAY, "deadline": None, "deadline_src": None, "first_seen": AGO(hours=1)}, **kw)


def good_sources():
    return {sid: {"name": n, "updated": AGO(hours=5), "ok": True, "count": 20, "usual": 20} for sid, n in NAMES.items()}


def simulate(counts=None, sources=None, env=None, argv=(), items=None, skip_school=False, posts_fail=()):
    """counts: {정보원: 이번에 받은 글 수}(없으면 20, None 이면 연결 실패) → (끝 값, 저장된 파일들, 문제 문구)"""
    counts = counts or {}

    def fetch(sid):
        n = counts.get(sid, 20)
        if n is None:
            raise RuntimeError("연결 끊김")
        return [post(sid, i) for i in range(n)]

    def table(_t, base, source, *_a, **kw):
        if source != "dept":
            return fetch(source)
        return [dict(p, id=p["id"] + base, dept_board=base) for p in fetch(base if base in counts else "dept")] if fetch("dept") else []

    class Off:
        count, dead = 0, {}
        def __init__(self, *a): pass
        def get(self, url): return "글"
        def get_bytes(self, *a): return None

    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as st:
        d = Path(tmp)
        prev = {"generated_at": AGO(hours=5), "collector": "pc", "school_at": AGO(hours=5), "dept_boards": [BOARD, OTHER],
                "sources": good_sources() if sources is None else sources,
                "items": items if items is not None else [post(s, i) for s in NAMES if s != "dept" for i in range(3)]}
        rest = {k: {"label": k, "days": {DAY: []}, "updated": AGO(hours=5)} for k in ("baekdu", "six", "one", "sara")}
        for name, o in {"items": prev, "meals": {"restaurants": rest}, "academic": {"generated_at": collect.NOW_S, "events": []},
                        "bus": {"fetched_at": collect.NOW_S}, "config": {},
                        "departments": [{"id": "pharmacy", "name": "약학과", "board": BOARD}, {"id": "zoo", "name": "동물학과", "board": OTHER}]}.items():
            (d / f"{name}.json").write_text(json.dumps(o), encoding="utf-8")
        for k in health.KEYED.values():
            os.environ.pop(k, None)
        st.enter_context(mock.patch.dict(os.environ, env or {}))
        for k, v in {"OUT_DIRS": [d], "Fetcher": Off, "SKIP_SCHOOL": skip_school, "rules_ok": lambda: True, "parse_artpq_table": table,
                     "parse_jedaero": lambda t, c: fetch("jedaero"), "parse_library": lambda t, c: fetch("library"),
                     "parse_jiles": lambda t, c: fetch("jiles"), "parse_wevity": lambda t, c: fetch("wevity"),
                     "parse_gnuboard": lambda t, c: fetch("youth"), "collect_kmooc": lambda f, c, k: fetch("kmooc"),
                     "collect_ontong": lambda f, c, k: fetch("ontong"), "parse_meals": lambda *a: {DAY: []},
                     "collect_chef": lambda f, p: rest["one"], "write_feeds": lambda *a: None}.items():
            st.enter_context(mock.patch.object(collect, k, v))
        st.enter_context(mock.patch.object(collect.time, "sleep", lambda s: None))
        st.enter_context(mock.patch.object(sys, "argv", ["collect.py", *argv]))
        for r in (contextlib.redirect_stdout, contextlib.redirect_stderr):
            st.enter_context(r(io.StringIO()))
        rc = collect.main()
        out = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in d.glob("*.json")}
    told = health.problems(CFG, out["items"], out["meals"], out["academic"], out["bus"], out.get("health"), NOW)
    return rc, out, told


class Silent(unittest.TestCase):
    def test_all_well_says_nothing(self):
        rc, out, told = simulate(env={v: "x" for v in health.KEYED.values()})
        self.assertEqual((rc, told), (0, []))

    def test_missing_key_is_told_but_not_a_crash(self):
        src = good_sources()
        del src["kmooc"], src["ontong"]
        rc, out, told = simulate(sources=src)
        self.assertEqual(rc, 0)
        self.assertFalse(out["items"]["sources"]["kmooc"]["ok"])
        self.assertEqual(len(told), 2)
        self.assertIn("DATA_GO_KR_KEY", told[0])
        self.assertIn("YOUTHCENTER_API_KEY", told[1])

    def test_keyless_pc_keeps_what_github_collected(self):
        rc, out, told = simulate()
        self.assertEqual((rc, told), (0, []))
        self.assertEqual(sum(i["source"] == "kmooc" for i in out["items"]["items"]), 3)

    def test_zero_drop_and_cut_are_told_and_old_posts_stay(self):
        for sid in ("jnu", "library", "wevity", "youth"):
            for n in (0, 6, None):
                with self.subTest(sid=sid, n=n):
                    old = [post(sid, 100 + i) for i in range(5)]
                    rc, out, told = simulate({sid: n}, items=old)
                    self.assertEqual(rc, 1)
                    self.assertFalse(out["items"]["sources"][sid]["ok"])
                    self.assertEqual(out["items"]["sources"][sid]["usual"], 20)
                    self.assertTrue(any(f"({sid})" in t for t in told), told)
                    self.assertLessEqual({p["id"] for p in old}, {i["id"] for i in out["items"]["items"]})

    def test_ordinary_change_is_not_a_drop(self):
        self.assertEqual(simulate({"youth": 7, "jnu": 30})[0], 0)

    def test_drop_stays_told_next_time_and_settles_after_a_week(self):
        src = good_sources()
        src["jnu"].update(ok=False, count=5, low_since=AGO(days=2))
        self.assertTrue(simulate({"jnu": 5}, sources=src)[2])
        src["jnu"]["low_since"] = AGO(days=8)
        rc, out, told = simulate({"jnu": 5}, sources=src)
        self.assertEqual((rc, told, out["items"]["sources"]["jnu"]["usual"]), (0, [], 5))

    def test_department_that_never_answers_is_told(self):
        src = good_sources()
        src["dept"]["boards_at"] = {BOARD: AGO(days=1), OTHER: AGO(days=6)}
        told = simulate({OTHER: None}, sources=src)[2]
        self.assertTrue(any(OTHER in t for t in told), told)
        src["dept"]["boards_at"][OTHER] = AGO(days=1)
        self.assertEqual(simulate({OTHER: None}, sources=src)[2], [])

    def test_stopped_pc_is_told_once(self):
        _, out, _ = simulate()
        out["items"]["school_at"] = AGO(days=3)
        told = health.problems(CFG, out["items"], out["meals"], out["academic"], out["bus"], {}, NOW)
        self.assertEqual(len([t for t in told if "PC 수집이 멈춤" in t]), 1)

    def test_github_run_keeps_the_pc_failure(self):
        src = good_sources()
        src["jnu"].update(ok=False, error="연결 끊김")
        told = simulate(sources=src, skip_school=True)[2]
        self.assertTrue(any("(jnu)" in t for t in told), told)

    def test_old_files_and_last_steps_are_told(self):
        _, out, _ = simulate()
        out["academic"]["generated_at"] = out["bus"]["fetched_at"] = AGO(days=9)
        out["meals"]["restaurants"]["six"]["error"] = "0일"
        told = "\n".join(health.problems(CFG, out["items"], out["meals"], out["academic"], out["bus"], {"failed": ["구독 파일 실패"]}, NOW))
        for w in ("학사일정", "버스", "6호관", "구독 파일"):
            self.assertIn(w, told)

    def test_only_keyed_leaves_the_pc_marks_alone(self):
        src = good_sources()
        del src["kmooc"], src["ontong"]
        rc, out, _ = simulate(sources=src, env={"DATA_GO_KR_KEY": "x"}, argv=["--only-keyed"], items=[post("jnu", 1)])
        o = out["items"]
        self.assertEqual((rc, o["collector"], o["generated_at"], o["sources"]["kmooc"]["ok"]), (0, "pc", AGO(hours=5), True))
        self.assertEqual(sum(i["source"] == "kmooc" for i in o["items"]), 20)
        self.assertIn("jnu:1", {i["id"] for i in o["items"]})
        self.assertNotIn("ontong", o["sources"])


class Unread(unittest.TestCase):
    """본문을 못 받은 글은 읽은 것으로 적지 않는다"""
    IT = {"id": "jnu:1", "source": "jnu", "title": "장학생 모집", "url": "https://example.com/1", "date": "2026-12-30", "attachments": []}

    def go(self, prev, err=None):
        class F:
            def get(self, url):
                if err:
                    raise RuntimeError(err)
                return "<div>본문</div>"
        return conditions.update(F(), [dict(self.IT)], prev, DAY, log=lambda *_: None)

    def test_retried_then_capped(self):
        with mock.patch.object(conditions, "is_target", lambda it: True), \
             mock.patch.object(conditions, "body_text", lambda h: "접수기한: 2027.1.13.(수)까지"):
            auto, _, left = self.go({}, "끊김")
            self.assertEqual((auto["jnu:1"]["fails"], auto["jnu:1"]["read"], left), (1, [], 1))
            again = self.go(auto)[0]["jnu:1"]
            self.assertEqual((again["deadline"], again["read"]), ("2027-01-13", ["본문"]))
            self.assertNotIn("fails", again)
            for _ in range(4):
                auto, done, left = self.go(auto, "끊김")
            self.assertEqual((auto["jnu:1"]["fails"], done, left), (conditions.MAX_TRIES, 0, 0))

    def test_skipped_host_is_not_counted(self):
        with mock.patch.object(conditions, "is_target", lambda it: True):
            self.assertEqual(self.go({}, "이번 수집에서 연달아 끊겨 건너뜀")[0]["jnu:1"]["fails"], 0)


if __name__ == "__main__":
    unittest.main()
