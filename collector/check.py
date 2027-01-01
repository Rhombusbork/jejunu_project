"""저장하기 전 검사 (12/31). 모든 정보원의 글과 공고문 조건이 site/data 에 쓰이기 전에 여기를 한 번 지난다.

뽑는 규칙(conditions.py·collect.py)과 따로 짠 두 번째 눈이다. 뽑는 쪽이 틀려도 여기서 걸리면 그 칸은 비우고
이유만 rejects.json 에 남긴다(번호·칸·값·이유. 글 내용은 적지 않음). 틀린 마감보다 빈 마감이 낫다.
새 오류 종류를 찾으면: tests/test_check.py 에 시험 → 여기나 뽑는 규칙을 고침 → 다시 계산.
"""
import re
from datetime import date, datetime, timedelta, timezone

import status

MAX_AHEAD = {"wevity": 540, "jedaero": 400}   # 글 날짜에서 마감까지 가장 먼 날수. 공모전은 1년 넘는 것도 있다
MAX_AHEAD_ELSE = 200

_D = re.compile(r"(?<![\d./])(?:[’'`‘]?(?P<y>(?:20)?\d\d)\s*[.\-/년]\s*)?(?P<m>\d{1,2})\s*(?P<s>[.\-/월])\s*(?P<d>\d{1,2})"
                r"(?!\d|\s*/\s*\d|\.\d|\s*학년|\s*만점|\s*점)(?P<t>\s*일|\s*\.)?(?:\s*\(\s*(?P<w>[월화수목금토일])\s*\))?")
_DAY = re.compile(r"(?P<d>\d{1,2})\s*(?:일|\.)\s*(?:\(\s*(?P<w>[월화수목금토일])\s*\))?")
_TIME = r"[\s,]*(?:(?:오전|오후|낮|밤)?\s*\d{1,2}\s*(?::\s*\d\d|시(?:\s*\d{1,2}\s*분)?))?\s*"
_TO = re.compile(_TIME + r"(?:부터)?\s*[~∼～〜˜–—\-]\s*")
_END = re.compile(_TIME + r"(?:까지|마감)")
# 날짜 앞에서 가장 가까운 '무슨 날짜인가' 말. 신청 쪽이어야 마감으로 받는다
_OTHER = (r"수강\s*신청|(?:퇴사|환불|취소|포기|철회)(?:\s*신청)?(?:\s*(?:기한|기간))?|교육|운영|강좌|활동|근로\s*기간|근무|발표|선정|합격|증명서|"
          r"입주\s*기간|시험|면접|개강|수업|행사|게시|이수|설명회")
_APPLY = r"(?:신청|접수|모집|제출|지원|응모|공모|교부)(?!\s*(?:자|서|처|대상|자격|구간))|(?:신\s+청|접\s+수|모\s+집|제\s+출|지\s+원|응\s+모|공\s+모)(?=\s*[:：])|마감"
_ROLE = re.compile(f"(?P<other>{_OTHER})|(?P<apply>{_APPLY})")


def _iso(s):
    try:
        return date.fromisoformat(s) if isinstance(s, str) and len(s) == 10 else None
    except ValueError:
        return None


def _tokens(t):
    """글 조각의 날짜들 → [(월, 일, 연도|None, 요일|None, 범위 시작 자리, 끝 자리, 범위의 끝인가)]"""
    out = []
    for m in _D.finditer(t):
        real = m["y"] or m["w"] or m["t"] or m["s"] == "월" or _END.match(t, m.end()) or _goes_on(t, m.end())
        if not real:
            continue                 # "2.4 이상", "버전 3.5" 처럼 날짜 모양이 아닌 숫자
        y = int(m["y"]) if m["y"] else None
        y = y + 2000 if y and y < 100 else y
        is_end, at = bool(re.search(r"[~∼～〜]\s*$", t[: m.start()])), m.start()
        if out and (g := _TO.match(t, out[-1][5])) and g.end() == m.start():
            is_end, at = True, out[-1][4]
        out.append((int(m["m"]), int(m["d"]), y, m["w"], at, m.end(), is_end))
        g = _TO.match(t, m.end())
        if g and not _D.match(t, g.end()) and (e := _DAY.match(t, g.end())):      # "12.23. ~ 28.(월)"
            out.append((int(m["m"]), int(e["d"]), y, e["w"], at, e.end(), True))
    return out


_CLOCK = re.compile(r"\s*\d{1,2}\s*(?::\s*\d\d|시)")


