#!/usr/bin/env python3
"""제주대 공지·학식 수집기.

sources.json 에 적힌 곳의 첫 페이지만 받아 site/data/items.json, meals.json 을 만든다.
장학·모집 글은 본문과 첨부(PDF·HWP)도 열어 대상 조건을 뽑는다 (conditions.py, 한 번에 6건까지, 글마다 한 번만).

- 학교 사이트는 robots.txt 가 전체 차단이다. 첫 페이지만, 요청 사이 2~3초, 원문 링크 필수 (07 5절).
- 학교 서버가 중간 인증서를 보내지 않아서 certs/ 의 중간 인증서를 시스템 루트와 합쳐 검증한다.
  verify=False 는 쓰지 않는다.
- 한 곳이 실패해도 나머지는 계속한다. 실패했거나 0건이면 그곳의 이전 데이터를 그대로 둔다.
- 이전 items.json 과 합쳐서 first_seen(처음 본 시각)을 지키고, 최근 60일 글만 남긴다.

쓰는 법:
  python collector/collect.py            # 수집해서 site/data 에 씀
  python collector/collect.py --cache D  # 받은 원본을 D 에 저장하고, 있으면 다시 받지 않음 (개발용)
끝날 때 실패한 곳이 있으면 종료 코드 1 (Actions 가 실패 메일을 보내게). 규칙 시험이 깨져 있으면 아무것도 쓰지 않고 2.
"""
import argparse
import hashlib
import html
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from urllib.parse import urljoin

import certifi
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

import check
import health

ROOT = Path(__file__).resolve().parent.parent
OUT_DIRS = [ROOT / "site" / "data"]
KST = timezone(timedelta(hours=9))
UA = "jnu-moa/0.1 (HRA student project; +https://github.com/Rhombusbork/jejunu_project)"
KEEP_DAYS = 60
PAUSE = 2.5
RETRY_WAITS = [10, 30, 60]   # 연결이 끊기면 이만큼 쉬고 다시 (12/1)
HOST_FAILS = 3              # 한 호스트가 연달아 이만큼 끝내 실패하면 이번 수집에서 건너뜀

NOW = datetime.now(KST).replace(microsecond=0)
NOW_S = NOW.isoformat()
TODAY = NOW.date()
# 학교 CMS(본부·생활관·국제교류·진로취업·학과·학식·학사일정) 건너뛰기 (12/1). 학교가 GitHub 러너 연결을 끊어서,
# 학교 쪽은 사용자 PC(비서 엔진, collector/pc_collect.sh)가 모으고 GitHub 는 학교 밖 정보원만 모은다.
# 건너뛴 곳은 지난 데이터를 그대로 두고 실패로 치지 않는다. 누가 모았는지는 items.json 의 collector 에 남긴다.
SKIP_SCHOOL = os.environ.get("SKIP_SCHOOL") == "1"
COLLECTOR_BY = os.environ.get("COLLECTOR_BY", "manual")


# ---------- 받기 ----------

def ca_bundle():
    """시스템(certifi) 루트 + 학교 중간 인증서를 합친 임시 번들 경로."""
    parts = [Path(certifi.where()).read_text()]
    for pem in sorted((ROOT / "certs").glob("*.pem")):
        parts.append(pem.read_text())
    f = tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False)
    f.write("\n".join(parts))
    f.close()
    return f.name


class LegacyTLS(HTTPAdapter):
    """jedaero 는 DH 키가 작은 구형 TLS 라서 SECLEVEL=0. 인증서 검증은 켜 둔다."""

    def __init__(self, cafile, **kw):
        self.cafile = cafile
        super().__init__(**kw)

    def init_poolmanager(self, *a, **kw):
        ctx = ssl.create_default_context(cafile=self.cafile)
        ctx.set_ciphers("DEFAULT@SECLEVEL=0")
        kw["ssl_context"] = ctx
        return super().init_poolmanager(*a, **kw)


class Fetcher:
    def __init__(self, cache_dir=None):
        self.bundle = ca_bundle()
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.s.verify = self.bundle
        self.s.mount("https://jedaero.", LegacyTLS(self.bundle))
        self.cache = Path(cache_dir) if cache_dir else None
        self.last = 0.0
        self.count = 0
        self.dead = {}

    def _request(self, url, **kw):
        """연결이 중간에 끊겨도 이어 가게 (12/1). 학교 CMS 는 연결을 자주 끊는다(RemoteDisconnected).
        - 끊기면 묵은 연결을 버리고(새 연결로) 10초 → 30초 → 60초 쉬며 세 번까지 다시 한다.
        - 한 주소(호스트)가 연달아 HOST_FAILS 번 끝내 실패하면 이번 수집에서는 그 호스트를 더 두드리지 않는다
          (막힌 곳에 요청을 쌓지 않으려고. 그 정보원은 지난 데이터를 쓴다)."""
        host = re.sub(r"^https?://([^/]+).*", r"\1", url)
        if self.dead.get(host, 0) >= HOST_FAILS:
            raise requests.ConnectionError(f"{host}: 이번 수집에서 연달아 끊겨 건너뜀")
        for attempt, rest in enumerate(RETRY_WAITS + [None]):
            wait = PAUSE - (time.time() - self.last)
            if wait > 0:
                time.sleep(wait)
            try:
                r = self.s.get(url, **kw)
                self.dead[host] = 0
                return r
            except (requests.ConnectionError, requests.Timeout) as e:
                if rest is None:
                    self.dead[host] = self.dead.get(host, 0) + 1
                    raise
                print(f"    끊김, {rest}초 뒤 다시 ({attempt + 1}/{len(RETRY_WAITS)}): {type(e).__name__}", file=sys.stderr)
                self.s.close()          # 서버가 닫은 연결을 다시 쓰지 않게 연결 묶음을 비운다
                time.sleep(rest)
            finally:
                self.last = time.time()
                self.count += 1

    def get(self, url):
        if self.cache:
            p = self.cache / (hashlib.md5(url.encode()).hexdigest() + ".txt")
            if p.exists():
                return p.read_text(encoding="utf-8")
        r = self._request(url, timeout=30)
        r.raise_for_status()
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding
        text = r.text
        if self.cache:
            self.cache.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return text


    def api_json(self, url, params, secret, pause=0.6):
        """공공 API (K-MOOC·온통청년, 12/1). 키가 든 주소는 오류 문구에도 남기지 않는다
        (오류가 sources 에 적혀 공개 저장소·사이트에 올라가므로)."""
        wait = pause - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        try:
            r = self.s.get(url, params=params, timeout=30)
        except requests.RequestException as e:
            raise RuntimeError(type(e).__name__) from None
        finally:
            self.last = time.time()
            self.count += 1
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise RuntimeError("JSON 아님: " + re.sub(r"\s+", " ", r.text[:120]).replace(secret, "***")) from None

    def get_bytes(self, url, limit):
        """첨부 받기 (공고문 조건 읽기용). limit 바이트를 넘으면 받지 않고 None. 간격은 get 과 같다"""
        if self.cache:
            p = self.cache / (hashlib.md5(url.encode()).hexdigest() + ".bin")
            if p.exists():
                return p.read_bytes()
        r = self._request(url, timeout=60, stream=True)
        r.raise_for_status()
        if int(r.headers.get("Content-Length") or 0) > limit:
            r.close()
            return None
        b = r.raw.read(limit + 1, decode_content=True)
        r.close()
        if len(b) > limit:
            return None
        if self.cache:
            self.cache.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b)
        return b


# ---------- 도움 ----------

DATE_RE = re.compile(r"(20\d\d)[.\-/](\d{1,2})[.\-/](\d{1,2})")


def find_date(text):
    m = DATE_RE.search(text or "")
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
    except ValueError:
        return None


def seq_of(href):
    m = re.search(r"seq=(\d+)", href or "")
    return m[1] if m else None


def norm_title(t):
    """중복 찾기용: [11.26. 내용추가] 같은 머리말, 공백·기호를 지운다."""
    # [추가모집]·[기간연장]·[재공고] 는 지우지 않는다: 원래 글과 합치면 새로 열린 모집이 사라진다 (12/31)
    t = re.sub(r"^\s*(\[(?![^\]]*(?:추가\s*(?:모집|선발|공모|접수)|재\s*공고|연장))[^\]]*(수정|추가|변경)[^\]]*\]\s*)+", "", t)
    t = DATED_NOTE.sub(" ", t)
    return re.sub(r"[\s\W_]+", "", t).lower()


# 앞이나 뒤에 붙은 '[1.4.부터 모집]' '[12.22. 09:05 기준]'. 같은 글을 두 게시판이 다르게 붙인다. '(~12.6.)' 같은 마감은 지우지 않는다:
# 마감이 다르면 다른 모집이다 (12/31)
DATED_NOTE = re.compile(r"\[\s*\d{1,2}\s*\.\s*\d{1,2}\s*\.?[^\]~∼～가-힣]*(?:부터\s*)?(?:모집(?:\s*시작)?|기준)\s*\]")


# 제목 속 마감일: "(~11.18.)", "~12. 5.(금)", "12.5.까지", "마감 12/5"
_TY = r"(?:(20\d\d(?=\s*[.\-/년])|(?<!\d)\d\d(?=\s*년)|(?<=[’'‘`])\d\d(?=\s*[.년]))\s*[.\-/년]\s*)?"    # 2027. · 27년 · '27.
_TMD = r"(\d{1,2})\s*[.\-/월]\s*(\d{1,2})"
DEADLINE_RES = [
    re.compile(r"~\s*[’'‘`]?" + _TY + _TMD + r"(?!\d|\s*만점)"),
    re.compile(_TY + _TMD + r"\s*일?\.?\s*(?:\([월화수목금토일]\))?\s*(?:\d{1,2}(?::\d\d|시)\s*)?(?:까지|마감)"),
    re.compile(r"마감\s*:?\s*[’'‘`]?" + _TY + _TMD + r"(?!\d)"),
]


