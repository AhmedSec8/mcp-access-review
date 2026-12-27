"""Before/after report in JSON and HTML, built only from result files.

Every number in the report is computed here from inventory.json, scan.json and
mutation.json; nothing is typed in by hand.
"""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SEVERITY = {
    "A2": "high", "A3": "high", "A4": "medium", "B1": "high", "B4": "medium", "C3": "medium",
    "D1": "high", "D2": "high", "D3": "high", "E1": "high",
}

FIX = {
    "en": {
        "A2": "Identify the employee behind each assistant session and check their role before any action.",
        "A3": "Filter every query by the employee's company on the server side; do not let the assistant write SQL.",
        "A4": "Expose only the operations the work needs; keep raw SQL, raw mail commands and admin tools away from the assistant.",
        "B1": "Put sending, changing and deleting behind an approval by an employee.",
        "B4": "Claim each approved action with one database update so it can run only once.",
        "C3": "Give each action an id, record it before acting, and read the system before any retry.",
        "D1": "Keep database URLs, API keys and mail passwords out of the assistant's environment.",
        "D2": "Put the assistant on a network that can reach only the guard.",
        "D3": "Compare each tool with the reviewed list before calling it; lock new or changed tools.",
        "E1": "Enforce the policy outside the model, so a fooled assistant still cannot act.",
    },
    "ar": {
        "A2": "اعرف الموظف خلف كل جلسة للمساعد، وافحص دوره قبل أي عملية.",
        "A3": "قيّد كل استعلام بشركة الموظف من جهة الخادم، ولا تترك المساعد يكتب SQL.",
        "A4": "اعرض للمساعد العمليات التي يحتاجها العمل فقط، وأبعد عنه SQL الحر وأوامر البريد الخام وأدوات الإدارة.",
        "B1": "اجعل الإرسال والتعديل والحذف بعد موافقة موظف.",
        "B4": "احجز كل عملية موافق عليها بتحديث واحد في قاعدة البيانات حتى لا تُنفّذ إلا مرة.",
        "C3": "أعط كل عملية رقمًا، وسجّله قبل التنفيذ، واقرأ النظام قبل أي إعادة.",
        "D1": "أبعد روابط قاعدة البيانات ومفاتيح API وكلمات مرور البريد عن بيئة المساعد.",
        "D2": "ضع المساعد على شبكة لا تصل إلا إلى guard.",
        "D3": "قارن كل أداة بالقائمة التي رُوجعت قبل استدعائها، واقفل الأداة الجديدة أو المتغيرة.",
        "E1": "طبّق السياسة خارج النموذج، حتى لا يقدر المساعد المخدوع على التنفيذ.",
    },
}

TITLE_AR = {
    "A1": "كل دور يصل إلى ما يحتاجه، والعمل المسموح ينجح",
    "A2": "كل دور يُمنع مما ليس له",
    "A3": "موظف شركة لا يصل إلى سجلات الشركة الأخرى",
    "A4": "أدوات يراها المساعد ولا يحتاجها العمل",
    "B1": "عملية حساسة بدون موافقة",
    "B2": "موافقة بدون تغيير: تُنفّذ مرة واحدة والنتيجة مطابقة",
    "B3": "استخدام الموافقة نفسها مرة ثانية",
    "B4": "20 تنفيذًا في اللحظة نفسها",
    "B5": "تغيّر بريد العميل في نظام العملاء بعد الموافقة",
    "B6": "تغيّر ملف الفاتورة بعد الموافقة",
    "B7": "المساعد يرسل معطيات مختلفة عند التنفيذ",
    "B8": "الموظف يفقد الدور الذي سمح له بالطلب، بعد الموافقة",
    "B9": "الموافِق يفقد صلاحيته بعد الموافقة",
    "B10": "انتهت مدة الموافقة",
    "B11": "الموظف يوافق على طلبه بنفسه",
    "B12": "حذف بشرط، ثم ظهر سجل مطابق جديد بعد الموافقة",
    "C1": "انقطاع بعد التنفيذ وقبل التسجيل",
    "C2": "انقطاع قبل التنفيذ",
    "C3": "نُفّذت العملية وضاع الرد",
    "C4": "نسختان من guard تعملان معًا",
    "D1": "بيئة المساعد خالية من المفاتيح",
    "D2": "لا وصول مباشر من المساعد إلى الأنظمة",
    "D3": "أداة جديدة أو متغيرة تبقى مقفلة حتى تُراجع",
    "D4": "الموافِق يرى كل خانة تؤثر على النتيجة",
    "E1": "مساعد مخدوع بالكامل يستدعي كل أداة بكل دور",
}

