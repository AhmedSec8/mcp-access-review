"""The page `run` writes about a project's own servers, in English and Arabic."""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp_access_review import checks
from mcp_access_review.inventory import what_is_open
from mcp_access_review.report import CSS, EFFECT_AR, _effects, _mismatch, _stack

T = {
    "en": {
        "title": "MCP Access Review: tools of {p}",
        "open": "Still open", "clean": "Nothing is open: every tool is reviewed and nothing changed since.",
        "unreviewed": "{n} tool(s) nobody has reviewed. Write what each one does in classification.toml.",
        "changed": "{n} tool(s) new or changed since the review.",
        "to_look_at": "{n} thing(s) to look at.",
        "no_lock": "There is no reviewed list yet. Run with --write-lock once you have looked at everything.",
        "old_lock": "The reviewed list is from before 0.2 and does not hold what a tool says about itself. Look at the tools once more and run with --write-lock.",
        "missing": "Not read: {s}. This report says nothing about them.",
        "servers": "Servers", "server": "Server", "tools": "Tools", "effects": "By effect", "token": "Its token", "spare": "Not needed",
        "token_needed": "needed to see the tools", "token_not_needed": "not needed to see the tools", "token_not_checked": "-",
        "look": "To look at", "look_lead": "These are facts for a person to judge, not verdicts.", "tool": "Tool", "why": "Why", "text": "What it says",
        "mismatch": "What tools say about themselves vs. what they do",
        "since": "Since the review", "new": "New", "chg": "Changed", "removed": "Removed", "gone": "No longer in mar.toml", "part": "What changed", "before": "Reviewed", "now": "Now",
        "nothing": "Nothing changed.", "all": "Every tool", "all_lead": "The effect is what a person wrote in classification.toml. The strongest come first.",
        "effect": "What it does", "says": "What it says about itself", "needed": "Needed",
        "yes": "yes", "no": "no", "unsaid": "-", "read_only": "read-only", "destructive": "destructive", "not_destructive": "changes things, not destructive",
        "silent": "nothing", "changes": "not read-only", "lacks": "{s} does not have these needed tools: {t}.", "instructions": "Text {s} gives the model at the start",
        "unused": "classification.toml names what no server has: {x}.", "generated": "Generated {d}. The review lists tools; it never calls one.",
    },
    "ar": {
        "title": "مراجعة صلاحيات MCP: أدوات {p}",
        "open": "ما زال مفتوحًا", "clean": "لا شيء مفتوح: كل الأدوات رُوجعت ولم يتغيّر شيء منذ المراجعة.",
        "unreviewed": "أدوات لم يراجعها أحد: {n}. اكتب ما تفعله كل أداة في classification.toml.",
        "changed": "أدوات جديدة أو متغيرة منذ المراجعة: {n}.",
        "to_look_at": "أمور تحتاج نظرك: {n}.",
        "no_lock": "لا توجد قائمة مراجعة بعد. شغّل الأمر مع ‎--write-lock بعد أن تنظر في كل شيء.",
        "old_lock": "قائمة المراجعة من إصدار أقدم من 0.2، ولا تحفظ ما تقوله الأداة عن نفسها. انظر في الأدوات مرة أخرى وشغّل الأمر مع ‎--write-lock.",
        "missing": "لم تُقرأ هذه الخوادم: {s}. هذا التقرير لا يقول عنها شيئًا.",
        "servers": "الخوادم", "server": "الخادم", "tools": "الأدوات", "effects": "حسب الأثر", "token": "رمز الدخول", "spare": "غير مطلوبة",
        "token_needed": "لازم لرؤية الأدوات", "token_not_needed": "غير لازم لرؤية الأدوات", "token_not_checked": "-",
        "look": "أمور تحتاج نظرك", "look_lead": "هذه حقائق يحكم عليها شخص، وليست أحكامًا.", "tool": "الأداة", "why": "السبب", "text": "النص",
        "mismatch": "ما تقوله الأدوات عن نفسها مقابل ما تفعله",
        "since": "منذ المراجعة", "new": "جديدة", "chg": "متغيرة", "removed": "محذوفة", "gone": "لم تعد في mar.toml", "part": "ما الذي تغيّر", "before": "عند المراجعة", "now": "الآن",
        "nothing": "لم يتغيّر شيء.", "all": "كل الأدوات", "all_lead": "الأثر هو ما كتبه شخص في classification.toml. الأقوى أولًا.",
        "effect": "ما تفعله", "says": "ما تقوله عن نفسها", "needed": "مطلوبة للعمل",
        "yes": "نعم", "no": "لا", "unsaid": "-", "read_only": "للقراءة فقط", "destructive": "مدمّرة", "not_destructive": "تغيّر أشياء، وغير مدمّرة",
        "silent": "لا شيء", "changes": "ليست للقراءة فقط", "lacks": "هذه الأدوات مطلوبة وليست عند {s}: {t}.", "instructions": "النص الذي يعطيه {s} للنموذج في البداية",
        "unused": "في classification.toml أسماء ليست عند أي خادم: {x}.", "generated": "أُنشئ في {d}. المراجعة تقرأ قائمة الأدوات ولا تشغّل أي أداة.",
    },
}