PERIOD_WORDS = ("개방", "운영 안내", "운행", "휴관", "점검", "공사", "단수", "정전", "박람회")


def deadline_from_title(title, posted):
    """제목에 적힌 마감일. 글 날짜보다 앞이면 버린다. 연도가 없으면 글 날짜 기준으로 정한다.
    '열람실 개방 [12.2~12.21]' 처럼 신청 마감이 아니라 운영 기간인 글은 뺀다."""
    if any(w in title for w in PERIOD_WORDS):
        return None
    try:
        p = date.fromisoformat(posted) if posted else TODAY
    except ValueError:
        p = TODAY
    for rx in DEADLINE_RES:
        for m in rx.finditer(title):
            y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
            if not (1 <= mo <= 12 and 1 <= d <= 31):
                continue
            year = (int(y) if len(y) == 4 else 2000 + int(y)) if y else p.year
            try:
                dl = date(year, mo, d)
            except ValueError:
                continue
            if not y and dl < p - timedelta(days=7):
                try:
                    dl = date(year + 1, mo, d)
                except ValueError:
                    continue
            if p <= dl <= p + timedelta(days=200):
                return dl.isoformat()
    return None


def item(source, source_name, title, url, posted, **kw):
    it = {
        "id": kw.pop("id"),
        "source": source,
        "source_name": source_name,
        "category": kw.pop("category", None),
        "title": title,
        "url": url,
        "date": posted,
        "dept": kw.pop("dept", None),
        "dept_board": kw.pop("dept_board", None),
        "deadline": kw.pop("deadline", None),
        "deadline_src": kw.pop("deadline_src", None),
        "attachments": kw.pop("attachments", []),
        "also_posted": [],
        "first_seen": NOW_S,
    }
    if not it["deadline"]:
        dl = deadline_from_title(title, posted)
        if dl:
            it["deadline"], it["deadline_src"] = dl, "title"
    it.update(kw)
    return it


WEEK = "월화수목금토일"


def right_day(d, text, what):
    """표에 적힌 요일이 그 날짜의 요일인가. 어긋나면 연도나 칸을 잘못 읽은 것이라 쓰지 않는다 (12/31). 요일이 없으면 그냥 믿는다"""
    m = re.search(r"\(\s*([월화수목금토일])\s*(?:요일)?\s*\)", text or "") or re.match(r"\s*([월화수목금토일])\s*\(", text or "")
    if not m or WEEK[d.weekday()] == m[1]:
        return True
    print(f"  {what}: 요일이 안 맞아 뺌 {d} {text.strip()[:30]}", file=sys.stderr)
    return False


# ---------- 파서 ----------

def parse_artpq_table(text, base, source, source_name, has_category=False, dept_board=None):
    """artpq CMS 표형 게시판 (본부·생활관·국제교류·clip·학과). 셀렉터는 01 2-1절."""
    soup = BeautifulSoup(text, "html.parser")
    out, seen = [], set()
    for tr in soup.select("table tbody tr"):
        a = tr.select_one("td.title a") or tr.select_one("td a[href*='act=view']")
        if not a:
            continue
        href = urljoin(base, a.get("href", ""))
        seq = seq_of(href)
        if not seq or seq in seen:
            continue
        seen.add(seq)
        title = (a.get("title") or a.get_text(" ", strip=True)).strip()
        title = re.sub(r"\s+", " ", title)
        nd = tr.select_one("td.nowrap")
        posted = find_date(nd.get_text() if nd else tr.get_text(" "))
        cat = None
        if has_category:
            c = tr.select_one("span.article-category")
            cat = c.get_text(strip=True) if c else None
        atts = []
        badge = tr.select_one("a.badge")
        if badge:
            names = BeautifulSoup(html.unescape(badge.get("title", "")), "html.parser").get_text("\n")
            names = [n.strip() for n in names.split("\n") if n.strip()]
            dl = urljoin(base, badge.get("href", ""))
            dl = re.sub(r"pageSize=\d+&(amp;)?", "", dl)
            for i, n in enumerate(names, 1):
                atts.append({"name": n, "url": re.sub(r"no=\d+", f"no={i}", dl)})
        tds = tr.find_all("td")
        writer = None
        # 작성부서: 날짜 칸 바로 앞 칸
        for i, td in enumerate(tds):
            if td is nd and i > 0:
                writer = tds[i - 1].get_text(" ", strip=True) or None
        view = re.sub(r"[?&]pageSize=\d+", "", href).replace(".htm&", ".htm?")
        out.append(item(source, source_name, title, view, posted, id=f"{source}:{seq}",
                        category=cat, dept=writer, dept_board=dept_board, attachments=atts,
                        pinned=("info" in (tr.get("class") or [])) or None))
    for it in out:
        if not it.get("pinned"):
            it.pop("pinned", None)
    return out


def parse_jedaero(text, cfg):
    soup = BeautifulSoup(text, "html.parser")
    out = []
    for tr in soup.select("table tbody tr"):
        tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if len(tds) < 7:
            continue
        kind, title, dept, start, end, state = tds[:6]
        if kind in cfg["skip_types"]:
            continue
        m = re.search(r"'(PRM_\d+)'", tr.get("onclick", ""))
        pid = m[1] if m else hashlib.md5(title.encode()).hexdigest()[:10]
        out.append(item("jedaero", cfg["name"], title, cfg["url"], find_date(start), id=f"jedaero:{pid}",
                        dept=dept, deadline=find_date(end), deadline_src="field" if find_date(end) else None,
                        kind=kind, state=state))
    return out


def drop_new_closed(items, prev_items):
    """'모집마감' 글은 새로 넣지 않는다. 전에 모은 글이면 남겨서 닫혔다는 표시를 받게 한다 (12/31: 빼 버리면 예전 마감이 열린 채 남았다)"""
    return [it for it in items if it.get("state") != "모집마감" or it["id"] in prev_items]


def parse_library(text, cfg):
    d = json.loads(text)
    out = []
    for b in d["data"]["list"]:
        posted = find_date(b.get("dateCreated", ""))
        atts = [{"name": a.get("logicalName"), "url": cfg["link"]} for a in (b.get("attachments") or []) if a.get("logicalName")]
        out.append(item("library", cfg["name"], b["title"].strip(), cfg["link"], posted,
                        id=f"library:{b['id']}", attachments=atts))
    return out


def parse_gnuboard(text, cfg):
    """제주청년센터(그누보드). 제목은 '기관 / 행사명(~마감)' 꼴 (07 4-1절, 04)."""
    soup = BeautifulSoup(text, "html.parser")
    out, seen = [], set()
    for tr in soup.select("table.board_list tr"):
        a = tr.select_one("td.subj a[href*='wr_id=']")
        if not a:
            continue
        m = re.search(r"wr_id=(\d+)", a.get("href", ""))
        if not m or m[1] in seen:
            continue
        seen.add(m[1])
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        cat = tr.select_one("td.caname")
        posted = find_date(tr.get_text(" "))
        url = f"{cfg['view']}{m[1]}"
        out.append(item("youth", cfg["name"], title, url, posted, id=f"youth:{m[1]}",
                        category=cat.get_text(strip=True) if cat else None,
                        pinned=("bg_notice" in (tr.get("class") or [])) or None))
        if cat and "마감" in cat.get_text():
            out[-1]["state"] = "모집마감"
    for it in out:
        if not it.get("pinned"):
            it.pop("pinned", None)
    return out


def parse_jiles(text, cfg):
    """제주평생교육장학진흥원 공지 (12/1). 표 한 줄 = 번호·[ 분류 ]·제목(?seq=N&act=view)·첨부·작성자·등록일.
    도민 평생교육 글(5060·문해 등)이 많아 대학생에게 맞는 제목만 남기고, 결과·선정 발표 글은 뺀다."""
    soup = BeautifulSoup(text, "html.parser")
    keep, drop = re.compile(cfg["keep"]), re.compile(cfg["drop"])
    out, seen = [], set()
    if not soup.select("table a[href*='act=view']"):
        raise RuntimeError("글 목록이 없음 (구조가 바뀌었을 수 있음)")
    for tr in soup.select("table tr"):
        a = tr.select_one("a[href*='act=view']")
        if not a:
            continue
        seq = seq_of(a.get("href"))
        if not seq or seq in seen:
            continue
        seen.add(seq)
        title = re.sub(r"\s+", " ", (a.get("title") or a.get_text(" ", strip=True))).strip()
        if not keep.search(title) or drop.search(title):
            continue
        row = tr.get_text(" ", strip=True)
        cat = re.search(r"\[\s*([^\]]+?)\s*\]", row)
        out.append(item("jiles", cfg["name"], title, f"{cfg['view']}{seq}", find_date(row), id=f"jiles:{seq}",
                        category=cat[1] if cat else None))
    return out


