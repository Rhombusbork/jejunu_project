"""조용히 멈춘 곳 찾기 (12/31). 모은 데이터만 보고, 멈췄는데 아무도 모르는 정보원을 적는다. 인터넷에 요청하지 않는다.

- collect.py 가 모을 때: 열쇠가 없거나 글 수가 평소의 1/3 아래로 줄면 그 정보원을 ok=False 로 적는다(지난 글은 그대로 둔다).
- GitHub 의 collect.yml 이 하루 4번: `python collector/health.py` 가 문제를 한 줄씩 쓰고, 있으면 '자동 수집 실패' 이슈를 연다.
  PC 가 모은 데이터도 여기서 본다 (전에는 PC 쪽 실패가 이슈까지 가지 않았다).
문구에는 날마다 바뀌는 숫자를 넣지 않는다. 문구가 같으면 이슈에 댓글을 또 달지 않기 때문이다.
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEYED = {"kmooc": "DATA_GO_KR_KEY", "ontong": "YOUTHCENTER_API_KEY"}   # 열쇠(GitHub Secrets)가 있어야 모으는 곳
MIN_USUAL = 6          # 평소 글이 이보다 적은 곳은 줄어도 우연일 수 있어 세지 않는다
LOW_DAYS = 7           # 줄어든 채 이만큼 지나면 그 수를 새 평소로 본다 (그동안 이슈가 열려 있다)
KEY_HOURS = 20         # 열쇠로 모으는 곳은 하루 한 번쯤
KEEP_KEYED_DAYS = 3    # 열쇠 없는 쪽(PC)이 다른 쪽(GitHub)의 결과를 믿고 두는 날수
SCHOOL_HOURS = 48      # 학교 쪽(PC)이 이만큼 멈추면 알린다
BOARD_DAYS = 4         # 학과 게시판은 하루 한 번씩 돌아가며 받는다
FILE_DAYS = 4          # 학사일정·버스·학식은 하루 한 번 이상 받는다


def _t(s):
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone(timedelta(hours=9)))
    except (TypeError, ValueError):
        return None


def older(s, now, **kw):
    """시각 s 가 없거나 now 에서 kw 만큼보다 오래됐는가"""
    d = _t(s)
    return d is None or now - d > timedelta(**kw)


def dropped(n, usual):
    return bool(usual and usual >= MIN_USUAL and n * 3 < usual)


def count_state(n, old, now):
    """이번 글 수 n 과 지난 기록 old({'usual','low_since',...}) → (기록에 더할 칸, 문제 문구 | None)"""
    usual = old.get("usual") or (old.get("count") if old.get("ok", True) else None)
    if not dropped(n, usual):
        return {"usual": n}, None
    since = old.get("low_since") or now.isoformat()
    if older(since, now, days=LOW_DAYS):
        return {"usual": n}, None
    return {"usual": usual, "low_since": since}, f"글이 갑자기 줄어듦 (평소 {usual}건쯤, 구조가 바뀌었을 수 있음)"


def no_key(sid, name, old, now):
    """열쇠 없이 돌 때 그 정보원을 어떻게 적을까. 다른 쪽이 최근에 모았거나 진짜 오류를 남겼으면 그대로 둔다"""
    err = str(old.get("error") or "")
    if old.get("updated") and not older(old["updated"], now, days=KEEP_KEYED_DAYS) or (err and not err.startswith("열쇠 없음")):
        return dict(old)
    return {"name": name, "updated": old.get("updated"), "ok": False, "count": 0,
            "error": f"열쇠 없음 (저장소 Settings → Secrets 에 {KEYED[sid]})"}


def configured(cfg):
    return {b["id"]: b["name"] for b in cfg["boards"]} | {"dept": "학과 게시판"} | {
        k: cfg[k]["name"] for k in ("jedaero", "library", "jiles", "wevity", "kmooc", "ontong", "youth") if cfg.get(k)}


def problems(cfg, items, meals, academic, bus, run, now):
    """데이터 파일들 → 문제 문구 목록"""
    out, src = [], items.get("sources") or {}
    for sid, name in configured(cfg).items():
        s = src.get(sid)
        if not s:
            out.append(f"{name}({sid}): 설정에는 있는데 모은 기록이 없음")
        elif not s.get("ok"):
            out.append(f"{name}({sid}): {s.get('error') or '실패'}")
        elif sid != "dept" and sid not in {b["id"] for b in cfg["boards"]} and older(s.get("updated"), now, hours=SCHOOL_HOURS):
            out.append(f"{name}({sid}): {str(s.get('updated'))[:10]} 뒤로 새로 모으지 못함")
    if older(items.get("school_at"), now, hours=SCHOOL_HOURS):
        out.append(f"학교 게시판 전체: {str(items.get('school_at'))[:10]} 뒤로 PC 수집이 멈춤")
    else:      # PC 가 통째로 멈췄으면 아래는 모두 같은 까닭이라 따로 적지 않는다
        for b, at in sorted(((src.get("dept") or {}).get("boards_at") or {}).items()):
            if older(at, now, days=BOARD_DAYS):
                out.append(f"학과 게시판 {b}: {at[:10]} 뒤로 받지 못함")
        for what, at in (("학사일정", (academic or {}).get("generated_at")), ("버스 시간표", (bus or {}).get("fetched_at"))):
            if older(at, now, days=FILE_DAYS):
                out.append(f"{what}: {str(at)[:10]} 뒤로 받지 못함")
    rest = (meals or {}).get("restaurants") or {}
    for m in cfg["meals"] + [{"id": "one", "label": "1호관"}]:
        r = rest.get(m["id"]) or {}
        if r.get("error"):
            out.append(f"학식 {m['label']}: {r['error']}")
        elif older(r.get("updated"), now, days=FILE_DAYS):
            out.append(f"학식 {m['label']}: {str(r.get('updated'))[:10]} 뒤로 받지 못함")
    out += [f"마무리 단계: {x}" for x in (run or {}).get("failed") or []]
    return out


def main(data=ROOT / "site" / "data"):
    def load(name):
        try:
            return json.loads((Path(data) / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    cfg = json.loads((ROOT / "collector" / "sources.json").read_text(encoding="utf-8"))
    for p in problems(cfg, load("items.json"), load("meals.json"), load("academic.json"), load("bus.json"), load("health.json"),
                      datetime.now(timezone.utc)):
        print("- " + " ".join(p.split())[:260])
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