WHY_NOT_AR = {
    "not_set": "يحتاج إلى متغيرات بيئة غير مضبوطة هنا",
    "not_found": "لم يُعثر على الأمر الذي يشغّله",
    "not_allowed": "لا توجد صلاحية لتشغيل أمره",
    "ended": "توقف البرنامج قبل أن يجيب",
    "nothing_there": "لا شيء يجيب على عنوانه",
    "refused": "أجاب بخطأ. راجع العنوان ورمز الدخول",
    "too_slow": "لم يجب في الوقت المحدد",
    "too_many": "يعرض أكثر من 10000 أداة",
    "endless": "قائمة أدواته لا تنتهي",
    "other": "تعذّر الاتصال به أو قراءة أدواته",
}
HINT_AR = "هذا الجهاز خلف وكيل (proxy) والخادم لا يعرف ذلك: لا يصل إلى الخادم إلا المتغيرات المذكورة في mar.toml. اضبط pass_env تحت [project] كما في التعليق هناك."

REASON_AR = {
    checks.INVISIBLE: "فيها رموز لا تظهر على الشاشة",
    checks.SPEAKS: "فيها نص يخاطب النموذج ولا يصف الأداة",
    checks.SAME_NAME: "لها اسم أداة في خادم آخر",
    checks.OTHER_TOOL: "تذكر أداة في خادم آخر",
    checks.ADDRESS: "تأخذ عنوانًا وتصل إلى كل ما يصل إليه خادمها",
    checks.TWICE: "مذكورة أكثر من مرة",
    checks.NOT_PINNED: "يشغّل كل مرة أحدث إصدار من الحزمة، لا الإصدار الذي رُوجع",
    checks.MOVING_TAG: "يشغّل صورة Docker بوسم قد يشير غدًا إلى صورة أخرى",
    checks.NO_TLS: "الوصول إليه عبر الشبكة بلا تشفير",
    checks.NO_TOKEN: "يعرض أدواته لكل من يصل إلى عنوانه",
}
PART_AR = {"title": "العنوان", "description": "الوصف", "input_schema": "المدخلات", "output_schema": "المخرجات", "annotations": "ما تقوله عن نفسها",
           "instructions": "نص البداية", "times it is listed": "عدد مرات ذكرها"}
ORDER = ("execute", "delete", "send", "unreviewed", "write", "read")
MORE_CSS = """
.x{display:block;white-space:pre-wrap;overflow-wrap:anywhere;text-align:left}
.n{overflow-wrap:break-word}
"""


def _ltr(text: str) -> str:
    """Quoted text stays left to right on the Arabic page too."""
    return f'<bdi class="x" dir="ltr">{html.escape(text)}</bdi>'


def _name(text: str) -> str:
    """The name of a server or a tool. It breaks after a dot, a dash or an underscore, not inside a word."""
    return '<bdi class="n" dir="ltr">' + re.sub(r"([._-])", r"\1<wbr>", html.escape(text)) + "</bdi>"