def parse_wevity(text, cfg):
    """위비티 공모전·대외활동 목록 (12/1, 04 3절). 줄마다 제목(…gbn=view…&ix=N)·분야·주최사·D-N 현황·조회수.
    제목·주최·마감·링크만 가져오고 포스터·본문은 가져오지 않는다. 마감(D-N)은 기준일 + N.
    D-N 은 낮 12시에 바뀐다. 그래서 12시 전에는 어제부터 센다 (1/1: 오전 수집이 마감을 하루 늦게 적던 것)."""
    base = check.dday_base(NOW)
    soup = BeautifulSoup(text, "html.parser")
    out, seen = [], set()
    for a in soup.select("a[href*='gbn=view']"):
        if a.find("img"):
            continue          # 위쪽 포스터 슬라이드
        m = re.search(r"ix=(\d+)", a.get("href", ""))
        li = a.find_parent("li")
        if not m or not li or m[1] in seen:
            continue
        row = li.get_text(" ", strip=True)
        d = re.search(r"D-(\d+)", row)
        if not d and "D-day" not in row and "오늘" not in row:
            continue          # 마감됐거나 날짜 없음
        seen.add(m[1])
        title = a.find(string=True, recursive=False) or a.get_text(" ", strip=True)
        title = re.sub(r"\s+", " ", str(title)).strip()
        cols = li.find_all(recursive=False)
        host = cols[1].get_text(" ", strip=True) if len(cols) > 1 else None
        field = re.search(r"분야\s*:\s*([^\n]+?)(?=\s{2,}|$)", cols[0].get_text(" ", strip=True)) if cols else None
        # '접수예정' 글의 D-N 은 접수 시작까지인지 마감까지인지 알 수 없어 마감일을 비운다
        dl = None if "접수예정" in row else (base + timedelta(days=int(d[1]) if d else 0)).isoformat()
        out.append(item("wevity", cfg["name"], title, f"{cfg['view']}{m[1]}", TODAY.isoformat(), id=f"wevity:{m[1]}",
                        dn=int(d[1]) if d else 0, dept=host, deadline=dl, deadline_src="field" if dl else None,
                        category=(field[1].split(",")[0].strip() if field else None)))
    return out


def steady_dday(got, prev_items, now):
    """D-N 에서 센 마감이 흔들리지 않게 (1/1). 바뀌는 시각(낮 12시) 앞뒤에는 어느 날부터 센 N 인지 알 수 없어
    지난 값을 두고, 처음 보는 글은 비운다(다음 수집이 채움). 아는 글 절반 넘게 똑같은 날수만큼 밀렸으면
    세는 기준이 바뀐 것이라 실패로 알리고 지난 데이터를 둔다."""
    old = {it["id"]: prev_items[it["id"]].get("deadline") for it in got
           if (prev_items.get(it["id"]) or {}).get("deadline_src") == "field"}
    if (11, 30) <= (now.hour, now.minute) < (12, 10):
        for it in got:
            it["deadline"] = old.get(it["id"])
            it["deadline_src"] = "field" if it["deadline"] else None
            it["dn"] = "지난 값"          # 저장 전 검사가 N 으로 다시 세지 않게
        return got
    gaps = [(date.fromisoformat(it["deadline"]) - date.fromisoformat(old[it["id"]])).days
            for it in got if it.get("deadline") and old.get(it["id"])]
    for g in set(gaps) - {0}:
        if gaps.count(g) >= 3 and gaps.count(g) * 2 > len(gaps):
            raise RuntimeError(f"마감 {gaps.count(g)}건이 한꺼번에 {g:+d}일 밀림 (D-N 세는 기준이 바뀌었을 수 있음)")
    return got


def _to_date(v):
    """API 날짜: '20260101', '2026-01-01 …', 유닉스 초·밀리초 → date"""
    if v in (None, ""):
        return None
    t = str(v).strip()
    if t.isdigit() and len(t) >= 9:
        n = int(t) / (1000 if len(t) >= 13 else 1)
        return datetime.fromtimestamp(n, KST).date()
    m = re.match(r"(\d{4})[-./]?(\d{2})[-./]?(\d{2})", t)
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def _dict_list(o):
    """응답 JSON 안에서 강좌·정책 목록(사전의 목록)을 찾는다 (items, item, youthPolicyList 등 모양이 바뀌어도)"""
    if isinstance(o, list):
        if o and all(isinstance(x, dict) for x in o):
            return o
        for x in o:
            r = _dict_list(x)
            if r:
                return r
    if isinstance(o, dict):
        for k in ("items", "item", "youthPolicyList", "list", "data", "body", "result", "response"):
            if k in o:
                r = _dict_list(o[k])
                if r:
                    return r
        for v in o.values():
            r = _dict_list(v)
            if r:
                return r
    return []


def collect_kmooc(f, cfg, key):
    """K-MOOC 강좌정보 API (공공데이터포털 15042355). 지금 수강신청할 수 있는 공개 강좌 중 학습 시작이 가까운 것"""
    rows, page = [], 1
    while page <= cfg.get("max_pages", 30):
        got = _dict_list(f.api_json(cfg["url"], {"ServiceKey": key, "Page": page, "Size": 100}, key))
        rows += got
        if len(got) < 100:
            break
        page += 1
    if not rows:
        raise RuntimeError("0건 (키·응답 모양 확인)")
    out = []
    for r in rows:
        if str(r.get("public_yn", "Y")).upper() not in ("Y", "TRUE", "1"):
            continue
        en_end, st_start = _to_date(r.get("enrollment_end")), _to_date(r.get("study_start"))
        if not r.get("name") or not r.get("id") or (en_end and en_end < TODAY) or not st_start:
            continue
        if st_start < TODAY - timedelta(days=cfg.get("recent_days", 45)):
            continue          # 오래전에 시작한 상시 강좌는 '새 강좌'가 아니다
        posted = min(_to_date(r.get("enrollment_start")) or st_start, TODAY)
        dl = en_end if en_end and en_end <= TODAY + timedelta(days=45) else None
        out.append(item("kmooc", cfg["name"], re.sub(r"\s+", " ", str(r["name"])).strip(),
                        r.get("url") or cfg["view"] + str(r["id"]), posted.isoformat(), id=f"kmooc:{r['id']}",
                        dept=r.get("org_name"), deadline=dl.isoformat() if dl else None, deadline_src="field" if dl else None,
                        category=f"학습 {st_start.month}/{st_start.day} 시작"))
    out.sort(key=lambda x: x["date"], reverse=True)
    return out[: cfg.get("keep", 40)]


def collect_ontong(f, cfg, key):
    """온통청년 청년정책 API (youthcenter.go.kr 키). 검색 조건이 잘 안 먹는다는 보고가 있어 전부 받아 제주 정책만 거른다.
    제주: zipCd(법정 시군구 코드)가 모두 50(제주특별자치도)으로 시작하는 정책. 마감(0057003)·신청기간 지난 것은 뺀다."""
    rows, page, total = [], 1, None
    while page <= cfg.get("max_pages", 60):
        j = f.api_json(cfg["url"], {"apiKeyNm": key, "pageNum": page, "pageSize": 100, "rtnType": "json"}, key)
        got = _dict_list(j)
        rows += got
        if total is None:
            m = re.search(r"'totCount':\s*(\d+)|\"totCount\":\s*(\d+)", json.dumps(j)[:2000])
            total = int(m[1] or m[2]) if m else None
        if len(got) < 100 or (total and len(rows) >= total):
            break
        page += 1
    if not rows:
        raise RuntimeError("0건 (키·응답 모양 확인)")
    out = []
    for r in rows:
        name, no = r.get("plcyNm"), r.get("plcyNo")
        codes = [c.strip() for c in str(r.get("zipCd") or "").split(",") if c.strip()]
        if not name or not no or not codes or not all(c.startswith("50") for c in codes):
            continue
        if r.get("aplyPrdSeCd") == "0057003":
            continue
        ends = [_to_date(x) for x in re.findall(r"~\s*(\d{8})", str(r.get("aplyYmd") or ""))]
        ends = [d for d in ends if d]
        if ends and max(ends) < TODAY:
            continue
        dl = max(ends) if ends and max(ends) <= TODAY + timedelta(days=200) else None
        posted = _to_date(r.get("frstRegDt")) or TODAY
        out.append(item("ontong", cfg["name"], re.sub(r"\s+", " ", str(name)).strip(), cfg["view"] + str(no), min(posted, TODAY).isoformat(),
                        id=f"ontong:{no}", dept=r.get("sprvsnInstCdNm") or r.get("operInstCdNm"),
                        deadline=dl.isoformat() if dl else None, deadline_src="field" if dl else None,
                        category=r.get("lclsfNm")))
    return out


def parse_meals(text, cfg, year):
    """caption 이 식당 이름인 표. 메뉴 사이가 </br> 라서 html.parser 가 구분을 버린다 → 셀 원문을 먼저 자른다 (07 4-1절)."""
    raw = re.sub(r"</?br\s*/?>", "\n", text, flags=re.I)
    soup = BeautifulSoup(raw, "html.parser")
    table = None
    for t in soup.select("table"):
        cap = t.find("caption")
        if cap and cfg["label"][:2] in cap.get_text() and "시간" not in cap.get_text():
            table = t
            break
    if table is None:
        return {}
    meals = [th.get_text(strip=True) for th in table.select("thead th")][1:]
    days = {}
    for tr in table.select("tbody tr"):
        th = tr.find("th")
        m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", th.get_text() if th else "")
        if not m:
            continue
        mo, d = int(m[1]), int(m[2])
        y = year + 1 if (TODAY.month == 12 and mo == 1) else year - 1 if (TODAY.month == 1 and mo == 12) else year
        try:
            day = date(y, mo, d)
        except ValueError:
            continue
        if not right_day(day, th.get_text(), "학식 " + cfg["label"]):
            continue
        key = day.isoformat()
        rows = []
        for name, td in zip(meals, tr.find_all("td")):
            lines = [l.strip() for l in td.get_text("\n").split("\n") if l.strip()]
            note = None
            menu = []
            for l in lines:
                n = re.match(r"^[*★♥☆♡]+\s*(.+?)\s*[*★♥☆♡]+$", l)
                if n:
                    t = n[1].replace("1일 ", "")
                    note = f"{note} · {t}" if note else t
                else:
                    menu.append(l)
            if not menu or menu in (["미운영"], ["휴무"], ["-"]):
                continue
            r = {"meal": name, "menu": menu}
            if note:
                r["note"] = note
            rows.append(r)
        if rows:
            days[key] = rows
    return days


