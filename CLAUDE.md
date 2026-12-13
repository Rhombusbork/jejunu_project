# CLAUDE.md — 제주대 모아보기 site

Maintains the site **https://rhombusbork.github.io/jejunu_project/**, the output of HRA 20th cohort Team 1's 기업실무 (presented 12/12).
Started fresh on 2026-12-13 by moving only the site from `hra_companywork`. Past work history: branches `mvp/*` in the private `working_system`.

## Task → doc
| Task | Read |
|---|---|
| Past records, per-edition screen sources | `docs/유지_안내.md` '지난 기록' |
| Site URLs, editions (`?v=…`), folders | `docs/유지_안내.md` '사이트 주소' |
| How collectors, Actions, data, certificates run | `docs/유지_안내.md` '남긴 것과 돌아가는 방식' |
| Decision log (a dated line per change) | `docs/결정_기록.md` |
| Collection design criteria, information sources | `docs/정보원_종합.md`, `docs/정보원_조사/` |
| How to make writing, design, web | `~/kitbag/CLAUDE.md` |

## Rules
- **Public repo.** Never upload real names, contacts, student numbers, KakaoTalk captures or API keys. Keys only in GitHub Secrets.
- The school site's robots.txt blocks everything. First pages only, 2–4 times a day, 2–3 s between requests, always link the original.
  Exception (11/29): scholarship/recruitment posts — to read eligibility, body plus up to 2 attachments, at most 6 new posts per run, each post once, never open name-list/result posts.
  Never store the original text.
- Connection failures: per request retry up to 3 times after 10/30/60 s; a host failing 3 times in a row is skipped for that run.
- `git pull` at start; commit and push right after edits (data commits arrive often).