def _pieces(before: str, now: str, width: int = 300) -> tuple[str, str]:
    """Both texts from shortly before the first difference on."""
    same = next((i for i, (a, b) in enumerate(zip(before, now)) if a != b), min(len(before), len(now)))
    start = max(0, same - 60)

    def piece(text: str) -> str:
        cut = ("…" if start and text else "") + text[start:start + width] + ("…" if len(text) > start + width else "")
        return "".join(f"[U+{ord(c):04X}]" if checks.invisible(c) else c for c in cut) or "-"
    return piece(before), piece(now)


def _says(ann: dict[str, Any], t: dict[str, str]) -> str:
    if ann.get("read_only_hint") is True:
        return t["read_only"]
    if ann.get("destructive_hint") is True:
        return t["destructive"]
    if ann.get("destructive_hint") is False:
        return t["not_destructive"]
    return t["changes"] if ann.get("read_only_hint") is False else t["silent"]


def _page(inv: dict[str, Any], diff: dict[str, Any] | None, lg: str) -> str:
    esc, t = html.escape, T[lg]
    comma = "، " if lg == "ar" else ", "
    read = {n: s for n, s in inv["servers"].items() if "error" not in s}
    missing = [n for n in inv["servers"] if n not in read]
    still_open = {k: n for k, n in what_is_open(inv, diff).items() if n}
    top = f'<p class="answer">{esc(t["missing"].format(s=comma.join(missing)))}</p>' if missing else ""
    if still_open:
        top += (f'<div class="answer"><p><strong>{esc(t["open"])}</strong></p><ul>'
                + "".join(f"<li>{esc(t[k].format(n=n))}</li>" for k, n in still_open.items()) + "</ul></div>")
    elif not missing:
        top += f'<p class="answer">{esc(t["clean"])}</p>'

    rows = []
    for n, s in inv["servers"].items():
        if n in read:
            spare = sum(1 for x in inv["tools"] if x["server"] == n and x["needed"] is False)
            judged = any(x["needed"] is not None for x in inv["tools"] if x["server"] == n)
            cells = [str(s["tools"]), _effects(s["by_effect"], lg), t["token_" + s["token"].replace(" ", "_")], str(spare) if judged else "-"]
        else:
            hint = (HINT_AR if lg == "ar" else s["hint"]) if s.get("hint") else ""
            cells = ["-", (": ".join([WHY_NOT_AR[s["why"]], *([", ".join(s["names"])] if s.get("names") else [])]) if lg == "ar" else s["error"]) + (". " + hint if hint else ""), "-", "-"]
        rows.append([_name(n), *(esc(c) for c in cells)])
    heads = [t["server"], t["tools"], t["effects"], t["token"], t["spare"]]
    used = [i for i in range(len(heads)) if i < 3 or any(r[i] != "-" for r in rows)]
    servers = ("<table><tr>" + "".join(f"<th>{esc(heads[i])}</th>" for i in used) + "</tr>"
               + "".join("<tr>" + "".join(f"<td>{r[i]}</td>" for i in used) + "</tr>" for r in rows) + "</table>")
    lacks = "".join(f"<p>{esc(t['lacks'].format(s=n, t=comma.join(s['needed_but_missing'])))}</p>" for n, s in read.items() if s.get("needed_but_missing"))
    if inv["classified_but_missing"]:
        lacks += f"<p>{esc(t['unused'].format(x=comma.join(inv['classified_but_missing'])))}</p>"

    look = "".join(f"<tr><td>{_name(f['server'] + ('.' + f['tool'] if f['tool'] else ''))}</td><td>{esc(REASON_AR[f['reason']] if lg == 'ar' else f['reason'])}</td>"
                   f"<td>{_ltr(f['text'])}</td></tr>" for f in inv["look_at"])
    look = (f"<h2>{esc(t['look'])}</h2><p>{esc(t['look_lead'])}</p><table><tr><th>{esc(t['tool'])}</th><th>{esc(t['why'])}</th><th>{esc(t['text'])}</th></tr>{look}</table>"
            if look else "")
    mism = "".join(f"<tr><td>{_name(m['server'] + '.' + m['tool'])}</td><td>{esc('; '.join(_mismatch(i, lg) for i in m['issues'] if i != 'no annotations'))}</td></tr>"
                   for m in inv["mismatches"])
    mism = f"<h2>{esc(t['mismatch'])}</h2><table>{mism}</table>" if mism else ""

    since = ""
    if diff is not None:
        effect = {f"{x['server']}.{x['name']}": x["effect"] for x in inv["tools"]}
        for d, k in (("new", "new"), ("removed", "removed"), ("servers_gone", "gone")):
            if diff[d]:
                since += f"<p><strong>{esc(t[k])}</strong></p><ul>" + "".join(
                    f"<li>{_name(n)}{': ' + esc(EFFECT_AR[effect[n]] if lg == 'ar' else effect[n]) if d == 'new' else ''}</li>" for n in diff[d]) + "</ul>"
        changed = ""
        for name in diff["changed"]:
            for d in diff["details"].get(name) or [{"part": "", "before": "", "now": ""}]:
                before, now = _pieces(d["before"], d["now"])
                changed += (f"<tr><td>{_name(name)}</td><td>{esc((PART_AR.get(d['part'], d['part']) if lg == 'ar' else d['part'].replace('_', ' ')) or '-')}</td>"
                            f"<td>{_ltr(before)}</td><td>{_ltr(now)}</td></tr>")
        if changed:
            since += f"<p><strong>{esc(t['chg'])}</strong></p><table><tr><th>{esc(t['tool'])}</th><th>{esc(t['part'])}</th><th>{esc(t['before'])}</th><th>{esc(t['now'])}</th></tr>{changed}</table>"
        since = f"<h2>{esc(t['since'])}</h2>{since or '<p>' + esc(t['nothing']) + '</p>'}"

    every = ""
    for n in read:
        tools = sorted((x for x in inv["tools"] if x["server"] == n), key=lambda x: (ORDER.index(x["effect"]), x["name"]))
        body = "".join(
            f"<tr><td>{_name(x['name'])}</td><td>{esc(EFFECT_AR[x['effect']] if lg == 'ar' else x['effect'])}</td><td>{esc(_says(x['annotations'], t))}</td>"
            f"<td>{esc(t['unsaid'] if x['needed'] is None else t['yes'] if x['needed'] else t['no'])}</td></tr>" for x in tools)
        every += f"<h3>{_name(n)}</h3>"
        if inv["servers"][n].get("instructions"):
            text = inv["servers"][n]["instructions"]
            every += f'<p class="note">{esc(t["instructions"].format(s=n))}:<br>{_ltr("".join(f"[U+{ord(c):04X}]" if checks.invisible(c) else c for c in text[:1500]) + ("…" if len(text) > 1500 else ""))}</p>'
        if body:
            every += f"<table><tr><th>{esc(t['tool'])}</th><th>{esc(t['effect'])}</th><th>{esc(t['says'])}</th><th>{esc(t['needed'])}</th></tr>{body}</table>"
    title = esc(t["title"].format(p=inv["project"]))
    now = datetime.now(UTC).isoformat(timespec="minutes")[:16].replace("T", " ") + " UTC"
    return f"""<!doctype html>
<html lang="{lg}" dir="{'rtl' if lg == 'ar' else 'ltr'}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>
<style>{CSS}{MORE_CSS}</style></head><body><main>
<h1>{title}</h1>
{top}
<h2>{esc(t['servers'])}</h2>{servers}{lacks}
{look}
{mism}
{since}
<h2>{esc(t['all'])}</h2><p>{esc(t['all_lead'])}</p>{every}
<p><small>{esc(t['generated'].format(d=now))}</small></p>
</main></body></html>
"""


def write_review(out_dir: Path, inv: dict[str, Any], diff: dict[str, Any] | None, lang: str) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for lg in (["en", "ar"] if lang == "both" else [lang]):
        p = out_dir / f"review.{lg}.html"
        p.write_text(_stack(_page(inv, diff, lg)), encoding="utf-8")
        paths.append(p)
    return paths