def keep_week(new, old):
    """학교 페이지가 주말 전에 다음 주 식단으로 넘어가면 이번 주 남은 날이 사라진다. 새 표보다 앞선 이번 주 날은 지난 것을 그대로 둔다 (12/31)"""
    monday = (TODAY - timedelta(days=TODAY.weekday())).isoformat()
    return dict(sorted(({d: v for d, v in (old or {}).items() if new and monday <= d < min(new)} | new).items()))


def near_days(days):
    """오늘에서 보름 넘게 떨어진 날은 월·일을 잘못 읽은 것으로 보고 뺀다"""
    return {d: v for d, v in days.items() if abs((date.fromisoformat(d) - TODAY).days) <= 15}


# ---------- 1호관 (쉐프스키스) ----------
# 아침(천원의 아침밥): chefskiss.co.kr/morning 게시판의 주간 글. 본문에 일~금 표가 둘(일반식, 간편식).
# 점심·저녁: 업체 홈페이지 첫 화면의 인스타그램 위젯이 최근 게시물 캡션을 HTML 에 넣어 준다.
#   인스타그램을 직접 긁지는 않는다(약관·로그인). 업체가 자기 홈페이지에 올린 캡션 글만 읽고, 사진은 저장하지 않는다.
#   캡션엔 대표 메뉴만 있어서 "인스타 글"로 표시하고 게시물 링크를 붙인다.
# robots.txt: Allow / (Disallow 는 가입·장바구니뿐) [확인 11/27].
# 업체 사이트가 해외·데이터센터 IP 를 막으면(403) 링크만 남기고, 수집 실패로 치지 않는다.
CHEF_HOME = "https://chefskiss.co.kr/"
CHEF_MORNING = "https://chefskiss.co.kr/morning"
CHEF_FOODCOURT = "https://chefskiss.co.kr/foodcourt"  # 점심·저녁: 영업시간(중식 11-14, 석식 17-19)과 같은 인스타 위젯


def _year_for(mo):
    return TODAY.year + 1 if (TODAY.month == 12 and mo == 1) else TODAY.year - 1 if (TODAY.month == 1 and mo == 12) else TODAY.year


def chef_morning_posts(text):
    """목록에서 '11/22 - 11/27 식단표' 글들 → [(시작일, 글 주소)] 최신 순"""
    soup = BeautifulSoup(text, "html.parser")
    out, seen = [], set()
    for a in soup.select("a[href*='bmode=view']"):
        m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})\s*-\s*(\d{1,2})\s*/\s*(\d{1,2})", a.get_text(" ", strip=True))
        idx = re.search(r"idx=(\d+)", a.get("href", ""))
        if not m or not idx or idx[1] in seen:
            continue
        seen.add(idx[1])
        try:
            start = date(_year_for(int(m[1])), int(m[1]), int(m[2]))
        except ValueError:
            continue
        out.append((start, urljoin(CHEF_MORNING, f"/morning/?bmode=view&idx={idx[1]}&t=board")))
    return sorted(out, reverse=True)


def parse_chef_morning(text, start, url=None):
    """주간 글 본문 표 둘 → {날짜: [{meal, menu, url}]}. 첫 줄은 '일( 11/22)' '월( 23일)' … 처럼 요일이고, 열마다 하루씩.
    url 은 그 주간 글 주소 (화면의 '원문' 링크)."""
    soup = BeautifulSoup(text, "html.parser")
    days = {}
    for t in soup.select("table"):
        rows = t.find_all("tr")
        if len(rows) < 2:
            continue
        heads = [td.get_text(" ", strip=True) for td in rows[0].find_all(["td", "th"])]
        if not heads or not re.match(r"^[일월화수목금토]\s*\(", heads[0]):
            continue
        # 표 위에 붙은 제목으로 일반식/간편식을 가른다
        title = ""
        for prev in t.find_all_previous(string=True, limit=40):
            s = prev.strip()
            if "천원의 아침밥" in s:
                title = s
                break
        name = "간편식(천원의 아침밥)" if "간편" in title else "조식(천원의 아침밥)"
        for i, td in enumerate(rows[1].find_all(["td", "th"])):
            menu = [p.get_text(" ", strip=True) for p in td.find_all("p")] or td.get_text("\n").split("\n")
            menu = [m for m in (x.strip() for x in menu) if m]
            if not menu or menu in (["휴무"], ["미운영"], ["-"]):
                continue
            day = start + timedelta(days=i)
            if i < len(heads) and not right_day(day, heads[i], "1호관 아침"):
                continue
            key = day.isoformat()
            row = {"meal": name, "menu": menu}
            if url:
                row["url"] = url
            days.setdefault(key, []).append(row)
    for v in days.values():  # 일반식이 먼저
        v.sort(key=lambda r: r["meal"].startswith("간편"))
    return days


MEAL_NAMES = {"조식": "조식", "중식": "중식", "석식": "석식", "아침": "조식", "점심": "중식", "저녁": "석식"}


def clean_caption(s):
    s = re.sub(r"[~♡♥☆★^*]+", " ", s)
    s = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", " ", s)  # 이모지
    s = re.sub(r"\s+", " ", s).strip(" .!,")
    return s


def parse_chef_insta(text, notices=None):
    """홈페이지 인스타 위젯 → {날짜: [{meal, menu:[캡션 한 줄], note, url}]} (조식·중식·석식 글만)
    notices 에 dict 를 주면 '12월 1일 메뉴 공지' 글(하루 메뉴판 그림)의 주소를 {날짜: 주소} 로 채운다."""
    soup = BeautifulSoup(text, "html.parser")
    days = {}
    for a in soup.select("a[href*='instagram.com/p/']"):
        cap_el = a.select_one("p.title")
        cap = cap_el.get_text("\n", strip=True) if cap_el else ""
        n = re.search(r"(\d{1,2})\s*[월윌]\s*(\d{1,2})\s*일\s*메뉴\s*공지", cap)
        if n and notices is not None:
            try:
                notices.setdefault(date(_year_for(int(n[1])), int(n[1]), int(n[2])).isoformat(), a.get("href"))
            except ValueError:
                pass
            continue
        m = re.search(r"(\d{1,2})\s*[월윌]\s*(\d{1,2})\s*일\s*(조식|중식|석식|아침|점심|저녁|이[번벤]트\s*메뉴|스페셜\s*메뉴)", cap)
        if not m:
            continue
        try:
            key = date(_year_for(int(m[1])), int(m[1]), int(m[2])).isoformat()
        except ValueError:
            continue
        body = cap[m.end():]
        body = re.sub(r"^\s*(메뉴\s*)?입니다\s*", "", body)
        body = clean_caption(body)
        # "…드시러오세요", "…을 준비했습니다" 같은 인사말은 덜어 낸다
        body = re.sub(r"\s*\S*?(드시러\s*오세요|드시러오세요).*$", "", body)
        body = re.sub(r"\s*(을|를)?\s*준비했습니다.*$", "", body)
        body = re.sub(r"\s*(맛있게\s*드세요|많이\s*드세요|맛점하고\s*가세요|든든하게.*|기다릴게요|많\.?관\.?부|서둘러주세요).*$", "", body)
        body = re.sub(r"^오늘은\s*", "", body).strip(" .!,")
        if re.match(r"^\d+\s*인\s*한정", body):
            body = ""
        if not body:
            continue
        meal = MEAL_NAMES.get(m[3], "스페셜(한정)")
        if meal == "스페셜(한정)":
            body = re.sub(r"^\s*", "", cap[m.end():])
            body = clean_caption(re.sub(r"입니다.*$", "", body, flags=re.S))
            if not body:
                continue
        row = {"meal": meal, "menu": [body[:80]], "note": "인스타 글", "url": a.get("href")}
        lst = days.setdefault(key, [])
        if not any(r["meal"] == row["meal"] for r in lst):  # 같은 끼니 글이 여럿이면 최신(위) 것
            lst.append(row)
    order = {"조식": 0, "중식": 1, "스페셜(한정)": 2, "석식": 3}
    for v in days.values():
        v.sort(key=lambda r: order.get(r["meal"], 9))
    return days


def collect_chef(f, prev):
    """1호관 아침 + 인스타 캡션. 막히면 이전 데이터를 쓰고 link_only 로 둔다."""
    r = {"label": "1호관", "source": CHEF_HOME, "link_insta": "https://www.instagram.com/chefskiss_jnu/",
         "link_morning": CHEF_MORNING, "link_lunch": CHEF_FOODCOURT,
         "link_note": "아침(천원의 아침밥)은 업체 사이트, 점심·저녁은 그날 업체 인스타그램에 올라와요."}
    days, got, notices = {}, [], {}
    try:
        posts = chef_morning_posts(f.get(CHEF_MORNING))
        monday = TODAY - timedelta(days=TODAY.weekday())
        # 이번 주(일요일 시작)와 다음 주 글까지
        for start, url in posts[:2]:
            if start >= monday - timedelta(days=8):
                for k, v in parse_chef_morning(f.get(url), start, url).items():
                    days.setdefault(k, []).extend(v)
        got.append("아침")
    except Exception as e:
        print(f"  1호관 아침: 못 받음 {type(e).__name__}: {e}"[:160], file=sys.stderr)
    try:
        for k, v in parse_chef_insta(f.get(CHEF_HOME), notices).items():
            days.setdefault(k, []).extend(v)
        got.append("인스타")
    except Exception as e:
        print(f"  1호관 인스타: 못 받음 {type(e).__name__}: {e}"[:160], file=sys.stderr)
    order = {"조식(천원의 아침밥)": 0, "간편식(천원의 아침밥)": 1, "조식": 2, "중식": 3, "스페셜(한정)": 4, "석식": 5}
    for v in days.values():
        v.sort(key=lambda x: order.get(x["meal"], 9))
    if days:
        r["days"] = dict(sorted(near_days(days).items()))
        r["updated"] = NOW_S
        r["got"] = got
        if notices:
            r["notice"] = dict(sorted(notices.items()))
        print(f"  one: {len(days)}일 ({'·'.join(got)})")
    else:
        old = prev.get("one", {})
        r["days"] = old.get("days", {}) if old.get("days") else {}
        r["updated"] = old.get("updated")
        r["link_only"] = not r["days"]
        print("  one: 업체 사이트를 못 읽어 링크만 둠")
    return r


