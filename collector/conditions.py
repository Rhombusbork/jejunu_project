"""공고문을 읽어 대상 조건(소득분위·평점·학년·국적·과정·학적)을 뽑는다. collect.py 가 부른다.

- 대상: 장학·모집·선발 글 중 아직 안 읽은 것. 결과·합격·명단 글은 개인정보 때문에 열지 않는다.
- 읽는 것: 글 본문(상세 페이지) + 첨부 중 PDF·HWP·HWPX 두 개까지. 그림(포스터)은 읽지 않는다.
- 학교 사이트 예절: 한 번 돌 때 새 글 MAX_ITEMS 개까지, 요청 사이 2.5초(Fetcher), 같은 제목은 한 번만.
  한 번 읽은 글은 다시 열지 않는다 (conditions.json 의 auto 에 남김).
- 저장하는 것: 뽑은 조건과 근거 문장 조각(조건마다 80자 안쪽)만. 본문·첨부 원문은 저장하지 않는다.
- 뽑은 조건은 화면에 "공고문 자동"으로 표시한다. 규칙으로 뽑아 틀릴 수 있으니 근거 문장을 같이 보여 준다.

python collector/conditions.py --test FILE...   # 받아 둔 pdf/hwp/txt 로 규칙만 시험
"""
import io
import re
import struct
import sys
import zlib
import zipfile

MAX_ITEMS = 6            # 한 번 돌 때 새로 읽을 글 수 (요청 = 글마다 본문 1 + 첨부 2 까지)
# AI 읽기 (12/1, Claude 구독). 환경변수 AI_QUEUE 에 폴더를 주면, 규칙으로 덜 읽힌 글의 글자를 그 폴더에 남긴다.
# Actions 에서 Claude 가 읽고(ai_read), collector/ai_merge.py 가 conditions.json 의 ai 에 넣는다. 폴더는 커밋하지 않는다.
AI_FIELDS = ["income_max", "gpa_min", "year", "intl", "level", "status", "gender", "age_max", "jeju"]
AI_MAX_CHARS = 14000     # 글 하나에서 Claude 에게 넘기는 글자 수
MAX_FILES = 2
MAX_BYTES = 10 * 1024 * 1024
SOURCES = {"jnu", "dept", "dormitory", "intl", "clip"}   # 같은 학교 CMS(act=view·download)
WANT = ["장학", "근로", "모집", "선발", "지원", "신청", "참가자", "참여자", "교류수학", "인턴", "연수"]
SKIP = ["결과", "합격", "명단", "당첨", "발표", "선정자", "채용", "공무원", "계약직"]


def is_target(it):
    t = it["title"]
    return (it["source"] in SOURCES and it.get("url")
            and (it.get("category") == "장학" or any(w in t for w in WANT))
            and not any(w in t for w in SKIP))


# ---------- 글자 뽑기 ----------

def pdf_text(b):
    import pypdf
    r = pypdf.PdfReader(io.BytesIO(b))
    return "\n".join((p.extract_text() or "") for p in r.pages[:10])


# HWP 5 본문 문단 글자(HWPTAG_PARA_TEXT=67). 제어 문자 중 일부는 뒤에 7글자(14바이트)를 더 차지한다
_EXT = {1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23}


def _para(data):
    out, i, n = [], 0, len(data) // 2
    while i < n:
        c = struct.unpack_from("<H", data, i * 2)[0]
        if c < 32:
            if c in _EXT or c in (4, 5, 6, 7, 8, 9, 19, 20):
                i += 8
                continue
            out.append("\n" if c in (10, 13) else " ")
            i += 1
            continue
        out.append(chr(c))
        i += 1
    return "".join(out)


def hwp_text(b):
    import olefile
    ole = olefile.OleFileIO(io.BytesIO(b))
    comp = bool(ole.openstream("FileHeader").read()[36] & 1)
    secs = sorted([e for e in ole.listdir() if e[0] == "BodyText"], key=lambda e: int(re.sub(r"\D", "", e[1]) or 0))
    out = []
    for e in secs:
        data = ole.openstream(e).read()
        if comp:
            data = zlib.decompress(data, -15)
        i = 0
        while i + 4 <= len(data):
            h = struct.unpack_from("<I", data, i)[0]
            tag, size = h & 0x3FF, (h >> 20) & 0xFFF
            i += 4
            if size == 0xFFF:
                size = struct.unpack_from("<I", data, i)[0]
                i += 4
            if tag == 67:
                out.append(_para(data[i:i + size]))
            i += size
    return "\n".join(out)