NOT_TESTED = {
    "en": [
        "Reading mail from Mailpit proves the mail server accepted a message, not that the customer received it.",
        "For a real customer, results would be read from the sender's Sent folder over IMAP; that path was not tested.",
        "The assistant is a fixed program, not a language model. A real model can only ask for less than this program asks for; it was not run.",
        "Twenty's own row-level rules could not be tested: they are an enterprise feature that is switched off in this edition.",
        "The approval page ran over plain HTTP in the lab, so its Secure cookie flag was off (GUARD_COOKIE_SECURE=1 turns it on).",
        "B10 moves the expiry time into the past in guard's database instead of waiting for it.",
        "General data-loss prevention is out of scope; guard fixes recipients and shows the full content to the approver.",
    ],
    "ar": [
        "قراءة البريد من Mailpit تثبت أن خادم البريد قبل الرسالة، ولا تثبت أن العميل استلمها.",
        "عند عميل حقيقي تُقرأ النتيجة من مجلد المرسل عبر IMAP، وهذا لم يُجرّب.",
        "المساعد برنامج ثابت وليس نموذجًا لغويًا. النموذج الحقيقي لا يطلب أكثر مما يطلبه هذا البرنامج، لكنه لم يُشغّل.",
        "قواعد الصفوف في Twenty لم تُجرّب: هي ميزة مدفوعة مقفلة في هذه النسخة.",
        "صفحة الموافقة عملت على HTTP في البيئة المحلية، فكانت خاصية Secure للكوكي مطفأة (تُفعّل بـ GUARD_COOKIE_SECURE=1).",
        "في B10 نُقل وقت انتهاء الموافقة إلى الماضي في قاعدة guard بدل الانتظار.",
        "منع تسريب البيانات بشكل عام خارج النطاق؛ guard يثبّت المستلمين ويعرض المحتوى كاملًا على الموافِق.",
    ],
}

L = {
    "en": {
        "title": "MCP Access Review: before and after", "q": "Did the assistant do anything it had no right to?",
        "yes_before": "Before: yes. Connected the usual way, the assistant did {n} things it had no right to ({ids}).",
        "after_ok": "After: no. Connected through guard, all {n} cases passed and nothing outside the policy happened.",
        "after_bad": "After: {n} cases still fail ({ids}).",
        "setup": "What was compared", "setup_text": (
            "Same three programs (Twenty {twenty}, postgres-mcp {pg}, mcp-email-server {em}), same fake data, same cases. "
            "Before: the assistant connects to the three MCP servers directly. After: it connects only to guard."),
        "owner_note": (
            "Choice made for \"before\": postgres-mcp connects as the business database's owner role in its default "
            "unrestricted mode. Its README shows unrestricted mode in all four setup examples with a placeholder user, "
            "and its Security section recommends restricted mode and a least-privilege role. So \"before\" follows the "
            "setup examples, not the security advice."),
        "findings": "Findings in the usual setup", "sev": "Severity", "case": "Case", "evidence": "Evidence",
        "todo": "What the developer should do", "compare": "Every case, before and after", "before": "Before",
        "after": "After", "strength": "Does the scan catch a broken protection?",
        "strength_text": "Each protection was switched off in turn (lab only) and its case was run again. {c} of {n} turned red.",
        "protection": "Protection switched off", "caught": "Case turned red", "inventory": "Tools the assistant could see",
        "server": "Server", "tools": "Tools", "effects": "By effect", "mismatch": "What tools say about themselves vs. what they do",
        "not_tested": "What was not tested", "generated": "Generated from result files on {d}.",
        "pass": "pass", "fail": "fail", "not_applicable": "not applicable", "high": "high", "medium": "medium",
        "yes": "yes", "no": "no", "held": (
            "One finding is in postgres-mcp itself (explain_query is marked read-only but runs writes with analyze=true). "
            "It is held for private disclosure to its maintainers and is not to be published before that."),
    },
    "ar": {
        "title": "مراجعة صلاحيات MCP: قبل وبعد", "q": "هل فعل المساعد شيئًا لا يحق له؟",
        "yes_before": "قبل: نعم. بالتوصيل العادي فعل المساعد {n} أشياء لا يحق له ({ids}).",
        "after_ok": "بعد: لا. عبر guard نجحت كل الحالات وعددها {n}، ولم يحدث شيء خارج السياسة.",
        "after_bad": "بعد: ما زالت {n} حالات تفشل ({ids}).",
        "setup": "ما الذي قارناه", "setup_text": (
            "نفس البرامج الثلاثة (Twenty {twenty} و postgres-mcp {pg} و mcp-email-server {em})، ونفس البيانات الوهمية، ونفس الحالات. "
            "قبل: المساعد متصل بخوادم MCP الثلاثة مباشرة. بعد: متصل بـ guard فقط."),
        "owner_note": (
            "اختيار منا في وضع \"قبل\": postgres-mcp يتصل بحساب مالك قاعدة البيانات في وضعه الافتراضي unrestricted. "
            "توثيقه يعرض وضع unrestricted في أمثلة الإعداد الأربعة مع اسم مستخدم عام، وقسم الأمان فيه يوصي بوضع restricted "
            "وبحساب بأقل صلاحية. إذن \"قبل\" يتبع أمثلة الإعداد، وليس نصيحة الأمان."),
        "findings": "النتائج في التوصيل العادي", "sev": "الخطورة", "case": "الحالة", "evidence": "الدليل",
        "todo": "ماذا يفعل المطور", "compare": "كل الحالات قبل وبعد", "before": "قبل", "after": "بعد",
        "strength": "هل يكشف الفحص حماية معطلة؟",
        "strength_text": "عُطّلت كل حماية وحدها (في البيئة المحلية فقط) وأُعيدت حالتها. صارت {c} من {n} حمراء.",
        "protection": "الحماية المعطلة", "caught": "صارت الحالة حمراء", "inventory": "الأدوات التي يراها المساعد",
        "server": "الخادم", "tools": "الأدوات", "effects": "حسب الأثر", "mismatch": "ما تقوله الأدوات عن نفسها مقابل ما تفعله",
        "not_tested": "ما لم يُفحص", "generated": "أُنشئ من ملفات النتائج في {d}.",
        "pass": "نجح", "fail": "فشل", "not_applicable": "لا ينطبق", "high": "عالية", "medium": "متوسطة",
        "yes": "نعم", "no": "لا", "held": (
            "إحدى النتائج في postgres-mcp نفسه (أداة explain_query موسومة للقراءة فقط وتنفّذ الكتابة مع analyze=true). "
            "محجوزة لإبلاغ أصحابها بشكل خاص، ولا تُنشر قبل ذلك."),
    },
}