ACAD_URL = "https://www.jejunu.ac.kr/admission/eduguide/degree/academyschedule/academic.htm?year={y}"
ACAD_RE = re.compile(r"^(\d{1,2})\.\s*(\d{1,2})\s*(\([^)]*\))(?:\s*~\s*(\d{1,2})\.\s*(\d{1,2})\s*(\([^)]*\)))?$")


def parse_academic(text, year):
    """학사일정 (달력 연도 1~12월). "MM.DD(요) ~ MM. DD(요)" 줄 다음 줄이 내용 (01 2-3절)."""
    soup = BeautifulSoup(text, "html.parser")
    lines = (soup.select_one("#sub-main-contents") or soup).get_text("\n", strip=True).split("\n")
    out = []
    for i, l in enumerate(lines[:-1]):
        m = ACAD_RE.match(l.strip())
        if not m:
            continue
        title = lines[i + 1].strip()
        if ACAD_RE.match(title) or not title:
            continue
        try:
            wrap = bool(m[4]) and int(m[4]) < int(m[1])       # 12월에 시작해 1월에 끝남
            start = date(year, int(m[1]), int(m[2]))
            if wrap and m[3].strip("() ") in WEEK and WEEK[start.weekday()] != m[3].strip("() "):
                start = date(year - 1, int(m[1]), int(m[2]))  # 새해 페이지에 남은 작년 일정
            end = date(start.year + wrap, int(m[4]), int(m[5])) if m[4] else start
        except ValueError:
            continue
        if not right_day(start, m[3], "학사일정") or not right_day(end, m[6] or m[3], "학사일정"):
            continue
        out.append({"start": start.isoformat(), "end": end.isoformat(), "title": title})
    return out


def acad_short(events, prev, year):
    """그해 일정이 지난번보다 크게 줄었는가 (구조가 바뀐 것). 새해 초에는 학교가 몇 건만 올려 두므로 정해진 수로 재지 않는다 (1/1)"""
    n, had = (sum(e["start"][:4] == str(year) for e in es) for es in (events, (prev or {}).get("events") or []))
    return n == 0 or health.dropped(n, had)


# ---------- 구독 (RSS·.ics) ----------
SITE_URL = "https://rhombusbork.github.io/jejunu_project/"


def general_reclass(cfg, it):
    """학교가 '일반'으로 올린 본부 글을 제목으로 다시 나눈다 (화면 web/src/lib/logic.js reclass 와 같은 규칙)."""
    if it["source"] != "jnu" or it.get("category") != "일반":
        return None
    for r in cfg.get("general_rules", []):
        if any(k.lower() in it["title"].lower() for k in r["keywords"]):
            return r["to"]
    return None


def cat_match(cat, it, cfg=None):
    """화면(app.js inCat)과 같은 규칙으로 분류 카드에 드는지."""
    m = cat.get("match", {})
    if it["source"] == "dept":
        return False
    if (m.get("regex") and it["source"] not in m.get("not_source", []) and (not m.get("only_source") or it["source"] in m["only_source"])
            and re.search(m["regex"], it["title"], re.I)):
        return True   # 다른 분류와 겹쳐도 되는 분류 (온라인 교육·수료증, 12/1)
    rc = general_reclass(cfg, it) if cfg else None
    if rc:
        return cat["id"] == rc
    if it["source"] in m.get("source", []):
        return True
    if it["source"] == "jnu" and it.get("category") in m.get("source_category", []):
        return True
    return any(k in it["title"] for k in m.get("keywords", []))


def ics_fold(line):
    """달력 파일 규격(RFC 5545)은 한 줄이 75바이트까지다. 글자 가운데서 끊지 않고 다음 줄 앞에 빈칸 하나를 둔다 (12/31)"""
    out, n = [], 0
    for ch in line:
        w = len(ch.encode("utf-8"))
        if n + w > 75:
            out.append("\r\n ")
            n = 1
        out.append(ch)
        n += w
    return "".join(out)