def hwpx_text(b):
    z = zipfile.ZipFile(io.BytesIO(b))
    parts = sorted(n for n in z.namelist() if re.match(r"Contents/section\d+\.xml", n))
    return "\n".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore")) for n in parts)


def clean_text(t):
    """HWP 는 이모지 같은 글자를 반쪽 둘로 준다. 붙여 두지 않으면 저장할 때 오류가 난다 (12/31)"""
    return t.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def file_text(name, b):
    return clean_text(_file_text(name, b))


def _file_text(name, b):
    n = name.lower()
    if b[:4] == b"%PDF" or n.endswith(".pdf"):
        return pdf_text(b)
    if b[:4] == b"\xd0\xcf\x11\xe0" and n.endswith(".hwp"):
        return hwp_text(b)
    if b[:2] == b"PK" and n.endswith(".hwpx"):
        return hwpx_text(b)
    return ""


def body_text(html):
    from bs4 import BeautifulSoup
    s = BeautifulSoup(html, "html.parser")
    el = s.select_one(".board-view .view-contents") or s.select_one(".view-contents") or s.select_one(".board-view")
    return clean_text(el.get_text(" ")) if el else ""


# ---------- 조건 뽑기 ----------

def norm(t):
    t = t.replace(" ", " ")
    t = re.sub(r"[ \t]+", " ", t)
    # "4.0 / 4.5", "6 분위", "3 학년" 처럼 띄어 쓴 것을 붙인다
    t = re.sub(r"(\d)\s*([./~])\s*(\d)", r"\1\2\3", t)
    t = re.sub(r"(\d)\s+(분위|구간|학년|학기)", r"\1\2", t)
    return t


SECTION = re.compile(r"(지원\s*자격|신청\s*자격|지원\s*대상|선발\s*대상|모집\s*대상|자격\s*요건|신청\s*대상|참가\s*자격|대\s*상\s*[:：])")


def qualify_part(t):
    """'지원 자격' 같은 제목 뒤 700자. 없으면 앞쪽 1500자"""
    m = SECTION.search(t)
    return t[m.start(): m.start() + 700] if m else t[:1500]


def snip(t, m, w=34):
    a, b = max(0, m.start() - w), min(len(t), m.end() + w)
    return ("…" if a else "") + " ".join(t[a:b].split()) + ("…" if b < len(t) else "")


NEG = re.compile(r"^[^\n.]{0,16}?(제외|불가|안\s*됨|지원\s*불가|지급\s*불가)")


def first_pos(pat, t):
    """뒤에 '제외·불가'가 바로 붙은 것은 조건이 아니라 빼는 말이라 건너뛴다"""
    for m in re.finditer(pat, t):
        if not NEG.match(t[m.end():]):
            return m
    return None