def _goes_on(t, end):
    """날짜 뒤가 '~' 로 이어지는가(그러면 시작일). '1. 11.(월) 09:00 ~ 18:00' 처럼 시각만 이어지는 것은 아니다"""
    m = _TO.match(t, end)
    if m and not re.search(r"[~∼～〜]", m.group(0)) and not _D.match(t, m.end()):
        return False             # "12. 30(수) - 학사학위…" 의 줄표는 다음 항목 표시
    return bool(m) and not (re.search(r"\d", m.group(0)) and _CLOCK.match(t, m.end()))


def why_not_deadline(dl, ev, title=""):
    """근거 조각이 이 날짜를 신청 마감으로 뒷받침하지 않으면 그 이유, 뒷받침하면 None"""
    d = _iso(dl)
    if not d:
        return "날짜 모양이 아님"
    if not ev:
        return "근거 없음"
    t = re.sub(r"\s+", " ", ev)
    t = re.sub(r"(?<!\d)20 (\d\d)(?=\s*[.년])", r"20\1", t)
    why = "근거에 그 날짜가 없음"
    for mo, day, y, wd, at, end, is_end in _tokens(t):
        if (mo, day) != (d.month, d.day) or (y and y != d.year):
            continue
        if wd and "월화수목금토일"[d.weekday()] != wd:
            why = "요일이 안 맞음"
            continue
        if _goes_on(t, end):
            why = "시작일임"
            continue
        roles = list(_ROLE.finditer(t, max(0, at - 60), at))
        if not roles or re.search(r"니다|시오|세요|※", t[roles[-1].end(): at]):
            why = "신청 날짜라는 말이 없음"
            continue
        if roles[-1]["other"] or ("설명회" in title and roles[-1].group(0).startswith("제출")):   # 설명회 글의 시험 서류 기간
            why = "신청이 아닌 날짜"
            continue
        if not (is_end or _END.match(t, end) or re.search(r"기한|마감", t[roles[-1].start(): at])):
            why = "끝 날짜라는 말이 없음"
            continue
        if re.search(r"(?<!\d)2\s*차[^가-힣]{0,12}\d", t[end: end + 60]) or re.match(r"\s*,\s*\d{1,2}\s*[./월]\s*\d", t[end:]):
            why = "날짜가 여럿"
            continue
        if status.MOVED.match(t[end:]):
            why = "늘리거나 바꾸기 전 날짜"
            continue
        return None
    return why


def why_not_range(dl, posted, source=""):
    d, p = _iso(dl), _iso(posted)
    if not d:
        return "날짜 모양이 아님"
    if p and d < p - timedelta(days=1):
        return "글 날짜보다 앞"
    if p and d > p + timedelta(days=MAX_AHEAD.get(source, MAX_AHEAD_ELSE)):
        return "너무 먼 날짜"
    return None


_HEAD = re.compile(r"\s*(?:(?:지원|신청|응모|참가|참여|응시)\s*자격|자격\s*요건|(?:(?:지원|선발|모집|신청|참가|참여|교육)\s*)?대\s*상)")


def why_not_cond(k, v, ev, heading=False):
    """대상 조건 한 칸: 값이 있을 수 있는 범위인가, 근거가 그 값을 말하는가.
    heading: 규칙이 뽑은 것(auto)은 근거가 자격 제목으로 시작해야 한다. AI 가 옮긴 문장에는 제목이 없을 수 있다"""
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    ev = re.sub(r"\s+", " ", ev or "")
    if heading and not _HEAD.match(ev):
        return "자격 구절이 아님"
    if heading and re.search(r"우선\s*선발", ev):
        return "우선선발 조건"
    if k == "income_max":
        if not (num(v) and 0 <= v <= 10):
            return "범위 밖"
        return None if re.search(rf"(?<!\d){int(v)}\s*(?:분위|구간)\s*(?:이하|이내|까지)", ev) else "근거에 그 값이 없음"
    if k == "gpa_min":
        if not (num(v) and 1.0 <= v <= 4.5):
            return "범위 밖"
        if "조기졸업" in ev:
            return "신청 자격이 아닌 성적"
        return None if any(abs(float(x) - v) < 0.005 for x in re.findall(r"\d\.\d{1,2}", ev)) else "근거에 그 값이 없음"
    if k == "year":
        if not (isinstance(v, list) and v and all(num(x) and 1 <= x <= 6 for x in v)):
            return "범위 밖"
        m = re.search(r"(\d)\s*(?:~\s*(\d)\s*)?학년(\s*이상)?", ev)
        if not m:
            return "근거에 그 값이 없음"
        lo, hi = int(m[1]), int(m[2] or m[1])
        if heading and (min(v) != lo or (max(v) < 5 if m[3] else max(v) != hi)):
            return "근거의 학년과 다름"
        return "여러 무리가 같이 적힘" if re.search(r"대학원생|신입|외국인", ev) else None
    if k == "level" and v in (["학부"], ["대학원"]):
        both = re.search(r"학부|대학생", ev) and re.search(r"대학원\s*(?:재학)?\s*생|석사|박사", ev)
        both = both or re.search(r"(?:대학원\s*생|학부\s*생)\s*(?:도|까지)?\s*포함", ev)
        if both:
            return "여러 무리가 같이 적힘"
        return "학위 소지자 조건" if v == ["대학원"] and re.search(r"학위\s*(?:소지|취득|보유|수여)|(?:석사|박사)\s*(?:이상|급|졸업|취득)", ev) else None
    if k == "status" and isinstance(v, list) and "휴학" not in v and "재학" in v:
        if re.search(r"복학\s*예정|휴학생?\s*(?:도|및|포함|,?\s*재학)|재학생?\s*(?:및|,|·|/|또는)\s*(?:휴학|복학|졸업|수료)", ev) and not re.search(r"제외|불가", ev):
            return "휴학·복학 학생도 됨"
        if "졸업예정" in v and re.search(r"\d\s*학기\s*(?:이내|이하|미만|까지)", ev):
            return "학기 수 제한이 있음"
        return None
    if k == "intl":
        return "근거가 국적 조건이 아님" if re.search(r"보유했|재일|재외|동포|자녀가", ev) else None
    if k == "age_max" and not (num(v) and 15 <= v <= 60):
        return "범위 밖"
    return None