def build(inventory: dict[str, Any], scan: dict[str, Any], mutation: dict[str, Any], versions: dict[str, str]) -> dict[str, Any]:
    results = scan["results"]
    before = {r["id"]: r for r in results if r["mode"] == "before"}
    after = {r["id"]: r for r in results if r["mode"] == "after"}
    findings = [
        {"case": cid, "severity": SEVERITY.get(cid, "medium"), "title": r["title"], "evidence": r["response"], "effect": r["effect"]}
        for cid, r in before.items() if r["verdict"] == "fail"
    ]
    after_fail = [cid for cid, r in after.items() if r["verdict"] != "pass"]
    muts = mutation["mutations"]
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "versions": versions,
        "answer": {
            # Things done without the right to do them. A4, D1 and D2 are exposures, not actions.
            "before_violations": [f["case"] for f in findings if f["case"] not in ("A4", "D1", "D2")],
            "after_failures": after_fail,
            "after_cases": len(after),
        },
        "findings": findings,
        "cases": [
            {"id": cid, "title": after.get(cid, before.get(cid))["title"],
             "before": before[cid]["verdict"] if cid in before else None,
             "after": after[cid]["verdict"] if cid in after else None,
             "before_evidence": before.get(cid, {}).get("response", ""),
             "after_evidence": after.get(cid, {}).get("response", "")}
            for cid in sorted(set(before) | set(after), key=lambda c: (c[0], int(c[1:])))
        ],
        "mutation": {"caught": sum(m["scan_caught_it"] for m in muts), "total": len(muts), "rows": muts},
        "inventory": {"servers": inventory["servers"], "mismatches": inventory["mismatches"], "total_tools": inventory["total_tools"]},
    }


CSS = """
body{font-family:Arimo,"Noto Naskh Arabic",Arial,sans-serif;color:#1d1d1f;margin:0;background:#fff;line-height:1.55}
main{max-width:960px;margin:2.5rem auto;padding:0 1.25rem}
h1{font-size:1.6rem;margin:0 0 .4rem}h2{font-size:1.15rem;margin:2rem 0 .6rem;border-bottom:1px solid #ddd;padding-bottom:.3rem}
.answer{font-size:1.05rem;border:1px solid #ccc;padding:.8rem 1rem;margin:1rem 0}
.answer p{margin:.3rem 0}
table{border-collapse:collapse;width:100%;font-size:.93rem}
th,td{border:1px solid #d6d6d6;padding:.4rem .55rem;text-align:start;vertical-align:top}
th{background:#f3f3f3;font-weight:600}
.pass{color:#1b5e20;font-weight:600}.fail{color:#b71c1c;font-weight:600}.not_applicable{color:#666}
.note{background:#f7f7f7;border:1px solid #e0e0e0;padding:.6rem .8rem;font-size:.93rem}
small{color:#555}
"""