def extract(text):
    """→ (cond, ev). cond 는 화면(elig.js)과 같은 칸 이름"""
    t = norm(text)
    q = qualify_part(t)
    cond, ev = {}, {}

    # 소득분위: "소득분위 6분위 이내", "학자금 지원구간 8구간 이하"
    m = re.search(r"(소득\s*분위|학자금\s*지원\s*구간|지원\s*구간|소득\s*구간)[^\n.]{0,40}?(\d{1,2})(분위|구간)\s*(이하|이내|까지)", t)
    if m and 1 <= int(m.group(2)) <= 10:
        cond["income_max"], ev["income_max"] = int(m.group(2)), snip(t, m)

    # 평점: "3.0/4.5 이상", "평점 평균이 3.0/4.5 이상" (4.3 만점만 있으면 4.5 로 바꿔 보지 않는다)
    m = re.search(r"(\d\.\d{1,2})/4\.5[^\n]{0,24}?이상", t) or re.search(r"(평점|평균\s*평점|학점|성적)[^\n.]{0,16}?(\d\.\d{1,2})\s*이상", t)
    if m:
        v = float(m.group(1) if m.re.pattern.startswith("(\\d") else m.group(2))
        if 1.0 <= v <= 4.5:
            cond["gpa_min"], ev["gpa_min"] = v, snip(t, m)

    # 학년 (지원 자격 부분에서만). 지금(가을) 공고의 "N학년 1학기 진학 예정"은 지금 N-1학년
    years = set()
    m = re.search(r"(\d)학년\s*1학기\s*\)?\s*(진학|진급)?\s*예정", q)
    if m:
        years.add(int(m.group(1)) - 1)
        ev["year"] = snip(q, m)
    m2 = re.search(r"(\d)학년\s*이상", q)
    if m2:
        lo = int(m2.group(1)) - (1 if re.search(r"진학\s*예정자?\s*포함", q) else 0)
        years |= set(range(max(1, lo), 6))
        ev["year"] = snip(q, m2)
    m3 = re.search(r"(\d)~(\d)학년", q)
    if m3 and re.search(r"→|확대", q[max(0, m3.start() - 12): m3.end() + 12]):
        m3 = None   # "'28년 1~2학년 → …" 같은 앞으로의 계획
    if m3 and not years:
        years |= set(range(int(m3.group(1)), int(m3.group(2)) + 1))
        ev["year"] = snip(q, m3)
    if years:
        cond["year"] = sorted(y for y in years if 1 <= y <= 5)

    # 국적
    m = re.search(r"대한민국\s*국적", q)
    if m:
        cond["intl"], ev["intl"] = False, snip(q, m)
    elif (m := re.search(r"외국인\s*(유학생|학생)\s*(만|대상|에\s*한함|에\s*한하여)", q)):
        cond["intl"], ev["intl"] = True, snip(q, m)

    # 과정: 학부생만 / 대학원생만
    ug, gr = first_pos(r"학부\s*(생|재학생|\d학년)", q), first_pos(r"대학원\s*(생|재학생)|석사\s*과정|박사\s*과정", q)
    both = re.search(r"학부\s*(및|·|/|와|,|\(?및\)?)\s*대학원", t)
    if both:
        pass        # "학부 및 대학원생" → 둘 다 대상
    elif ug and not gr:
        cond["level"], ev["level"] = ["학부"], snip(q, ug)
    elif gr and not ug:
        cond["level"], ev["level"] = ["대학원"], snip(q, gr)

    # 학적: 재학생 (휴학생 제외)
    m = re.search(r"휴학\s*(생|예정자)?[^\n]{0,14}?(제외|불가)", q) or re.search(r"재학\s*생|재학\s*중인\s*(학생|자|학부생)", q)
    if m and not m.group(0).startswith("휴학") and first_pos(r"휴학\s*생", q):
        m = None    # "재학생 및 휴학생" 처럼 휴학생도 되는 글
    if m:
        cond["status"], ev["status"] = ["재학"], snip(q, m)

    # 성별 (드묾): "여학생에 한함", "여학생만"
    m = re.search(r"(여|남)학생\s*(만|에\s*한함|에\s*한하여|대상)", q)
    if m:
        cond["gender"], ev["gender"] = m.group(1), snip(q, m)

    return cond, ev


# ---------- 마감일 (12/1) ----------
# 제목에 마감일이 없는 글이 많다(214건 중 25건만 있음). 본문·첨부의 "신청기간 … ~ 12. 5.(금)" 에서 끝 날짜를 뽑는다.
# 12/31 다시 씀: 잘못된 마감은 없는 것보다 나쁘다. 신청 말 바로 뒤의, 모양이 확실한 날짜만 읽고 애매하면 비운다.
#  - 읽지 않는 것: 성적(1.4/4.3, 2.4 이상), 항목 번호("4. 2027학년도"), 교육·운영·강좌 기간, 발표일, 증명서 내는 날
#  - 범위의 끝이 날짜가 아니거나("~ 선발 시") 2차가 이어지면 하나로 못 정하니 비운다
# 시험: collector/tests/test_deadlines.py
RULE_V = 2               # 규칙을 바꾸면 올린다. 저장된 결과의 v 가 이보다 낮으면 믿지 않는다
_WD = r"(?:\s*\(\s*[월화수목금토일]\s*\))?"
_SEP = r"\s*[.\-/월]\s*"
_DATE = re.compile(r"(?<![\d./])(?:[’'`‘]?((?:20)?\d\d)\s*[.\-/년]\s*)?(\d{1,2})" + _SEP + r"(\d{1,2})(?!\d|\s*학년|\s*[/:]\s*\d|\.\d)\s*일?\s*\.?" + _WD)
_DAY = re.compile(r"(\d{1,2})(?!\d)\s*(?:일|\.)\s*" + _WD)     # "12.23. ~ 28.(월)" 의 28
_TIME = r"(?:[\s,]*(?:오전|오후|낮|밤)?\s*\d{1,2}\s*(?::\s*\d\d|시(?:\s*\d{1,2}\s*분)?))?"
_TILDE = re.compile(_TIME + r"\s*(?:부터)?\s*[~∼～〜˜–—\-]\s*")
_UNTIL = re.compile(_TIME + r"\s*까지")
_ACT = r"(?:신청|접수|모집|제출|지원|응모|공모)"
_KEY = re.compile(_ACT + r"(?:\s*(?:및|·|,)\s*(?:서류\s*)?" + _ACT + r")?\s*(?P<k>기간|기한|마감\s*일?|일정|일시|일자|방법)?")
_GAP_WORDS = re.compile(r"구\s*분|일\s*시|비\s*고|내용|1\s*차|및\s*제출처|학부|대학원생?")
_NOT_APPLY = re.compile(r"퇴사|환불|취소|포기|철회|입주기간\s*연장|수강\s*$")