def _clear_deadline(o):
    for k in ("deadline", "deadline_src"):
        if k in o:
            o[k] = None
    for k in ("deadline_ev", "deadline_v", "apply_start"):
        o.pop(k, None)


def blocked(items):
    """상태 말 때문에 남은 마감을 보이면 안 되는 글 → {번호: 이유}. 같은 글을 여러 번 올린 것끼리도 맞춘다"""
    out, same = {}, {}
    for it in items:
        same.setdefault(status.key(it["title"]), []).append(it)
        if status.closed(it["title"]) or "마감" in (it.get("state") or ""):
            out[it["id"]] = "이미 마감된 글"
    for group in same.values():
        for a in group:
            for b in group:
                if a is b or status.extended(a["title"]) or not (_iso(a.get("date")) and _iso(b.get("date"))):
                    continue
                gap = (_iso(a["date"]) - _iso(b["date"])).days
                if status.extended(b["title"]) and gap <= 0:
                    out.setdefault(a["id"], "기간을 늘린 글이 따로 있음")
                elif status.closed(b["title"]) and gap <= 3:        # 며칠 뒤 같은 제목은 새 모집일 수 있다
                    out.setdefault(a["id"], "같은 글이 마감됨")
    return out


def dday_base(now):
    """위비티 D-N 을 세기 시작하는 날. 낮 12시(KST)에 바뀌므로 12시 전에는 어제다 (수집 95번 대조: 11:48 까지 어제, 12:20 부터 오늘)"""
    return (now.astimezone(timezone(timedelta(hours=9))) - timedelta(hours=12)).date()


_UNSEEN = re.compile("[\x00-\x1f\x7f\u200b\u200c\u2060\ufeff]")      # 눈에 안 보이는 글자. RSS 가 깨지고 검색이 안 된다 (\u200d 는 이모지를 잇는 글자라 둔다)