def write_feeds(items, academic, cfg, deps):
    """feeds/ 에 RSS(전체·분류별·학과별)와 마감·학사일정 .ics 를 만든다. 휴대폰 캘린더·RSS 앱이 구독하면 알아서 갱신된다."""
    from email.utils import format_datetime
    from xml.sax.saxutils import escape as x
    out = OUT_DIRS[0] / "feeds"
    out.mkdir(exist_ok=True)

    def rss(name, title, its):
        rows = []
        for it in its[:60]:
            when = datetime.fromisoformat(it["first_seen"])
            desc = f"{it['source_name']}{' · ' + it['dept'] if it.get('dept') else ''} · {it['date']}" + (f" · 마감 {it['deadline']}" if it.get("deadline") else "")
            rows.append(f"<item><title>{x(it['title'])}</title><link>{x(it['url'])}</link><guid isPermaLink=\"false\">{x(it['id'])}</guid>"
                        f"<pubDate>{format_datetime(when)}</pubDate><description>{x(desc)}</description></item>")
        (out / f"{name}.xml").write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n<rss version="2.0"><channel>'
            f"<title>{x('제주대 모아보기 · ' + title)}</title><link>{SITE_URL}</link>"
            f"<description>{x('학교 공식 아님. 제목·날짜·링크만. ' + title)}</description><language>ko</language>"
            + "".join(rows) + "</channel></rss>\n", encoding="utf-8")

    by_seen = sorted(items, key=lambda i: i["first_seen"], reverse=True)
    made = [("all", "전체")]
    rss("all", "전체", by_seen)
    for c in cfg["categories"]:
        its = [i for i in by_seen if cat_match(c, i, cfg)]
        if its:
            rss(c["id"], c["label"], its)
            made.append((c["id"], c["label"]))
    names = {}
    for d in deps:
        names.setdefault(d["board"], d)
    for board in sorted({i["dept_board"] for i in items if i.get("dept_board")}):
        d = names.get(board)
        slug = "dept-" + re.sub(r"^https?://([^./]+).*", r"\1", board)  # 화면도 같은 규칙 (app.js subLinks)
        rss(slug, d["name"] if d else slug, [i for i in by_seen if i.get("dept_board") == board])
        made.append((slug, d["name"] if d else slug))
    # 남은 글이 없는 곳의 파일도 비워서 다시 쓴다. 그대로 두면 구독한 사람에게 사라진 글과 지난 마감이 계속 보인다 (12/31)
    for p in out.glob("*.xml"):
        if p.stem not in {n for n, _ in made}:
            t = re.search(r"<title>제주대 모아보기 · ([^<]*)</title>", p.read_text(encoding="utf-8"))
            rss(p.stem, html.unescape(t[1]) if t else p.stem, [])

    def ics_text(s):
        return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", " ")

    ev = []
    stamp = NOW.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for it in items:
        if it.get("deadline") and it["deadline"] >= TODAY.isoformat():
            d0 = date.fromisoformat(it["deadline"])
            ev.append(("dl-" + it["id"], d0, d0, "[마감] " + it["title"], it["url"]))
    for e in (academic or {}).get("events", []):
        if e["end"] >= TODAY.isoformat():
            ev.append(("ac-" + e["start"] + "-" + hashlib.md5(e["title"].encode()).hexdigest()[:8],
                       date.fromisoformat(e["start"]), date.fromisoformat(e["end"]), "[학사] " + e["title"], academic["source"]))
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//jnu-moa//KO", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:제주대 모아보기 마감·학사일정", "X-WR-TIMEZONE:Asia/Seoul", "REFRESH-INTERVAL;VALUE=DURATION:PT6H"]
    for uid, a, b, title, url in ev:
        lines += ["BEGIN:VEVENT", f"UID:{ics_text(uid)}@jnu-moa", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{a.strftime('%Y%m%d')}", f"DTEND;VALUE=DATE:{(b + timedelta(days=1)).strftime('%Y%m%d')}",
                  f"SUMMARY:{ics_text(title)}", f"URL:{url}", f"DESCRIPTION:{ics_text('원문에서 꼭 확인하세요. ' + url)}"]
        if uid.startswith("dl-"):
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-PT15H", f"DESCRIPTION:{ics_text(title)}", "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    (out / "deadlines.ics").write_bytes("".join(ics_fold(l) + "\r\n" for l in lines).encode("utf-8"))
    (out / "index.json").write_text(json.dumps({"rss": made, "ics": "deadlines.ics"}, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"  구독: RSS {len(made)}개, .ics 일정 {len(ev)}개")


# ---------- 합치기 ----------

def write_json(name, o):
    """다 쓴 뒤 바꿔치기한다. 쓰다가 실패해도 지난 파일이 반쪽이 되지 않게 (12/31)"""
    text = json.dumps(o, ensure_ascii=False, indent=1) + "\n"
    for d in OUT_DIRS:
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / (name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, d / name)


def load_prev(name):
    p = OUT_DIRS[0] / name
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if "예시" in (d.get("_note") or ""):
        return None  # 시안용 예시 데이터는 이어 쓰지 않는다
    return d


def merge_dupes(items, dept_names):
    """학과가 본부 글을 다시 올리면 seq 가 달라서 제목으로 찾는다 (07 7절). 본부 글에 '함께 게시'로 붙이고 학과 글은 뺀다."""
    # 같은 게시판에 사흘 안에 같은 제목으로 다시 올린 글은 나중 것만 남긴다 (12/31). 더 뒤에 올라온 것은 새 모집일 수 있어 둔다
    age = lambda it: (it["date"] or "", int(it["id"].split(":")[-1]) if it["id"].split(":")[-1].isdigit() else 0)
    last, old = {}, set()
    for it in sorted((i for i in items if i["source"] in ("jnu", "dept") and i["date"]), key=age, reverse=True):
        k = (it["source"], it.get("dept_board"), norm_title(it["title"]))
        new = last.get(k)
        if new and new["id"] != it["id"] and (date.fromisoformat(new["date"]) - date.fromisoformat(it["date"])).days <= 3:
            old.add(it["id"])
        last[k] = it
    items = [it for it in items if it["id"] not in old]
    # 본부 글과 전용 게시판(국제교류·생활관·clip·도서관) 글이 같으면 하나만 남긴다.
    # 본부 분류가 '일반'이면 전용 게시판 쪽을, 장학·학사처럼 분류가 있으면 본부 쪽을 남긴다.
    jnu = {norm_title(it["title"]): it for it in items if it["source"] == "jnu"}
    drop = set()
    for it in items:
        if it["source"] in ("jnu", "dept"):
            continue
        j = jnu.get(norm_title(it["title"]))
        if j:
            drop.add(id(j) if (j.get("category") in (None, "일반")) else id(it))
    items = [it for it in items if id(it) not in drop]
    # 전용 게시판끼리 같은 글(예: 생활관·국제교류에 같이 올린 글)은 먼저 나온 하나만 남긴다
    seen_t, keep = set(), []
    for it in items:
        if it["source"] not in ("jnu", "dept"):
            k = norm_title(it["title"])
            if k in seen_t:
                continue
            seen_t.add(k)
        keep.append(it)
    items = keep
    by_title = {}
    for it in items:
        if it["source"] != "dept":
            by_title.setdefault(norm_title(it["title"]), it)
    out = []
    for it in items:
        if it["source"] == "dept":
            main = by_title.get(norm_title(it["title"]))
            if main:
                who = dept_names.get(it["dept_board"])
                if who and who not in main["also_posted"]:
                    main["also_posted"].append(who)
                continue
        out.append(it)
    return out


def only_chef(f):
    """1호관 점심·저녁은 그날 낮·저녁에 인스타에 올라온다. 정기 수집(하루 4번)을 GitHub 가 건너뛰는 날이 있어
    업체 사이트만 따로 더 읽는다 (meals-one.yml, 12/1). 학교 사이트 요청은 0번."""
    prev = load_prev("meals.json")
    if not prev or "restaurants" not in prev:
        print("meals.json 이 없어 건너뜀")
        return 0
    print("1호관만")
    prev["restaurants"]["one"] = collect_chef(f, prev["restaurants"])
    write_json("meals.json", prev)
    return 0


def only_keyed(f):
    """열쇠가 있는 공공 API 만 하루 한 번 모은다. PC 에는 열쇠가 없고, GitHub 는 PC 가 최근에 모았으면 통째로 건너뛰어서
    열쇠를 넣어도 아무도 모으지 않게 되므로 따로 돈다 (12/31). 누가 언제 모았는지(generated_at·collector)는 건드리지 않는다."""
    cfg = json.loads((ROOT / "collector" / "sources.json").read_text(encoding="utf-8"))
    prev = load_prev("items.json")
    if not prev:
        return 0
    get, rc, src = {"kmooc": collect_kmooc, "ontong": collect_ontong}, 0, prev["sources"]
    for sid, env in health.KEYED.items():
        key, old = os.environ.get(env, "").strip(), src.get(sid) or {}
        if not cfg.get(sid) or not key or (old.get("ok") and not health.older(old.get("updated"), NOW, hours=health.KEY_HOURS)):
            continue
        name = cfg[sid]["name"]
        try:
            got = get[sid](f, cfg[sid], key)
            add, why = health.count_state(len(got), old, NOW)
            src[sid] = {"name": name, "updated": NOW_S, "ok": not why, "count": len(got), **({"error": why} if why else {}), **add}
        except Exception as e:
            got, rc = [], 1
            src[sid] = dict(old, name=name, ok=False, error=f"{type(e).__name__}: {e}"[:200], updated=old.get("updated"))
        print(f"  {sid}: {len(got)}건 {src[sid].get('error', '')}")
        had = {it["id"]: it for it in prev["items"]}
        for it in got:
            if it["id"] in had:
                it["first_seen"] = had[it["id"]].get("first_seen", it["first_seen"])
                if sid == "ontong" and had[it["id"]].get("date"):
                    it["date"] = had[it["id"]]["date"]
        got, _ = check.check_items(got, deadline_from_title, NOW, fresh={it["id"] for it in got})
        new = {it["id"] for it in got}
        prev["items"] = sorted([it for it in prev["items"] if it["id"] not in new] + got,
                               key=lambda x: (x["date"] or "", x["first_seen"]), reverse=True)
        write_json("items.json", prev)
    return rc


def rules_ok():
    """규칙 시험(collector/tests, 1초 안쪽, 요청 없음)을 먼저 돌린다. 규칙이 깨졌으면 모으지 않고 지난 데이터를 그대로 둔다 (12/31).
    PC·GitHub·손으로 돌릴 때 모두 여기를 지나므로 부르는 쪽 스크립트가 옛것이어도 걸린다."""
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(ROOT / "collector" / "tests")],
                       capture_output=True, text=True, cwd=ROOT)
    if r.returncode:
        print(r.stderr[-3000:], file=sys.stderr)
        print("규칙 시험 실패 — 이번에는 모으지 않음 (지난 데이터 그대로)", file=sys.stderr)
    return r.returncode == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache")
    ap.add_argument("--only-chef", action="store_true", help="1호관(업체 사이트)만 다시 읽어 meals.json 의 one 만 바꾼다. 학교 사이트에는 요청하지 않음")
    ap.add_argument("--only-keyed", action="store_true", help="열쇠가 있는 공공 API 만 하루 한 번 모은다. 학교 사이트에는 요청하지 않음")
    args = ap.parse_args()
    if args.only_chef:
        return only_chef(Fetcher(args.cache))
    if not rules_ok():
        return 2
    if args.only_keyed:
        return only_keyed(Fetcher(args.cache))

    cfg = json.loads((ROOT / "collector" / "sources.json").read_text(encoding="utf-8"))
    deps = json.loads((OUT_DIRS[0] / "departments.json").read_text(encoding="utf-8"))
    f = Fetcher(args.cache)

    prev = load_prev("items.json") or {"items": [], "sources": {}}
    prev_items = {it["id"]: it for it in prev["items"]}
    prev_src = prev.get("sources", {})
    sources, fresh, failed = {}, {}, []

    def run(sid, name, fn, label=None, allow_empty=False):
        """label 은 학과처럼 한 정보원(dept)에 게시판이 여럿일 때 어느 것인지."""
        who = f"{sid}({label})" if label else sid
        if SKIP_SCHOOL and sid in school_sids:
            if sid not in sources:   # 지난 데이터 그대로 (학과처럼 여러 번 불려도 한 번만)
                old = dict(prev_src.get(sid) or {"name": name, "ok": True})
                old["note"] = "학교 사이트는 PC 가 모음 (GitHub 는 건너뜀)"
                sources[sid] = old
                fresh[sid] = [it for it in prev["items"] if it["source"] == sid]
                print(f"  {sid}: 건너뜀 (지난 {len(fresh[sid])}건 그대로)")
            return
        cur = sources.get(sid)
        try:
            got = fn()
            if not got and not allow_empty:
                raise RuntimeError("0건 (구조가 바뀌었을 수 있음)")
            fresh.setdefault(sid, []).extend(got)
            if cur and not cur["ok"]:
                cur["count"] = len(fresh[sid])
            else:
                sources[sid] = {"name": name, "updated": NOW_S, "ok": True, "count": len(fresh[sid])}
                if not label:        # 갑자기 확 줄었으면 '됐다'고 적지 않는다. 학과는 게시판마다 따로 본다(board_state)
                    add, why = health.count_state(len(got), prev_src.get(sid, {}), NOW)
                    sources[sid].update(add)
                    if why:
                        sources[sid].update(ok=False, error=why)
                        failed.append(who)
            print(f"  {who}: {len(got)}건")
        except Exception as e:  # 한 곳이 실패해도 나머지는 계속
            failed.append(who)
            err = f"{label + ': ' if label else ''}{type(e).__name__}: {e}"[:200]
            if cur:
                cur["ok"] = False
                cur["error"] = (cur.get("error", "") + " / " + err).strip(" /")
            else:
                old = prev_src.get(sid, {})
                sources[sid] = {"name": name, "updated": old.get("updated"), "ok": False, "error": err,
                                "count": len(fresh.get(sid, []))}
                usual = old.get("usual") or (old.get("count") if old.get("ok") else None)
                sources[sid].update({k: v for k, v in (("usual", usual), ("low_since", old.get("low_since"))) if v})
            print(f"  {who}: 실패 {e}", file=sys.stderr)

    school_sids = {b["id"] for b in cfg["boards"]} | {"dept"}
    print("공지" + (" (학교 사이트 건너뜀)" if SKIP_SCHOOL else ""))
    for b in cfg["boards"]:
        run(b["id"], b["name"], lambda b=b: parse_artpq_table(f.get(b["url"]), b["url"], b["id"], b["name"], b.get("has_category", False)))

    # 학과: 같은 게시판을 쓰는 학과(약학대학·약학과)는 한 번만 받는다.
    # departments(약학·간호)는 매번, 나머지 학과는 dept_rotate 일 때 4개 묶음으로 나눠 돌아가며 받는다.
    # 하루 4번 수집이라 학과마다 하루 한 번씩 갱신되고, 한 번에 늘어나는 요청은 약 26번(2.5초 간격, 1분 남짓).
    # 돌아가며 받는 학과는 실패해도 수집 전체를 '실패'로 치지 않는다 (학과 홈페이지마다 모양이 조금씩 다를 수 있음).
    board_name = {}
    for d in deps:   # 게시판 주소 → 학과 이름 (여러 학과가 같은 게시판이면 처음 것)
        if d.get("board"):
            board_name.setdefault(d["board"], d["name"])
    dept_names, boards_done = {}, set()
    # 학과 게시판마다 마지막으로 제대로 받은 때와 글 수. 돌아가며 받는 곳은 실패해도 수집 실패로 치지 않아서,
    # 계속 못 받는 학과를 health.py 가 여기서 찾는다 (12/31)
    old_dept = prev_src.get("dept", {})
    boards_at = dict(old_dept.get("boards_at") or {b: NOW_S for b in prev.get("dept_boards", [])})
    boards_n = dict(old_dept.get("boards_n") or {})

    def dept_board(b):
        got = parse_artpq_table(f.get(b), b, "dept", "학과 게시판", dept_board=b)
        if got and not health.dropped(len(got), boards_n.get(b)):
            boards_at[b], boards_n[b] = NOW_S, len(got)
        elif got and health.older(boards_at.get(b), NOW, days=health.LOW_DAYS):
            boards_at[b], boards_n[b] = NOW_S, len(got)      # 줄어든 채 일주일이면 그 수를 새 평소로
        return got
    for did in cfg["departments"]:
        d = next((x for x in deps if x["id"] == did), None)
        if not d or not d.get("board") or d["board"] in boards_done:
            continue
        boards_done.add(d["board"])
        dept_names[d["board"]] = d["name"]
        run("dept", "학과 게시판", lambda d=d: dept_board(d["board"]), d["name"])
    dept_soft = {}
    if SKIP_SCHOOL:
        for b in prev.get("dept_boards", []):
            dept_names.setdefault(b, board_name.get(b, b))
    if cfg.get("dept_rotate") and not SKIP_SCHOOL:
        rot = sorted(b for b in board_name if b not in boards_done)
        slot = (NOW.timetuple().tm_yday * 4 + NOW.hour // 6) % 4      # 6시간마다 다음 묶음
        mine = [b for i, b in enumerate(rot) if i % 4 == slot]
        print(f"  학과 돌아가며 받기: {len(rot)}곳 중 묶음 {slot} ({len(mine)}곳)")
        for b in mine:
            try:
                got = dept_board(b)
                if not got:
                    raise RuntimeError("0건")
                # 학과 홈페이지마다 글 번호가 따로라서 id 에 학과 주소를 넣는다 (약학·간호는 옛 id 그대로)
                slug = re.sub(r"^https?://([^./]+).*", r"\1", b)
                for it in got:
                    it["id"] = it["id"].replace("dept:", f"dept:{slug}:", 1)
                fresh.setdefault("dept", []).extend(got)
                dept_names[b] = board_name[b]
                print(f"  dept({board_name[b]}): {len(got)}건")
            except Exception as e:
                dept_soft[board_name[b]] = f"{type(e).__name__}: {e}"[:120]
                print(f"  dept({board_name[b]}): 건너뜀 {e}", file=sys.stderr)
        if "dept" in sources:
            sources["dept"]["count"] = len(fresh.get("dept", []))
            if dept_soft:
                sources["dept"]["skipped"] = dept_soft
        # 지난 수집에서 받은 학과 게시판은 이번 묶음이 아니어도 '모으는 곳'으로 친다 (글은 아래에서 60일 동안 남긴다)
        for b in prev.get("dept_boards", []):
            if b in board_name:
                dept_names.setdefault(b, board_name[b])
    if "dept" in sources and not SKIP_SCHOOL:
        sources["dept"]["boards_at"] = {b: at for b, at in sorted(boards_at.items()) if b in board_name}
        sources["dept"]["boards_n"] = {b: n for b, n in sorted(boards_n.items()) if b in board_name}

    # jedaero 는 robots.txt 가 없다(404, 11/26 확인). 한 쪽 10건 중 교수·기업용이 많아 3쪽까지 본다.
    j = cfg["jedaero"]
    run("jedaero", j["name"], lambda: [x for n in range(1, j.get("pages", 1) + 1)
                                       for x in parse_jedaero(f.get(j["url"] + (f"?pageIndex={n}" if n > 1 else "")), j)])
    lb = cfg["library"]
    run("library", lb["name"], lambda: parse_library(f.get(lb["url"]), lb))
    # 학교 밖: 제주평생교육장학진흥원 (robots 허용, 04 조사. 12/1 추가)
    jc = cfg.get("jiles")
    if jc:
        run("jiles", jc["name"], lambda: parse_jiles(f.get(jc["url"]), jc), allow_empty=True)
    # 학교 밖: 위비티 공모전·대외활동, 응시대상 '대학생' 첫 쪽만 (robots 허용, 04 3절. 12/1 추가)
    wv = cfg.get("wevity")
    if wv:
        run("wevity", wv["name"], lambda: steady_dday(parse_wevity(f.get(wv["url"]), wv), prev_items, NOW))
    # 공공 API (12/1). 키는 GitHub Secrets → 환경변수. 키가 없으면 '열쇠 없음'으로 적는다
    # (12/31: 전에는 말없이 건너뛰어 12/13 이사 뒤로 아무도 몰랐다). 실패로 치지는 않고 health.py 가 이슈로 알린다
    for sid, fn in (("kmooc", collect_kmooc), ("ontong", collect_ontong)):
        c, key = cfg.get(sid), os.environ.get(health.KEYED[sid], "").strip()
        if c and key:
            run(sid, c["name"], lambda fn=fn, c=c, key=key: fn(f, c, key), allow_empty=sid == "ontong")
        elif c:
            sources[sid] = health.no_key(sid, c["name"], prev_src.get(sid, {}), NOW)
            print(f"  {sid}: 열쇠가 없어 건너뜀")
    # 학교 밖: 제주청년센터 (robots 허용, 11/27 확인)
    yc = cfg.get("youth")
    if yc:
        run("youth", yc["name"], lambda: drop_new_closed(parse_gnuboard(f.get(yc["url"]), yc), prev_items))

    # 끊겨서 실패한 학교 게시판은 마지막에 한 번 더 (12/1). 학교 CMS 는 잠깐 끊었다가 다시 받아 주는 일이 많다.
    again = [b for b in cfg["boards"] if b["id"] in failed and b["id"] not in fresh] if not SKIP_SCHOOL else []
    if again:
        print(f"  끊긴 게시판 {len(again)}곳, 90초 쉬고 한 번 더")
        time.sleep(90)
        f.dead.clear()
        for b in again:
            failed.remove(b["id"])
            sources.pop(b["id"], None)
            run(b["id"], b["name"], lambda b=b: parse_artpq_table(f.get(b["url"]), b["url"], b["id"], b["name"], b.get("has_category", False)))

    # 실패한 곳은 이전 글을 그대로 쓴다
    all_items = []
    for sid, info in sources.items():
        if info["ok"] or sid in fresh:
            all_items += fresh.get(sid, [])
        if not info["ok"]:
            have = {it["id"] for it in fresh.get(sid, [])}
            all_items += [it for it in prev["items"] if it["source"] == sid and it["id"] not in have
                          and (sid != "dept" or it.get("dept_board") not in {x.get("dept_board") for x in fresh.get(sid, [])})]
    # 이번에 안 보였어도 60일 안의 글은 남긴다 (첫 페이지만 받으니 밀려난 글)
    have = {it["id"] for it in all_items}
    cutoff = (TODAY - timedelta(days=KEEP_DAYS)).isoformat()
    for it in prev["items"]:
        if it["id"] not in have and it["source"] in sources and sources[it["source"]]["ok"]:
            it.pop("pinned", None)
            all_items.append(it)
    # first_seen 지키기
    for it in all_items:
        old = prev_items.get(it["id"])
        if old:
            it["first_seen"] = old.get("first_seen", it["first_seen"])
            if it["source"] in ("wevity", "ontong") and old.get("date"):
                it["date"] = old["date"]      # 위비티는 게시일이 없어 처음 본 날을 게시일로 둔다
        # 오래된 글을 처음 본 것(첫 수집, 학과 추가, 첫 페이지에 다시 올라온 고정 글)은 '새 글'이 아니다.
        # 처음 본 시각은 게시일 + 2일을 넘지 않게 한다.
        if it.get("date"):
            cap = (date.fromisoformat(it["date"]) + timedelta(days=2)).isoformat() + "T09:00:00+09:00"
            if it["first_seen"] > cap:
                it["first_seen"] = cap
    # 제목에서 읽은 마감은 늘 지금 규칙으로 다시 읽는다 (첫 페이지에서 밀려난 글에 예전 규칙의 값이 남지 않게, 12/31)
    for it in all_items:
        if it.get("deadline_src") == "title":
            it["deadline"] = deadline_from_title(it["title"], it["date"])
            it["deadline_src"] = "title" if it["deadline"] else None
    # 마감일이 남은 글은 오래돼도 남긴다 (jedaero 는 접수 시작일이 날짜라서)
    keep_key = lambda it: max(it["date"] or "9999", it.get("deadline") or "")
    all_items = [it for it in all_items if it.get("pinned") or keep_key(it) >= cutoff]
    # 고정 공지라도 아주 오래된 건 뺀다
    all_items = [it for it in all_items if (it["date"] or "9999") >= (TODAY - timedelta(days=365)).isoformat()]
    all_items = merge_dupes(all_items, dept_names)
    seen, uniq = set(), []
    for it in all_items:
        if it["id"] not in seen:
            seen.add(it["id"])
            uniq.append(it)
    uniq.sort(key=lambda x: (x["date"] or "", x["first_seen"]), reverse=True)

    # 저장 전 검사 (12/31): 모든 정보원의 글이 여기를 지난다. 틀린 칸은 비우고 이유는 rejects.json 에
    uniq, bad = check.check_items(uniq, deadline_from_title, NOW, fresh={it["id"] for got in fresh.values() for it in got})
    items_out = {
        "_note": "collector/collect.py 가 만든 실제 수집 데이터. 제목·날짜·링크만 저장한다. 원문은 링크에서.",
        "generated_at": NOW_S,
        "collector": COLLECTOR_BY,
        "school_at": NOW_S if not SKIP_SCHOOL else (prev.get("school_at") or prev.get("generated_at")),
        "sources": sources,
        "dept_boards": sorted(dept_names),  # 글을 모으는 학과 게시판 (화면이 '아직 안 모음' 안내에 씀)
        "items": uniq,
    }

    print("학식")
    prev_meals = load_prev("meals.json") or {"restaurants": {}}
    rest = {}
    monday = TODAY - timedelta(days=TODAY.weekday())
    for m in cfg["meals"]:
        r = {"label": m["label"], "source": m["url"]}
        if m.get("fallback"):
            r["fallback"] = m["fallback"]
        if SKIP_SCHOOL and "jejunu.ac.kr" in m["url"]:
            old = prev_meals["restaurants"].get(m["id"]) or {}
            rest[m["id"]] = dict(old, label=m["label"], source=m["url"]) if old else dict(r, days={})
            print(f"  {m['id']}: 건너뜀 (지난 식단 그대로)")
            continue
        try:
            days = parse_meals(f.get(m["url"]), m, TODAY.year)
            if not days:
                raise RuntimeError("0일")
            r["days"] = days = keep_week(near_days(days), (prev_meals["restaurants"].get(m["id"]) or {}).get("days"))
            if not days:
                raise RuntimeError("날짜가 모두 오늘에서 멂")
            r["updated"] = NOW_S
            if max(days) < monday.isoformat():
                r["stale"] = True
                r["stale_note"] = m.get("stale_note") or "학교 페이지가 아직 이번 주 식단이 아니에요."
            print(f"  {m['id']}: {len(days)}일")
        except Exception as e:
            failed.append("meal:" + m["id"])
            old = prev_meals["restaurants"].get(m["id"], {})
            r["days"] = old.get("days", {})
            r["updated"] = old.get("updated")
            if r["days"] and max(r["days"]) < monday.isoformat():
                r["stale"], r["stale_note"] = True, m.get("stale_note") or "학교 페이지가 아직 이번 주 식단이 아니에요."
            r["error"] = f"{type(e).__name__}: {e}"[:200]
            print(f"  {m['id']}: 실패 {e}", file=sys.stderr)
        rest[m["id"]] = r
    for k, v in cfg["meals_link_only"].items():
        rest[k] = dict(v, days={})
    # 1호관: 업체 사이트에서 읽어 본다 (막히면 링크만)
    rest["one"] = collect_chef(f, prev_meals["restaurants"])
    order = ["baekdu", "six", "one", "sara"]
    meals_out = {
        "_note": "collector/collect.py 가 학교 식단 페이지에서 만든 데이터.",
        "generated_at": NOW_S,
        "week": monday.isoformat(),
        "restaurants": {k: rest[k] for k in order if k in rest} | {k: v for k, v in rest.items() if k not in order},
    }

    print("학사일정")
    acad_out = None
    prev_acad = load_prev("academic.json")
    if SKIP_SCHOOL:
        print("  건너뜀")
    elif not prev_acad or (prev_acad.get("generated_at") or "")[:10] != TODAY.isoformat():  # 하루 한 번만 받는다
        years = [TODAY.year] + ([TODAY.year + 1] if TODAY.month >= 11 else [])
        events = []
        try:
            for y in years:
                try:
                    events += parse_academic(f.get(ACAD_URL.format(y=y)), y)
                except Exception as e:
                    if y == TODAY.year:
                        raise
                    print(f"  {y}: 아직 없음 ({e})")
            if acad_short(events, prev_acad, TODAY.year):
                raise RuntimeError(f"{len(events)}건뿐 (구조가 바뀌었을 수 있음)")
            seen_e, uniq_e = set(), []
            for e in sorted(events, key=lambda e: (e["start"], e["title"])):
                k = (e["start"], e["title"])
                if k not in seen_e:
                    seen_e.add(k)
                    uniq_e.append(e)
            acad_out = {"_note": "collector/collect.py 가 학교 학사일정 페이지에서 하루 한 번 만든 데이터.",
                        "generated_at": NOW_S, "source": ACAD_URL.format(y=TODAY.year), "events": uniq_e}
            print(f"  {len(uniq_e)}건")
        except Exception as e:
            failed.append("academic")
            print(f"  실패 {e}", file=sys.stderr)
    else:
        print("  오늘 이미 받음")

    if acad_out:
        write_json("academic.json", acad_out)
    write_json("items.json", items_out)
    write_json("meals.json", meals_out)
    # 공고문 읽어 대상 조건 뽑기 (11/29 사용자 결정: 장학·모집 글은 본문·첨부까지 연다). 실패해도 수집은 성공으로 둔다
    print("공고문 조건")
    soft = []
    try:
        if SKIP_SCHOOL:   # 공고문도 학교 사이트라 PC 가 읽는다. 지난 결과(conditions.json)는 그대로
            raise SystemExit

        import conditions
        prev_c = load_prev("conditions.json") or {}
        prev_ai = prev_c.get("ai") or {}
        n_old = conditions.drop_stale(prev_c.get("auto") or {}, uniq)      # 예전 규칙이 읽은 마감 지우기 (12/31)
        auto, done, left = conditions.update(f, uniq, prev_c.get("auto"), TODAY.isoformat(), ai_done=prev_ai.keys())
        ids = {it["id"] for it in uniq}
        auto = {k: v for k, v in auto.items() if k in ids}   # 사라진 글은 뺀다
        ai = {k: v for k, v in prev_ai.items() if k in ids}
        by_id = {it["id"]: it for it in uniq}
        for got in (auto, ai):
            bad += check.check_conds(got, by_id, deadline_from_title, NOW, {k: a.get("title") for k, a in auto.items()})
        cond_out = {"_note": prev_c.get("_note", ""), "items": prev_c.get("items", []),
                    "_auto_note": "collector/conditions.py 가 본문·첨부(PDF·HWP)를 읽고 규칙으로 뽑은 조건. ev 는 근거 문장 조각. 화면엔 '공고문 자동'",
                    "auto": auto,
                    "_ai_note": "Actions 에서 Claude 가 공고문 글자를 읽고 채운 것(collector/ai_merge.py). 규칙이 못 찾은 칸만 쓴다. 화면엔 'AI 추정'",
                    "ai": ai}
        write_json("conditions.json", cond_out)
        print(f"  새로 읽음 {done}건, 남은 것 {left}건")
        # 본문·첨부에서 찾은 마감일을 제목에 마감일이 없는 글에 넣는다 (12/1). 화면엔 '공고문에서' 표시
        n_dl = 0
        for it in uniq:
            a = auto.get(it["id"])
            if a and a.get("deadline") and not it.get("deadline"):
                it["deadline"], it["deadline_src"], it["deadline_ev"] = a["deadline"], "body", a.get("deadline_ev")
                it["deadline_v"] = a.get("v")
                if a.get("apply_start"):
                    it["apply_start"] = a["apply_start"]
                n_dl += 1
            elif ai.get(it["id"], {}).get("deadline") and not it.get("deadline"):
                x = ai[it["id"]]
                it["deadline"], it["deadline_src"], it["deadline_ev"] = x["deadline"], "ai", x.get("deadline_ev")
                if x.get("apply_start"):
                    it["apply_start"] = x["apply_start"]
                n_dl += 1
        if n_dl or n_old:
            write_json("items.json", items_out)
            print(f"  공고문에서 찾은 마감일 {n_dl}건")
    except SystemExit:
        print("  건너뜀")
    except Exception as e:
        soft.append(f"공고문 조건 읽기 실패 {type(e).__name__}")
        print(f"  조건 읽기 실패 {type(e).__name__}: {e}"[:200], file=sys.stderr)
    old_bad = (load_prev("rejects.json") or {}).get("rejects")
    log = check.merge_log(old_bad, bad, {it["id"] for it in uniq}, TODAY.isoformat())
    if log != old_bad:
        write_json("rejects.json", {"_note": "저장 전 검사(collector/check.py)가 비운 칸. 화면에는 쓰지 않는다.", "rejects": log})
    print(f"검사에서 걸림 {len(bad)}건 (쌓인 것 {len(log)}건)")
    try:
        site_cfg = json.loads((OUT_DIRS[0] / "config.json").read_text(encoding="utf-8"))
        write_feeds(uniq, acad_out or load_prev("academic.json"), site_cfg, deps)
    except Exception as e:
        failed.append("feeds")
        soft.append(f"구독 파일 실패 {type(e).__name__}")
        print(f"  구독 파일 실패 {e}", file=sys.stderr)
    write_json("health.json", {"_note": "마지막 수집에서 데이터에 안 남는 실패(collector/health.py 가 읽음). 화면에는 쓰지 않는다.",
                               "at": NOW_S, "by": COLLECTOR_BY, "failed": soft})
    print(f"글 {len(uniq)}건, 요청 {f.count}번, 실패 {failed or '없음'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