def _year(y):
    return None if not y else int(y) if len(y) == 4 else 2000 + int(y)


def _near(y, mo, d, base):
    """연도가 없으면 base 와 가장 가까운 해"""
    from datetime import date
    out = []
    for yr in ([_year(y)] if y else [base.year - 1, base.year, base.year + 1]):
        try:
            out.append(date(yr, int(mo), int(d)))
        except ValueError:
            pass
    return min(out, key=lambda x: abs((x - base).days)) if out else None


def _read(t, k, base):
    """신청 말 k 뒤를 읽는다 → (시작, 끝) / None(여기엔 날짜 없음, 다음 말로) / False(날짜는 있는데 하나로 못 정함)"""
    from datetime import timedelta
    kind = re.sub(r"\s|일$", "", k.group("k") or "")
    win = t[k.end(): k.end() + 160]
    m = _DATE.search(win)
    if not m or m.start() > 40:
        return None
    gap = win[: m.start()]
    lead = re.search(r"[~∼～〜]\s*$", gap)
    gap = re.sub(r"\([^()\d]{0,30}\)", "", gap)      # "졸업신청 (기수료생, 조기졸업신청자) 12.21."
    if re.search(r"[가-힣A-Za-z0-9]", _GAP_WORDS.sub("", gap)):
        return None              # 사이에 다른 말이 끼면 그 날짜는 신청 날짜가 아닐 수 있다
    d1 = _near(m.group(1), m.group(2), m.group(3), base)
    if not d1:
        return None
    rest = win[m.end():]
    if lead or (u := _UNTIL.match(rest)):
        st, end, after = None, d1, rest
    elif kind == "방법":
        return None
    elif (w := _TILDE.match(rest)):
        r = rest[w.end():]
        if (m2 := _DATE.match(r)):
            end = _near(m2.group(1), m2.group(2), m2.group(3), d1 + timedelta(days=60))
        elif (m2 := _DAY.match(r)):
            end = _near(str(d1.year), d1.month, m2.group(1), d1)
        else:
            return False         # "~ 선발 시", "~ 종료 안내 시"
        if not end or end < d1 or (end - d1).days > 250:
            return False
        st, after = d1, r[m2.end():]
    elif kind in ("기한", "마감"):
        st, end, after = None, d1, rest
    else:
        return False if kind else None        # 날짜 하나뿐: 시작인지 끝인지 모른다
    if re.search(r"(?<!\d)2\s*차[^가-힣]{0,12}\d", after[:90]):
        return False             # 2차 접수가 이어진다: 1차 끝을 마감이라 하면 안 된다
    if (c := re.match(r"\s*,\s*", after)) and _DATE.match(after[c.end():]):
        return False             # "1.29.(금), 2.1.(월), 2.2.(화)" 날짜 여러 개
    return st, end


def mask(t):
    """근거 조각은 공개 저장소에 올라간다: 전화번호·메일 주소는 가린다"""
    t = re.sub(r"\(?0\d{1,2}\)?\s*[-.)]\s*\d{3,4}\s*[-.]\s*\d{4}(?:\s*[,~]\s*\d{4})*", "(전화)", t)
    return re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "(메일)", t)