def check_items(items, title_deadline, now, fresh=()):
    """글 목록을 검사해 틀린 칸을 비운다 → (남긴 글, 걸린 것 [(번호, 칸, 값, 이유)]).
    title_deadline: collect.deadline_from_title. fresh: 이번에 새로 받은 글 번호(위비티 D-N 대조용)"""
    keep, bad, today = [], [], now.date()
    for it in items:
        dn = it.pop("dn", None)
        iid = it.get("id")
        if not iid or not str(it.get("title") or "").strip() or not re.match(r"https?://", str(it.get("url") or "")):
            bad.append((iid or "?", "item", None, "번호·제목·링크가 없음"))
            continue
        it["title"] = re.sub(r"\s+", " ", _UNSEEN.sub(lambda m: " " if m[0] < " " else "", it["title"])).strip()
        n, link = iid.split(":")[-1], re.search(r"[?&](?:seq|ix|wr_id)=(\d+)", it["url"])
        if link and n.isdigit() and link[1] != n:
            bad.append((iid, "item", None, "링크가 다른 글임"))
            continue
        p = _iso(it.get("date"))
        limit = today + timedelta(days=200 if it["source"] == "jedaero" else 1)     # jedaero 의 날짜는 접수 시작일
        if not p or p.year < 2015 or p > limit:
            bad.append((iid, "date", it.get("date"), "글 날짜가 이상함"))
            it["date"] = str(it.get("first_seen") or today)[:10]      # 처음 본 날로 둔다
        dl, src = it.get("deadline"), it.get("deadline_src")
        if dl:
            why = why_not_range(dl, it["date"], it["source"])
            t = title_deadline(it["title"], it["date"])
            if not why and src in ("body", "ai"):
                why = why_not_deadline(dl, it.get("deadline_ev"), it["title"])
            if not why and src == "title" and dl != t:
                why = "제목과 다름"
            if not why and src == "title":
                d = _iso(dl)
                wds = {x[3] for x in _tokens(it["title"]) if (x[0], x[1]) == (d.month, d.day) and x[3]}
                if wds and "월화수목금토일"[d.weekday()] not in wds:
                    why = "요일이 안 맞음"
            if not why and it["source"] == "wevity" and iid in fresh:
                # 뽑는 쪽이 넘긴 N 으로 다시 셈한다
                if dn != "지난 값" and (dn is None or _iso(dl) != dday_base(now) + timedelta(days=dn)):
                    why = "D-N 과 다름"
            if why:
                bad.append((iid, "deadline", dl, why))
                _clear_deadline(it)
                if t and src != "title":
                    it["deadline"], it["deadline_src"] = t, "title"
            elif t and t != dl:                       # 제목에 다른 마감이 적혀 있으면 제목이 이긴다
                bad.append((iid, "deadline", dl, "제목과 다름"))
                _clear_deadline(it)
                it["deadline"], it["deadline_src"] = t, "title"
        if it.get("apply_start") and not (it.get("deadline") and _iso(it["apply_start"]) and it["apply_start"] <= it["deadline"]):
            bad.append((iid, "apply_start", it.pop("apply_start"), "시작이 끝보다 늦음"))
        keep.append(it)
    stop = blocked(keep)
    for it in keep:
        dl = it.get("deadline")
        if dl and it["id"] in stop and (dl >= today.isoformat() or "늘린" in stop[it["id"]]):   # 지난 마감은 화면에 '마감'으로 나오니 둔다
            bad.append((it["id"], "deadline", dl, stop[it["id"]]))
            _clear_deadline(it)
    return keep, bad


def check_conds(auto, by_id, title_deadline, now=None, titles=None):
    """공고문에서 뽑은 것(auto·ai) 검사. 틀린 칸을 지우고 걸린 것을 돌려준다.
    titles: 공고문을 읽을 때의 제목 {번호: 제목}. ai 에는 제목이 없어서 따로 받는다"""
    bad, stop = [], blocked(by_id.values())
    today = (now or datetime.now(timezone(timedelta(hours=9)))).date().isoformat()
    for iid, a in auto.items():
        it = by_id.get(iid)
        if a.get("deadline"):
            dl = a["deadline"]
            why = why_not_deadline(dl, a.get("deadline_ev"), (it or a).get("title") or "")
            if not why and it:
                t = title_deadline(it["title"], it.get("date"))
                why = why_not_range(dl, it.get("date"), it["source"]) or ("제목과 다름" if t and t != dl else None)
                then = a.get("title") or (titles or {}).get(iid)
                if not why and then and status.extended(it["title"]) and not status.extended(then):
                    why = "읽은 뒤에 기간을 늘린 글"
                if not why and iid in stop and (dl >= today or "늘린" in stop[iid]):
                    why = stop[iid]
            if why:
                bad.append((iid, "deadline", dl, why))
                for k in ("deadline", "deadline_ev", "apply_start"):
                    a.pop(k, None)
            elif a.get("apply_start") and not (_iso(a["apply_start"]) and a["apply_start"] <= dl):
                bad.append((iid, "apply_start", a.pop("apply_start"), "시작이 끝보다 늦음"))
        for k in list(a.get("cond") or {}):
            why = why_not_cond(k, a["cond"][k], (a.get("ev") or {}).get(k), heading="cv" in a)
            if why:
                bad.append((iid, k, a["cond"].pop(k), why))
                (a.get("ev") or {}).pop(k, None)
    return bad


def merge_log(prev, bad, ids, today):
    """rejects.json 에 쓸 목록. 같은 것은 처음 걸린 날을 지키고, 사라진 글의 것은 뺀다"""
    out = {(r["id"], r["field"], str(r["value"])): r for r in (prev or []) if r["id"] in ids}
    for iid, field, value, why in bad:
        out.setdefault((iid, field, str(value)), {"id": iid, "field": field, "value": value, "why": why, "at": today})
    return sorted(out.values(), key=lambda r: (r["at"], r["id"], r["field"]), reverse=True)[:300]
