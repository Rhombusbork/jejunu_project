"""제목·본문의 상태 말 읽기 (12/31): 이미 닫힌 글인가, 신청 기간을 늘린 글인가. 시험: tests/test_status.py
닫힌 글이 열려 보이거나(남은 마감이 뜸) 늘린 글이 닫혀 보이면(예전 마감이 남음) 안 된다."""
import re

_BRACKET = re.compile(r"[\[(【<〔（]([^\[\]()【】<>〔〕（）]*)[\])】>〕）]")
_END = r"마감|(?:모집|접수|신청|선발)\s*(?:완료|종료)|조기\s*종료|^\s*종료\s*$"
# '마감' 이 있어도 아직 닫히지 않은 것: 날짜가 같이 적힘, 임박, 선착순·소진 시, 마감될 수 있음, 연장
_NOT_YET = re.compile(r"\d\s*[./:월일시]|D\s*-|임박|선착순|소진|예정|가능|수\s*있|마감\s*(?:일|시|전|대학|연장)|연장")
_BARE = re.compile(r"조기\s*(?:마감|종료)(?!\s*(?:될|되|할|가능|예정|대학|시|일|임박))|마감\s*완료|^\s*마감\s*[)\]:]")

_APPLY = r"(?:신청|접수|모집|공모|응모|제출|지원|마감)"
_EXT = re.compile(rf"{_APPLY}\s*(?:기간|기한|일)?\s*(?:을\s*)?연장(?!\s*신청)|^\s*(?:기간|기한)?\s*연장\s*$")

# 근거의 끝 날짜 바로 뒤가 이러면 그 날짜는 바뀌기 전 것이다: "1. 8. → 1. 15.", "(1. 15.까지 연장)"
MOVED = re.compile(r"[^가-힣]{0,14}(?:까지)?\s*(?:→|⇒|➔|➜|->)\s*[^가-힣]{0,8}\d|.{0,30}?(?:연장|변경)(?!\s*(?:될|되면|할|시|가능|신청|희망))")
BODY_CLOSED = re.compile(r"(?:모집|신청|접수|선발)[^.\d]{0,12}(?:마감|종료|완료)\s*(?:되었|됐|하였|했)(?:습|음|으며|기에|다)")


def closed(title):
    for m in _BRACKET.finditer(title):
        if re.search(_END, m[1]) and not _NOT_YET.search(m[1]):
            return True
    bare = _BRACKET.sub(" ", title)
    return bool(_BARE.search(bare)) and not re.search(r"선착순|소진", bare)


def extended(title):
    return any(_EXT.search(x) for x in [_BRACKET.sub(" ", title)] + [m[1] for m in _BRACKET.finditer(title)])


def key(title):
    """상태 말만 뺀 제목. [기관명] 과 [추가모집] 은 남긴다: 다른 기관·다른 차수는 다른 글이다"""
    def keep(m):
        x = m[1]
        if re.search(r"\d\s*[./월]\s*\d", x) and not re.search(r"차|[가-힣A-Za-z]{2,}", re.sub(r"까지|마감", "", x)):
            return " "           # "(~1. 15.(금) 18:00)" 처럼 날짜만 든 괄호
        return " " if closed(m[0]) or extended(m[0]) or re.search(r"내용\s*(?:추가|수정)|^\s*수정\s*$|기준\s*$", x) else m[0]
    return re.sub(r"[\s\W_]+", "", _BRACKET.sub(keep, title)).lower()