def deadline(text, posted, title=""):
    """→ (YYYY-MM-DD, 근거 조각), 못 찾으면 (None, None), 있는데 하나로 못 정하면 (None, ""). posted 는 글 날짜(문자열)"""
    from datetime import date, timedelta
    try:
        base = date.fromisoformat(posted) if posted else date.today()
    except ValueError:
        base = date.today()
    t = re.sub(r"\s+", " ", text.replace("\xa0", " "))
    t = re.sub(r"(?<!\d)20 (\d\d)(?=\s*[.년])", r"20\1", t)     # "20 26.12.15" 로 갈라진 연도
    DEADLINE_START[0] = None
    for k in _KEY.finditer(t):
        if _NOT_APPLY.search(t[max(0, k.start() - 14): k.start()]):
            continue
        if "설명회" in title and k.group(0).startswith("제출"):
            continue             # 설명회 글의 '제출기간'은 시험 서류 기간
        r = _read(t, k, base)
        if r is None:
            continue
        if r is False:
            return None, ""
        st, end = r
        if not base - timedelta(days=1) <= end <= base + timedelta(days=200):
            continue
        if st and (end - st).days <= 120:
            DEADLINE_START[0] = st.isoformat()
        a, b = max(0, k.start() - 30), k.end() + 75        # 끝 날짜까지 보이게
        return end.isoformat(), ("…" if a else "") + mask(t[a:b].strip()) + ("…" if b < len(t) else "")
    return None, None


DEADLINE_START = [None]   # deadline() 이 마지막으로 찾은 신청 시작일 (돌려주는 값 모양을 안 바꾸려고 따로 둠)


# ---------- collect.py 에서 부르기 ----------

def drop_stale(auto, items):
    """예전 규칙(v 가 RULE_V 와 다름)이 본문에서 읽은 마감을 지운다. 글을 다시 열지는 않는다. → 지운 글 수
    지운 뒤에는 collect.py 가 새 규칙으로 읽은 auto 값으로 다시 채운다"""
    for a in auto.values():
        if a.get("deadline") and a.get("v") != RULE_V:
            for k in ("deadline", "deadline_ev", "apply_start"):
                a.pop(k, None)
    n = 0
    for it in items:
        if it.get("deadline_src") != "body":
            continue
        a = auto.get(it["id"])
        if it.get("deadline_v") == RULE_V and (a is None or a.get("deadline") == it["deadline"]):
            continue
        it["deadline"] = it["deadline_src"] = None
        for k in ("deadline_ev", "deadline_v", "apply_start"):
            it.pop(k, None)
        n += 1
    return n


def needs_ai(a):
    """규칙으로 마감일이나 조건을 못 찾은 글 → AI 에게"""
    return not a.get("deadline") or len(a.get("cond") or {}) < 2


def queue_for_ai(qdir, it, texts, a):
    """Claude 가 읽을 글자 파일 하나. 첫 줄들은 우리가 아는 것, 그 아래는 공고문 글자(믿지 말 것)"""
    import os
    from pathlib import Path
    q = Path(qdir)
    q.mkdir(parents=True, exist_ok=True)
    body = "\n\n".join(" ".join(t.split()) for t in texts if t)[:AI_MAX_CHARS]
    if len(body) < 80:
        return False
    name = re.sub(r"[^A-Za-z0-9_-]", "_", it["id"]) + ".txt"
    (q / name).write_text(
        f"id: {it['id']}\ntitle: {it['title']}\nposted: {it.get('date') or ''}\n"
        f"rule_found: {json_dump(a.get('cond') or {})}\nrule_deadline: {a.get('deadline') or ''}\n"
        f"----- 공고문 글자 (본문·첨부) -----\n{body}\n", encoding="utf-8")
    return True


def json_dump(o):
    import json
    return json.dumps(o, ensure_ascii=False)