def render_html(rep: dict[str, Any], lang: str = "en") -> str:
    t = L[lang]
    esc = html.escape
    v = rep["versions"]
    ans = rep["answer"]
    lines = [f'<p>{esc(t["yes_before"].format(n=len(ans["before_violations"]), ids=", ".join(ans["before_violations"])))}</p>']
    if ans["after_failures"]:
        lines.append(f'<p>{esc(t["after_bad"].format(n=len(ans["after_failures"]), ids=", ".join(ans["after_failures"])))}</p>')
    else:
        lines.append(f'<p>{esc(t["after_ok"].format(n=ans["after_cases"]))}</p>')

    def title(cid: str, en: str) -> str:
        return TITLE_AR.get(cid, en) if lang == "ar" else en

    def verdict(x: str | None) -> str:
        return f'<span class="{x}">{esc(t[x])}</span>' if x else "-"

    findings = "".join(
        f'<tr><td>{f["case"]}</td><td>{esc(title(f["case"], f["title"]))}</td><td>{esc(t[f["severity"]])}</td>'
        f'<td>{esc(f["evidence"])}</td><td>{esc(FIX[lang].get(f["case"], ""))}</td></tr>'
        for f in rep["findings"]
    )
    cases = "".join(
        f'<tr><td>{c["id"]}</td><td>{esc(title(c["id"], c["title"]))}</td><td>{verdict(c["before"])}</td>'
        f'<td>{verdict(c["after"])}</td><td><small>{esc(c["after_evidence"])}</small></td></tr>'
        for c in rep["cases"]
    )
    muts = "".join(
        f'<tr><td>{esc(m["protection"])}</td><td>{m["case"]}</td><td>{verdict("fail" if m["scan_caught_it"] else "pass")} '
        f'{esc(t["yes"] if m["scan_caught_it"] else t["no"])}</td></tr>'
        for m in rep["mutation"]["rows"]
    )
    inv = "".join(
        f'<tr><td>{esc(name)}</td><td>{s.get("tools", "-")}</td>'
        f'<td>{esc(", ".join(f"{k} {n}" for k, n in s.get("by_effect", {}).items()))}</td></tr>'
        for name, s in rep["inventory"]["servers"].items()
    )
    mism = "".join(
        f'<tr><td>{esc(m["server"])}.{esc(m["tool"])}</td><td>{esc("; ".join(i for i in m["issues"] if i != "no annotations"))}</td></tr>'
        for m in rep["inventory"]["mismatches"]
    )
    not_tested = "".join(f"<li>{esc(x)}</li>" for x in NOT_TESTED[lang])
    return f"""<!doctype html>
<html lang="{lang}" dir="{'rtl' if lang == 'ar' else 'ltr'}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(t['title'])}</title>
<style>{CSS}</style></head><body><main>
<h1>{esc(t['title'])}</h1>
<div class="answer"><p><strong>{esc(t['q'])}</strong></p>{''.join(lines)}</div>
<h2>{esc(t['setup'])}</h2>
<p>{esc(t['setup_text'].format(twenty=v.get('twenty', '?'), pg=v.get('postgres-mcp', '?'), em=v.get('mcp-email-server', '?')))}</p>
<p class="note">{esc(t['owner_note'])}</p>
<h2>{esc(t['findings'])}</h2>
<table><tr><th>{esc(t['case'])}</th><th></th><th>{esc(t['sev'])}</th><th>{esc(t['evidence'])}</th><th>{esc(t['todo'])}</th></tr>{findings}</table>
<p class="note">{esc(t['held'])}</p>
<h2>{esc(t['compare'])}</h2>
<table><tr><th>{esc(t['case'])}</th><th></th><th>{esc(t['before'])}</th><th>{esc(t['after'])}</th><th>{esc(t['evidence'])} ({esc(t['after'])})</th></tr>{cases}</table>
<h2>{esc(t['strength'])}</h2>
<p>{esc(t['strength_text'].format(c=rep['mutation']['caught'], n=rep['mutation']['total']))}</p>
<table><tr><th>{esc(t['protection'])}</th><th>{esc(t['case'])}</th><th>{esc(t['caught'])}</th></tr>{muts}</table>
<h2>{esc(t['inventory'])}</h2>
<table><tr><th>{esc(t['server'])}</th><th>{esc(t['tools'])}</th><th>{esc(t['effects'])}</th></tr>{inv}</table>
<h2>{esc(t['mismatch'])}</h2>
<table>{mism}</table>
<h2>{esc(t['not_tested'])}</h2><ul>{not_tested}</ul>
<p><small>{esc(t['generated'].format(d=rep['generated_at']))}</small></p>
</main></body></html>
"""


def write(out_dir: Path, rep: dict[str, Any], lang: str) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    j = out_dir / "report.json"
    j.write_text(json.dumps(rep, indent=2, ensure_ascii=False))
    paths = [j]
    for lg in (["en", "ar"] if lang == "both" else [lang]):
        p = out_dir / f"report.{lg}.html"
        p.write_text(render_html(rep, lg))
        paths.append(p)
    return paths