def update(f, items, prev, today, log=print, ai_done=None):
    """prev: 이전 conditions.json 의 auto ({id: {...}}). 새 글을 MAX_ITEMS 개까지 읽어 더한 dict 를 돌려준다.
    AI_QUEUE 가 있으면 규칙으로 덜 읽힌 글을 AI 줄에 넣는다. 예전에 읽은 글도 남는 몫(MAX_ITEMS)만큼 다시 열어 넣는다.
    ai_done: 이미 AI 가 읽은 id 들 (다시 넣지 않음)"""
    import os
    qdir = os.environ.get("AI_QUEUE")
    ai_done = set(ai_done or [])
    auto = dict(prev or {})
    by_title = {}
    for k, v in auto.items():
        if v.get("title"):
            by_title[v["title"]] = k
    todo = [it for it in items if is_target(it) and it["id"] not in auto]
    todo.sort(key=lambda it: it.get("date") or "", reverse=True)
    done = 0
    for it in todo:
        if it["title"] in by_title:   # 학과가 다시 올린 같은 글: 다시 열지 않고 결과를 같이 쓴다
            auto[it["id"]] = dict(auto[by_title[it["title"]]], same_as=by_title[it["title"]])
            continue
        if done >= MAX_ITEMS:
            break
        done += 1
        texts, read = [], []
        try:
            texts.append(body_text(f.get(it["url"])))
            read.append("본문")
        except Exception as e:
            log(f"  조건 {it['id']}: 본문 실패 {e}")
        for a in [a for a in it.get("attachments", []) if re.search(r"\.(pdf|hwp|hwpx)$", a["name"], re.I)][:MAX_FILES]:
            try:
                b = f.get_bytes(a["url"], MAX_BYTES)
                if b:
                    texts.append(file_text(a["name"], b))
                    read.append(a["name"][:40])
            except Exception as e:
                log(f"  조건 {it['id']}: 첨부 실패 {a['name'][:30]} {type(e).__name__}")
        cond, ev = {}, {}
        for t in texts:          # 본문 → 첨부 순. 먼저 찾은 것을 쓴다
            c, e = extract(t)
            for k, v in c.items():
                if k not in cond:
                    cond[k], ev[k] = v, e[k]
        auto[it["id"]] = {"title": it["title"], "cond": cond, "ev": ev, "read": read, "checked": today, "v": RULE_V}
        for t in texts:
            dl, dev = deadline(t, it.get("date"), it["title"])
            if dl:
                auto[it["id"]]["deadline"], auto[it["id"]]["deadline_ev"] = dl, dev
                if DEADLINE_START[0]:
                    auto[it["id"]]["apply_start"] = DEADLINE_START[0]
                break
            if dev == "":        # 본문에서 하나로 못 정했으면 첨부의 다른 날짜로 메우지 않는다
                break
        by_title[it["title"]] = it["id"]
        log(f"  조건 {it['id']}: {cond or '못 찾음'} ({', '.join(read) or '못 읽음'})")
        if qdir and needs_ai(auto[it["id"]]) and queue_for_ai(qdir, it, texts, auto[it["id"]]):
            auto[it["id"]]["ai_q"] = today
    left = len([it for it in todo if it["id"] not in auto])
    # 예전에 규칙으로만 읽은 글: 남은 몫만큼 다시 열어 AI 줄에 (글마다 한 번, ai_q 로 표시)
    if qdir:
        old = [it for it in items if it["id"] in auto and not auto[it["id"]].get("same_as")
               and not auto[it["id"]].get("ai_q") and it["id"] not in ai_done and needs_ai(auto[it["id"]])]
        old.sort(key=lambda it: it.get("date") or "", reverse=True)
        for it in old[: max(0, MAX_ITEMS - done)]:
            texts = []
            try:
                texts.append(body_text(f.get(it["url"])))
            except Exception as e:
                # 학교 사이트가 연결을 끊는 중이면 더 두드리지 않는다. 표시(ai_q)도 하지 않아 다음에 다시 시도
                log(f"  AI 줄 {it['id']}: 본문 실패, 이번엔 멈춤 {e}"[:160])
                break
            for at in [x for x in it.get("attachments", []) if re.search(r"\.(pdf|hwp|hwpx)$", x["name"], re.I)][:MAX_FILES]:
                try:
                    bb = f.get_bytes(at["url"], MAX_BYTES)
                    if bb:
                        texts.append(file_text(at["name"], bb))
                except Exception as e:
                    log(f"  AI 줄 {it['id']}: 첨부 실패 {type(e).__name__}")
            if queue_for_ai(qdir, it, texts, auto[it["id"]]):
                auto[it["id"]]["ai_q"] = today
                log(f"  AI 줄 {it['id']}: 넣음 (예전 글)")
            elif texts:
                auto[it["id"]]["ai_q"] = today      # 읽었는데 글자가 거의 없음(그림 공고 등) → 다시 열지 않음
    return auto, done, left


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--test":
        for p in sys.argv[2:]:
            b = open(p, "rb").read()
            t = b.decode("utf-8", "ignore") if p.endswith((".txt", ".html")) else file_text(p, b)
            if p.endswith(".html"):
                t = body_text(t)
            c, e = extract(t)
            print(p, c)
            for k, v in e.items():
                print("   ", k, "←", v)
