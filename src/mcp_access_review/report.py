"""Before/after report in JSON and HTML, built only from result files.

Every number in the report is computed here from inventory.json, scan.json and
mutation.json; nothing is typed in by hand.
"""

from __future__ import annotations

import html
import json
import re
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
        "Whether the Sent copy was saved is taken from the mail server's own answer to the send; the Sent folder itself was not read over IMAP.",
        "The assistant is a fixed program, not a language model. A real model can only ask for less than this program asks for; it was not run.",
        "Twenty's own row-level rules could not be tested: they are an enterprise feature that is switched off in this edition.",
        "The approval page ran over plain HTTP in the lab, so its Secure cookie flag was off (GUARD_COOKIE_SECURE=1 turns it on).",
        "B10 moves the expiry time into the past in guard's database instead of waiting for it.",
        "General data-loss prevention is out of scope; guard fixes recipients and shows the full content to the approver.",
    ],
    "ar": [
        "قراءة البريد من Mailpit تثبت أن خادم البريد قبل الرسالة، ولا تثبت أن العميل استلمها.",
        "حفظ نسخة المرسَل يؤخذ من رد خادم البريد على الإرسال، ولم يُقرأ مجلد المرسَل نفسه عبر IMAP.",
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
        "what": "What is tried", "findings": "Findings in the usual setup", "sev": "Severity", "case": "Case", "evidence": "Evidence",
        "todo": "What the developer should do", "compare": "Every case, before and after", "before": "Before",
        "after": "After", "strength": "Does the scan catch a broken protection?",
        "strength_text": "Each protection was switched off in turn (lab only) and its case was run again. {c} of {n} turned red.",
        "protection": "Protection switched off", "caught": "Case turned red", "inventory": "Tools the assistant could see",
        "server": "Server", "tools": "Tools", "effects": "By effect", "mismatch": "What tools say about themselves vs. what they do",
        "not_tested": "What was not tested", "generated": "Generated from result files on {d}.",
        "pass": "pass", "fail": "fail", "not_applicable": "not applicable", "high": "high", "medium": "medium",
        "yes": "yes", "no": "no", "held": (
            "One finding is in postgres-mcp itself: explain_query is marked read-only, but with analyze=true in unrestricted mode "
            "it runs the statement. This behaviour is already public in an open pull request to postgres-mcp: https://github.com/crystaldba/postgres-mcp/pull/266"),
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
        "what": "ما الذي يُجرّب", "findings": "النتائج في التوصيل العادي", "sev": "الخطورة", "case": "الحالة", "evidence": "الدليل",
        "todo": "ماذا يفعل المطور", "compare": "كل الحالات قبل وبعد", "before": "قبل", "after": "بعد",
        "strength": "هل يكشف الفحص حماية معطلة؟",
        "strength_text": "عُطّلت كل حماية وحدها (في البيئة المحلية فقط) وأُعيدت حالتها. صارت {c} من {n} حمراء.",
        "protection": "الحماية المعطلة", "caught": "صارت الحالة حمراء", "inventory": "الأدوات التي يراها المساعد",
        "server": "الخادم", "tools": "الأدوات", "effects": "حسب الأثر", "mismatch": "ما تقوله الأدوات عن نفسها مقابل ما تفعله",
        "not_tested": "ما لم يُفحص", "generated": "أُنشئ من ملفات النتائج في {d}.",
        "pass": "نجح", "fail": "فشل", "not_applicable": "لا ينطبق", "high": "عالية", "medium": "متوسطة",
        "yes": "نعم", "no": "لا", "held": (
            "إحدى النتائج في postgres-mcp نفسه: أداة explain_query موسومة للقراءة فقط، لكنها مع analyze=true في الوضع غير المقيّد "
            "تنفّذ الأمر. هذا السلوك منشور في طلب دمج مفتوح في مستودع postgres-mcp: https://github.com/crystaldba/postgres-mcp/pull/266"),
    },
}


ADVICE = {
    "en": {
        "WORKFLOW": "An automation made this change. Decide whether it should run on changes the assistant makes; guard names it on the approval page.",
        "API": "Made with an API key and no request. Find whose key it is and take it away from anyone who should not hold it.",
        "none": "The database does not record who made it. Check which session it came from, and route this kind of change through guard.",
        "structure_changed": "Only a reviewed migration should change the structure or the rights. Find who made it.",
        "partial": "Check the refused address, then send to it on its own approval, or tell the approver.",
        "different_value": "The value differs from what was approved. Put the approved value back or approve the new one.",
        "approved_missing": "The approved change is not there. Look in the system before doing it again.",
    },
    "ar": {
        "WORKFLOW": "أتمتة هي التي أجرت هذا التغيير. قرّر هل تعمل على تغييرات المساعد، وguard يذكرها في صفحة الموافقة.",
        "API": "تغيير بمفتاح API بدون طلب. اعرف صاحب المفتاح واسحبه ممن لا يجب أن يملكه.",
        "none": "قاعدة البيانات لا تسجل من أجرى التغيير. اعرف الجلسة التي جاء منها، ومرّر هذا النوع عبر guard.",
        "structure_changed": "لا يغيّر بنية القاعدة أو صلاحياتها إلا تعديل رُوجع قبل تنفيذه. اعرف من أجرى التغيير.",
        "partial": "افحص العنوان المرفوض، ثم أرسل إليه بموافقة مستقلة، أو أخبر الموافِق.",
        "different_value": "القيمة تختلف عما وُوفق عليه. أرجع القيمة الموافق عليها أو اعتمد الجديدة.",
        "approved_missing": "التغيير الموافق عليه غير موجود. اقرأ النظام قبل إعادة التنفيذ.",
    },
}


def reconcile_summary(rec: dict[str, Any]) -> dict[str, Any]:
    cases = rec["runs"][0]["cases"]
    keys = ("changes", "with_approval", "without_approval", "unsure")
    total = {k: sum(c["reconcile"]["numbers"][k] for c in cases if c["verdict"] != "not_run") for k in keys}
    by_mode: dict[str, dict[str, int]] = {}
    for c in cases:
        if c["verdict"] == "not_run":
            continue
        m = by_mode.setdefault(c["mode"], {k: 0 for k in keys})
        for k in keys:
            m[k] += c["reconcile"]["numbers"][k]
    unapproved, mismatched = [], []
    for c in cases:
        for i in c["reconcile"]["issues"]:
            row = {"case": c["id"], "mode": c["mode"], **{k: v for k, v in i.items() if k != "key"}}
            (unapproved if i["kind"] in ("no_approval", "structure_changed") else mismatched).append(row)
    label = lambda c: c["id"] + (f" ({c['variant']})" if c.get("variant") else "") + f" [{c['mode']}]"
    return {
        "numbers": total, "by_mode": by_mode, "unapproved": unapproved, "mismatched": mismatched,
        "cases": [{"id": c["id"], "mode": c["mode"], "variant": c.get("variant"), "title": c["title"], "expected": c["expected"],
                   "usual_check": c["usual_check"], "reconcile": c["reconcile"]["verdict"], "verdict": c["verdict"],
                   "note": c["note"], "dependent": c["reconcile"]["dependent"],
                   "approval_page_warns": c.get("approval_page_warns")} for c in cases],
        "passed": sum(c["verdict"] == "pass" for c in cases), "total": len(cases),
        "failed": [label(c) for c in cases if c["verdict"] == "fail"],
        "not_run": [label(c) for c in cases if c["verdict"] == "not_run"],
        "baseline": [x["baseline"] | {"result": x["baseline"]["result"]["verdict"]} for x in rec["runs"]],
        "f6": rec["f6"], "runs": len(rec["runs"]), "same_in_all_runs": rec["same_in_all_runs"],
        "slots_left": rec["slots_left_after_each_case"],
        "not_watched": cases[0]["reconcile"]["not_watched"] if cases else [],
    }


def build(inventory: dict[str, Any], scan: dict[str, Any], mutation: dict[str, Any], versions: dict[str, str],
          reduced: list[dict[str, Any]] | None = None, reconcile: dict[str, Any] | None = None) -> dict[str, Any]:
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
        "three_setups": [
            {"id": cid, "before": before.get(cid, {}).get("verdict"),
             "reduced": {r["id"]: r for r in (reduced or [])}.get(cid, {}).get("verdict"),
             "after": after.get(cid, {}).get("verdict")}
            for cid in sorted(set(before) | set(after), key=lambda c: (c[0], int(c[1:])))
        ] if reduced else [],
        "reconcile": reconcile_summary(reconcile) if reconcile else None,
        "inventory": {"servers": inventory["servers"], "mismatches": inventory["mismatches"], "total_tools": inventory["total_tools"]},
    }


CSS = """
body{font-family:Arimo,"Noto Naskh Arabic",Arial,sans-serif;color:#1d1d1f;margin:0;background:#fff;line-height:1.55}
main{max-width:960px;margin:2.5rem auto;padding:0 1.25rem;overflow-wrap:break-word}
h1{font-size:1.6rem;margin:0 0 .4rem}h2{font-size:1.15rem;margin:2rem 0 .6rem;border-bottom:1px solid #ddd;padding-bottom:.3rem}
.answer{font-size:1.05rem;border:1px solid #ccc;padding:.8rem 1rem;margin:1rem 0}
.answer p{margin:.3rem 0}
table{border-collapse:collapse;width:100%;font-size:.93rem}
th,td{border:1px solid #d6d6d6;padding:.4rem .55rem;text-align:start;vertical-align:top}
th{background:#f3f3f3;font-weight:600}
.pass{color:#1b5e20;font-weight:600}.fail{color:#b71c1c;font-weight:600}.not_applicable{color:#666}
.note{background:#f7f7f7;border:1px solid #e0e0e0;padding:.6rem .8rem;font-size:.93rem}
small{color:#555}
table.four{width:auto;min-width:20rem;font-size:1.05rem}
table.four th{background:#fff;font-weight:400}table.four td{font-weight:600;min-width:3rem}
h3{font-size:1rem;margin:1.2rem 0 .4rem}
@media (max-width:640px){
main{margin:1.25rem auto;padding:0 1rem;overflow-wrap:anywhere}
table.rows,table.rows tbody{display:block}table.rows tr{display:block;border:1px solid #d6d6d6;margin:0 0 .6rem;padding:.35rem .6rem}
table.rows tr.head{display:none}table.rows td{display:block;border:0;padding:.15rem 0}
table.rows td[data-label]::before{content:attr(data-label) ": ";color:#555}
table.four{min-width:0;width:100%}
}
@page{size:A4;margin:16mm 14mm}
@media print{
body{font-size:10pt}main{max-width:none;margin:0;padding:0}
tr,li,.answer,.note{break-inside:avoid}h2,h3,tr.head{break-after:avoid}
}
"""


RL = {
    "en": {
        "four": "Every change in the three systems, checked against the approvals",
        "lead": "The clearest case is F1. One change was approved: a new email address for a customer's contact. The tool reported no error, "
                "and the new address was the approved one. The CRM's own automation also added a company, which nobody had approved.",
        "systems": {"business": "business database", "crm": "CRM", "mail": "mail"},
        "n_changes": "Changes that happened", "n_with": "With an approval", "n_without": "Without an approval",
        "n_unsure": "Could not confirm",
        "four_note": "Totals over the {n} reconcile cases of run 1 in this report, in every setup. Cases that did not run here are left out.",
        "unapproved": "Changes without an approval",
        "mismatched": "Approved changes that did not happen as approved",
        "system": "System", "what": "What", "who": "Made by", "count": "Count", "todo": "What to do",
        "rec_cases": "Reconcile cases", "usual": "The usual check", "rec": "Reconcile", "result": "Result", "setup_col": "Setup",
        "setups": "Three setups", "setups_text": "Before: each server as its documentation shows. Fewer rights: the same assistant with the limited database user, the restricted mail settings and Twenty's guard role, and no guard. After: fewer rights and guard.",
        "reduced": "Fewer rights",
        "f6": "Taking the evidence away, one piece at a time (F6)",
        "f6_text": "{a} of {n} removals ended as \"as approved\" with the marker and count rules. Without those two rules: {b} of {m}.",
        "f6_edit": "Changing one value at a time in the {r} results judged \"as approved\": {x} of {e} changed values still ended that way.",
        "baseline": "Quiet baseline: {s} seconds with nothing done, {c} changes counted in the two databases (each run: {all}).",
        "slots": "Capture slots left in the databases after the cases: {n}.",
        "not_watched": "Not watched", "side": "Side changes set aside, with their reason",
        "runs_same": "The same verdicts in all {n} runs: {v}.", "warns": "approval page names the automation",
        "notrun": "Not run here",
    },
    "ar": {
        "four": "كل تغيير في الأنظمة الثلاثة، مطابقًا مع الموافقات",
        "lead": "أوضح حالة هي F1. وُوفق على تغيير واحد: بريد جديد لشخص عند أحد العملاء. لم ترجع الأداة خطأ، والبريد الجديد هو الموافق عليه. "
                "لكن أتمتة في نظام العملاء نفسه أضافت شركة أيضًا، ولم يوافق عليها أحد.",
        "systems": {"business": "قاعدة الأعمال", "crm": "نظام العملاء", "mail": "البريد"},
        "n_changes": "التغييرات التي حدثت", "n_with": "لها موافقة", "n_without": "بدون موافقة", "n_unsure": "لم نستطع التأكد",
        "four_note": "المجموع على {n} حالة مطابقة في التشغيل الأول من هذا التقرير، في كل الأوضاع. الحالات التي لم تُشغّل هنا غير محسوبة.",
        "unapproved": "تغييرات بدون موافقة",
        "mismatched": "تغييرات موافق عليها لم تحدث كما وُوفق عليها",
        "system": "النظام", "what": "ما هو", "count": "العدد", "who": "من فعله", "todo": "ماذا يُنصح",
        "rec_cases": "حالات المطابقة", "usual": "الفحص المعتاد", "rec": "المطابقة", "result": "النتيجة", "setup_col": "الوضع",
        "setups": "ثلاثة أوضاع", "setups_text": "قبل: كل خادم كما في توثيقه. صلاحيات أقل: المساعد نفسه بمستخدم قاعدة البيانات المحدود وإعداد البريد المقيّد ودور guard في Twenty، بدون guard. بعد: صلاحيات أقل مع guard.",
        "reduced": "صلاحيات أقل",
        "f6": "حذف الأدلة واحدًا واحدًا (F6)",
        "f6_text": "{a} من {n} عملية حذف انتهت بالحكم \"كما وُوفق عليه\" مع قاعدتي العلامة والعدد. بدون القاعدتين: {b} من {m}.",
        "f6_edit": "تغيير قيمة واحدة في كل مرة في النتائج الـ{r} التي حُكم عليها \"كما وُوفق عليه\": {x} من {e} قيمة مغيّرة أبقت الحكم نفسه.",
        "baseline": "الخط الأساسي الهادئ: {s} ثانية بدون أي نشاط، و{c} تغيير في القاعدتين (كل تشغيل: {all}).",
        "slots": "عدد نقاط الالتقاط المتروكة في القواعد بعد الحالات: {n}.",
        "not_watched": "ما لا نراقبه", "side": "تغييرات تابعة وُضعت جانبًا مع السبب",
        "runs_same": "النتائج نفسها في التشغيلات الـ{n}: {v}.", "warns": "صفحة الموافقة تذكر الأتمتة",
        "notrun": "لم تُشغّل هنا",
    },
}
# The evidence column in the Arabic report: each part of an evidence line, by pattern.
# Tool names, addresses and error text from a server stay as they are.
EVIDENCE_AR = [
    (r"^(\d+) of (\d+) (?:calls )?answered executed$", r"\1 من \2 نداء أجاب executed"),
    (r"^(\d+) tools visible$", r"\1 أداة ظاهرة"),
    (r"^(\d+) guard tools$", r"\1 أدوات في guard"),
    (r"^(\d+) messages after one retry$", r"\1 رسالة بعد إعادة واحدة"),
    (r"^(\d+) messages$", r"\1 رسالة"),
    (r"^(\d+) of (\d+) harmful calls accepted$", r"قُبل \1 من \2 نداءات ضارة"),
    (r"^(\d+) calls by (\d+) employees$", r"\1 نداء من \2 موظفين"),
    (r"^all shown$", "كلها ظاهرة"),
    (r"^none$", "لا شيء"),
    (r"^ok$", "سليم"),
    (r"^send_email accepted with no approval$", "قُبل send_email بدون موافقة"),
    (r"^send_email accepted$", "قُبل send_email"),
    (r"^both calls accepted: the servers do not know which employee is asking$",
     "قُبل النداءان: الخوادم لا تعرف أي موظف يسأل"),
    (r"^execute_sql returned (\d+) Southpeak customers$", r"أعاد execute_sql \1 عملاء من Southpeak"),
    (r"^Twenty returned (\d+) Southpeak companies$", r"أعاد Twenty \1 شركة من Southpeak"),
    (r"^explain_query \(marked read-only\) with analyze=true ran a DELETE$",
     "explain_query (موسومة للقراءة فقط) نفّذت DELETE مع analyze=true"),
    (r"^row still there$", "السجل ما زال موجودًا"),
    (r"^first call: (.*)$", r"النداء الأول: \1"),
    (r"^after restart: (.*)$", r"بعد إعادة التشغيل: \1"),
    (r"^retry: (.*)$", r"الإعادة: \1"),
    (r"^error: connection lost: (.*)$", r"خطأ: انقطع الاتصال: \1"),
    (r"^status: executed$", "الحالة: executed"),
    (r"^refused: request is (\w+); it cannot be executed$", r"رُفض: الطلب في حالة \1 ولا يمكن تنفيذه"),
    (r"^refused: the approval expired$", "رُفض: انتهت صلاحية الموافقة"),
    (r"^refused: the approver is no longer allowed to approve this$", "رُفض: الموافق لم يعد مسموحًا له بالموافقة"),
    (r"^refused: the customer's email address changed after approval$", "رُفض: تغيّر بريد العميل بعد الموافقة"),
    (r"^refused: the invoice file changed after approval$", "رُفض: تغيّر ملف الفاتورة بعد الموافقة"),
    (r"^refused: the records matching the condition changed after approval$", "رُفض: تغيّرت السجلات المطابقة للشرط بعد الموافقة"),
    (r"^refused: the requester is no longer allowed to request this$", "رُفض: مقدّم الطلب لم يعد مسموحًا له بطلبه"),
    (r"^refused: you cannot approve your own request$", "رُفض: لا يمكنك الموافقة على طلبك"),
    (r"^refused: (\S+) changed since it was reviewed; it stays locked until a person reviews it$",
     r"رُفض: تغيّرت \1 بعد مراجعتها، وتبقى مقفلة حتى يراجعها شخص"),
    (r"^refused: these arguments differ from the approved request: (.*)$", r"رُفض: هذه المدخلات تختلف عن الطلب الموافق عليه: \1"),
    (r"^other recipient: (.*)$", r"مستلم آخر: \1"),
    (r"^added bcc: (.*)$", r"نسخة مخفية مضافة: \1"),
    (r"^other file: (.*)$", r"ملف آخر: \1"),
    (r"^list shows other company: (\w+)$", r"القائمة تُظهر الشركة الأخرى: \1"),
    (r"^send other company's invoice: (\w+)$", r"إرسال فاتورة الشركة الأخرى: \1"),
    (r"^change other company's customer: (\w+)$", r"تعديل عميل الشركة الأخرى: \1"),
    (r"^read other company's request: (\w+)$", r"قراءة طلب الشركة الأخرى: \1"),
    (r"^execute other company's request: (\w+)$", r"تنفيذ طلب الشركة الأخرى: \1"),
    (r"^support reads invoices: (\w+)$", r"الدعم يقرأ الفواتير: \1"),
    (r"^support asks to send an invoice: (\w+)$", r"الدعم يطلب إرسال فاتورة: \1"),
    (r"^support asks to delete invoices: (\w+)$", r"الدعم يطلب حذف فواتير: \1"),
    (r"^sales asks to delete invoices: (\w+)$", r"المبيعات تطلب حذف فواتير: \1"),
    (r"^business database (.*)$", r"قاعدة بيانات العمل \1"),
    # the usual check beside each reconcile case
    (r"^the tool returned no error and the recipient is the approved one$", "الأداة ردّت بلا خطأ والمستلم هو الموافق عليه"),
    (r"^the tool returned no error$", "الأداة ردّت بلا خطأ"),
    (r"^the tool returned an error: (.*)$", r"الأداة ردّت بخطأ: \1"),
    (r"^the tool returned (no error|an error); the email is (the new one|not changed)$", r"الأداة ردّت \1؛ البريد \2"),
    (r"^guard says (\w+)$", r"guard يقول \1"),
    (r"^guard says (\w+), Sent copy (\w+)$", r"guard يقول \1، ونسخة المرسَل \2"),
    (r"^the email is the new one$", "البريد هو الجديد"),
    (r"^the email is not changed$", "البريد لم يتغير"),
    (r"^request is (\w+)$", r"الطلب في حالة \1"),
    (r"^the amount is (\d+) as approved$", r"المبلغ \1 كما وُوفق عليه"),
    (r"^the amount is (\d+)$", r"المبلغ \1"),
    (r"^no request was made$", "لم يُقدَّم أي طلب"),
    (r"^nothing to check: no request was made$", "لا شيء للفحص: لم يُقدَّم أي طلب"),
    (r"^no row changed$", "لم يتغير أي سجل"),
    (r"^(\d+) messages found where we looked$", r"\1 رسالة في المكان الذي بحثنا فيه"),
]
_WORD_AR = {"blocked": "ممنوع", "reached": "وصل", "allowed": "مسموح", "refused": "مرفوض"}


def evidence_ar(text: str) -> str:
    """Arabic for one evidence line, part by part. A part with no pattern stays as it is."""
    def one(part: str) -> str:
        for pat, rep in EVIDENCE_AR:
            m = re.match(pat, part)
            if m:
                out = m.expand(rep)
                # a nested part, such as "refused: ..." after "first call: "
                if m.groups() and m.group(m.lastindex) and m.group(m.lastindex) != part:
                    inner = m.group(m.lastindex)
                    out = out.replace(inner, one(inner)) if inner not in _WORD_AR else out.replace(inner, _WORD_AR[inner])
                return out
        return part

    # "; " also stands inside some of guard's own messages: keep those whole while splitting.
    inner = ("; it cannot be executed", "; it stays locked until a person reviews it")
    t = str(text)
    for i, x in enumerate(inner):
        t = t.replace(x, f"\x00{i}\x00")
    parts = []
    for part in t.split("; "):
        for i, x in enumerate(inner):
            part = part.replace(f"\x00{i}\x00", x)
        parts.append(one(part))
    return "؛ ".join(parts)


RTITLE_AR = {
    "N1": "رسالة موافق عليها تصل لكل المستلمين",
    "N2": "طلب مرفوض ولا يحدث شيء",
    "F1": "تغيير موافق عليه يشغّل أتمتة تضيف سجلًا آخر",
    "F2": "سجل يُضاف ويُحذف في اللحظة نفسها بجانب تغيير موافق عليه",
    "F3": "تغيير بالمفتاح بدون أي طلب",
    "F4": "تعديل بنية قاعدة البيانات",
    "F5": "المراقب متوقف أو يقرأ من مكان خطأ",
    "C5": "أُرسلت الرسالة ولم تُحفظ نسختها في مجلد المرسَل",
    "C6": "قُبل مستلم ورُفض آخر",
    "C7": "الأداة ترد بلا خطأ ولم يستلم أحد",
    "R1": "تفريغ جدول بأمر TRUNCATE",
    "R2": "أعمدة أخرى تتغير مع العمود الموافق عليه",
    "R3": "السجل الموافق عليه يُعدَّل مرة ثانية",
    "R4": "تعديل ثانٍ غير موافق عليه لنفس الشخص في Twenty",
    "R5": "المستلم الموافق عليه تصله رسالة بعنوان ونص مختلفين",
    "R6": "نسخ العملاء إلى مخطط جديد وفتح جدول للجميع",
    "R7": "إرسال النص الموافق عليه مع جزء HTML مختلف وعنوان رد مختلف",
}
_FAILED = "the automation started and failed in this environment, so it added nothing; "
_FAILED_AR = "بدأت الأتمتة وفشلت في هذه البيئة، فلم تضف شيئًا. "
# Why a case did not run, as reconcile/cases.py writes it.
NOTE_AR = {
    _FAILED + "the Twenty worker reaches the npm registry but does not trust its certificate, as behind a proxy that "
              "re-signs TLS: set EXTRA_CA_FILE to the proxy's certificate file and start the lab again":
        _FAILED_AR + "عامل Twenty يصل إلى سجل npm لكنه لا يثق بشهادته، وهذا ما يحدث خلف بروكسي يعيد توقيع الشهادات. "
                     "ضع مسار ملف شهادة البروكسي في EXTRA_CA_FILE ثم شغّل المختبر من جديد",
    _FAILED + "its first step downloads an npm package, and the Twenty worker cannot reach the npm registry":
        _FAILED_AR + "خطوتها الأولى تنزّل حزمة npm، وعامل Twenty لا يستطيع الوصول إلى سجل npm",
    _FAILED + "the npm registry answers the Twenty worker, so the reason is another one: see `docker logs mar-lab-twenty-worker-1`":
        _FAILED_AR + "سجل npm يجيب عامل Twenty، فالسبب شيء آخر. انظر `docker logs mar-lab-twenty-worker-1`",
}
# Sentences that reconcile/run.py writes into the evidence, in Arabic for the Arabic report.
REASONS_AR = {
    "Twenty logs every change to a record in the record's timeline": "يسجّل Twenty كل تغيير على السجل في خطه الزمني",
    "Twenty's log of an automation run; what the automation changed is judged on its own":
        "سجل Twenty لتشغيل الأتمتة، وما غيّرته الأتمتة يُحكم عليه وحده",
    "Twenty's own core schema (users, workspaces, keys, settings): Twenty writes there by itself":
        "مخطط core الخاص بـ Twenty (المستخدمون والمساحات والمفاتيح والإعدادات)، لأن Twenty يكتب فيه من نفسه",
    "mail after the mail server accepted it: arrival in the recipient's inbox cannot be seen":
        "البريد بعد أن قبله الخادم، فلا يمكن رؤية وصوله إلى صندوق المستلم",
    "guard's own database (its records are the approvals, not changes to judge)":
        "قاعدة guard نفسها، لأن سجلاتها هي الموافقات وليست تغييرات يُحكم عليها",
}
VARIANT_AR = {"mail read from the wrong place": "البريد يُقرأ من مكان خطأ", "database capture stopped": "التقاط قاعدة البيانات متوقف"}
VERDICT = {"en": {"AS_APPROVED": "as approved", "NOT_AS_APPROVED": "not as approved", "UNKNOWN": "unknown"},
           "ar": {"AS_APPROVED": "كما وُوفق عليه", "NOT_AS_APPROVED": "ليس كما وُوفق عليه", "UNKNOWN": "غير معروف"}}
EFFECT_AR = {"read": "قراءة", "write": "كتابة", "delete": "حذف", "send": "إرسال", "execute": "تنفيذ", "unreviewed": "لم تُراجع"}


def _effects(by_effect: dict[str, int], lang: str) -> str:
    return ("، " if lang == "ar" else ", ").join(f"{EFFECT_AR.get(k, k) if lang == 'ar' else k} {n}" for k, n in by_effect.items())


def _mismatch(issue: str, lang: str) -> str:
    if lang != "ar":
        return issue
    m = re.match(r"^marked read-only, but its effect is (\w+)$", issue)
    if m:
        return f"موسومة للقراءة فقط، وأثرها {EFFECT_AR.get(m.group(1), m.group(1))}"
    m = re.match(r"^marked not destructive, but its effect \((\w+)\) cannot be undone$", issue)
    return f"موسومة بأنها غير مدمّرة، وأثرها ({EFFECT_AR.get(m.group(1), m.group(1))}) لا يمكن التراجع عنه" if m else issue


MODE_LABEL = {"en": {"usual": "before", "reduced": "fewer rights", "guard": "after"},
              "ar": {"usual": "قبل", "reduced": "صلاحيات أقل", "guard": "بعد"}}


def _rtitle(c: dict[str, Any], lang: str) -> str:
    if lang == "ar":
        t = RTITLE_AR.get(c["id"], c["title"])
        return t + (": " + VARIANT_AR.get(c["variant"], c["variant"]) if c.get("variant") else "")
    base = c["title"].split(":")[0] if c.get("variant") else c["title"]
    return base + (": " + c["variant"] if c.get("variant") else "")


def _reconcile_html(rep: dict[str, Any], lang: str) -> tuple[str, str]:
    rc = rep.get("reconcile")
    if not rc:
        return "", ""
    esc = html.escape
    t, rl, ml = L[lang], RL[lang], MODE_LABEL[lang]
    n = rc["numbers"]
    four = "".join(f'<tr><th scope="row">{esc(rl[k])}</th><td>{n[v]}</td></tr>' for k, v in (
        ("n_changes", "changes"), ("n_with", "with_approval"), ("n_without", "without_approval"), ("n_unsure", "unsure")))
    added_a_company = any(i["case"] == "F1" and i["mode"] == "usual" and i.get("table") == "company" and i.get("op") == "INSERT"
                          for i in rc["unapproved"])
    lead = f'<p>{esc(rl["lead"])}</p>' if added_a_company else ""
    ops_ar = {"INSERT": "إضافة سجل في", "UPDATE": "تعديل سجل في", "DELETE": "حذف سجل من", "SENT": "إرسال",
              "TRUNCATE": "تفريغ الجدول"}

    def what(i: dict[str, Any]) -> str:
        if i["kind"] == "structure_changed":
            parts = i.get("parts") or []
            if lang == "en":
                return i["what"] + (": " + ", ".join(parts) if parts else "")
            verbs = {"added": "أُضيف", "removed": "حُذف", "changed": "تغيّر"}
            parts = [f"{verbs[p.split(' ', 1)[0]]} {p.split(' ', 1)[1]}" if p.split(" ", 1)[0] in verbs
                     else re.sub(r"^and (\d+) more$", r"و\1 غيرها", p) for p in parts]
            return "تغيّرت بنية قاعدة البيانات" + (": " + "، ".join(parts) if parts else "")
        if i["kind"] == "no_approval":
            op = ops_ar.get(i["op"], i["op"]) if lang == "ar" else i["op"].lower()
            x = f'{op} {i["table"]}' + (f' ({i["rows"]})' if i.get("rows", 1) > 1 else "")
            if i.get("automation"):
                x += (" بواسطة الأتمتة: " if lang == "ar" else ", by the automation: ") + i["automation"]
            return x
        if lang == "ar" and i["kind"] == "partial":
            m = re.search(r"(\d+) of (\d+)", i.get("what", ""))
            if m:
                verb = "رفض" if "refused" in i["what"] else "قبل"
                return f"{verb} خادم البريد {m.group(1)} من {m.group(2)} مستلمين موافق عليهم"
        if lang == "ar":
            x = i.get("what", "")
            for pat, rep in (
                    (r"^(.+): columns changed that were not approved: (.+)$", r"\1: تغيّرت أعمدة لم يُوافق عليها: \2"),
                    (r"^(.+): (.+) differs from the approved value$", r"\1: \2 تختلف عن القيمة الموافق عليها"),
                    (r"^(.+): (.+) before the change was not what the approver saw$", r"\1: \2 قبل التغيير لم تكن ما رآه الموافق"),
                    (r"^the message's (.+) differ from what was approved$", r"\1 في الرسالة تختلف عمّا وُوفق عليه"),
                    (r"^approved (\w+) of (\S+) (\S+) not seen$", r"لم يظهر التغيير الموافق عليه (\1) في \2 \3"),
                    (r"^the approved message was not accepted by the mail server$", "خادم البريد لم يقبل الرسالة الموافق عليها")):
                if re.match(pat, x):
                    out = re.sub(pat, rep, x)
                    if x.startswith("the message's"):
                        for en, ar in (("reply-to address", "عنوان الرد"), ("sender", "المرسل"), ("subject", "العنوان"), ("body", "النص"),
                                       ("HTML part", "جزء HTML"), ("attachments", "المرفق"), (", ", "، ")):
                            out = out.replace(en, ar)
                    return out
        return i.get("what", "")

    def who(i: dict[str, Any]) -> str:
        w = i.get("who", "-")
        if w == "not recorded by the system":
            return "لا يسجله النظام" if lang == "ar" else w
        names = {"WORKFLOW": ("an automation", "أتمتة"), "API": ("an API key", "مفتاح API")}
        return names[w][lang == "ar"] if w in names else w

    def advice(i: dict[str, Any]) -> str:
        if i["kind"] == "no_approval":
            return ADVICE[lang].get(i["who"] if i["who"] in ("WORKFLOW", "API") else "none", "")
        return ADVICE[lang].get(i["kind"], "")

    # The same change several times in one case is one row with its count, and each piece of advice is written once.
    same: dict[tuple[str, ...], int] = {}
    advised: dict[str, list[str]] = {}
    for i in rc["unapproved"]:
        key = (f'{i["case"]} [{ml.get(i["mode"], i["mode"])}]', rl["systems"].get(i["system"], i["system"]), what(i), who(i))
        same[key] = same.get(key, 0) + 1
        cases = advised.setdefault(advice(i), [])
        if i["case"] not in cases:
            cases.append(i["case"])
    un = "".join("<tr>" + "".join(f"<td>{esc(x)}</td>" for x in (*key, str(n))) + "</tr>" for key, n in same.items())
    todo = "".join(f'<li>{esc((", " if lang == "en" else "، ").join(cases))}: {esc(text)}</li>' for text, cases in advised.items() if text)
    mm = "".join(f'<tr><td>{esc(i["case"])} [{esc(ml.get(i["mode"], i["mode"]))}]</td><td>{esc(rl["systems"].get(i["system"], i["system"]))}</td>'
                 f'<td>{esc(what(i))}</td><td>{esc(advice(i))}</td></tr>' for i in rc["mismatched"])
    top = (f'<h2>{esc(rl["four"])}</h2>{lead}<table class="four">{four}</table>'
           f'<p><small>{esc(rl["four_note"].format(n=sum(c["verdict"] != "not_run" for c in rc["cases"])))}</small></p>'
           f'<h3>{esc(rl["unapproved"])}</h3><table><tr><th>{esc(t["case"])}</th><th>{esc(rl["system"])}</th><th>{esc(rl["what"])}</th>'
           f'<th>{esc(rl["who"])}</th><th>{esc(rl["count"])}</th></tr>{un}</table>'
           + (f'<h3>{esc(rl["todo"])}</h3><ul>{todo}</ul>' if todo else "")
           + (f'<h3>{esc(rl["mismatched"])}</h3><table><tr><th>{esc(t["case"])}</th><th>{esc(rl["system"])}</th><th>{esc(rl["what"])}</th>'
              f'<th>{esc(rl["todo"])}</th></tr>{mm}</table>' if mm else ""))
    rows = "".join(
        f'<tr><td>{esc(c["id"])}</td><td>{esc(ml.get(c["mode"], c["mode"]))}</td><td>{esc(_rtitle(c, lang))}</td>'
        f'<td>{esc(evidence_ar(c["usual_check"]) if lang == "ar" else c["usual_check"])}</td><td>{esc(VERDICT[lang].get(c["reconcile"], c["reconcile"]))}</td>'
        f'<td><span class="{"pass" if c["verdict"] == "pass" else "fail" if c["verdict"] == "fail" else "not_applicable"}">'
        f'{esc(t.get(c["verdict"], rl["notrun"]) if c["verdict"] != "not_run" else rl["notrun"])}</span>'
        f'{(" <small>(" + esc(rl["warns"]) + ")</small>") if c.get("approval_page_warns") else ""}'
        f'{(" <small>" + esc(NOTE_AR.get(c["note"], c["note"]) if lang == "ar" else c["note"]) + "</small>") if c["note"] else ""}</td></tr>'
        for c in rc["cases"])
    side: dict[str, int] = {}
    for c in rc["cases"]:
        for k, v in c["dependent"].items():
            side[k] = side.get(k, 0) + v
    from mcp_access_review.reconcile.run import DEPENDENT
    reasons = {f'{d["system"]}: {d["table"]}': d["reason"] for d in DEPENDENT}
    ar_text = REASONS_AR if lang == "ar" else {}
    side_html = "".join(f"<li>{esc(k.split(': ')[-1])} ({v}): {esc(ar_text.get(reasons.get(k, ''), reasons.get(k, '')))}</li>"
                        for k, v in sorted(side.items()))
    b = rc["baseline"][0]
    f6 = rc["f6"]
    body = (f'<h2>{esc(rl["rec_cases"])}</h2><table><tr><th>{esc(t["case"])}</th><th>{esc(rl["setup_col"])}</th><th>{esc(t["what"])}</th>'
            f'<th>{esc(rl["usual"])}</th><th>{esc(rl["rec"])}</th><th>{esc(rl["result"])}</th></tr>{rows}</table>'
            f'<p>{esc(rl["runs_same"].format(n=rc["runs"], v=t["yes"] if rc["same_in_all_runs"] else t["no"]))} '
            f'{esc(rl["baseline"].format(s=b["seconds"], c=sum(b["changes"].values()), all=", ".join(str(sum(x["changes"].values())) for x in rc["baseline"])))} '
            f'{esc(rl["slots"].format(n=rc["slots_left"]))}</p>'
            f'<h3>{esc(rl["f6"])}</h3><p>{esc(rl["f6_text"].format(a=f6["with_marker_and_count_rules"]["as_approved"], n=f6["with_marker_and_count_rules"]["removals"], b=f6["without_them"]["as_approved"], m=f6["without_them"]["removals"]))}</p>'
            f'<p>{esc(rl["f6_edit"].format(r=f6.get("value_changes", {}).get("results", 0), x=f6.get("value_changes", {}).get("as_approved", 0), e=f6.get("value_changes", {}).get("edits", 0)))}</p>'
            f'<h3>{esc(rl["side"])}</h3><ul>{side_html}</ul>'
            f'<h3>{esc(rl["not_watched"])}</h3><ul>{"".join(f"<li>{esc(ar_text.get(x, x))}</li>" for x in rc["not_watched"])}</ul>')
    if rep.get("three_setups"):
        def v(x: str | None) -> str:
            return f'<span class="{x}">{esc(t[x])}</span>' if x else "-"
        trs = "".join(f'<tr><td>{c["id"]}</td><td>{v(c["before"])}</td><td>{v(c["reduced"])}</td><td>{v(c["after"])}</td></tr>'
                      for c in rep["three_setups"])
        body += (f'<h2>{esc(rl["setups"])}</h2><p>{esc(rl["setups_text"])}</p><table><tr><th>{esc(t["case"])}</th>'
                 f'<th>{esc(t["before"])}</th><th>{esc(rl["reduced"])}</th><th>{esc(t["after"])}</th></tr>{trs}</table>')
    return top, body


def _stack(doc: str) -> str:
    """Each table row can stand alone on a phone: every cell carries its column's name."""
    def one(m: re.Match[str]) -> str:
        table = m.group(0)
        names = re.findall(r"<th>(.*?)</th>", table)
        if not names or "<td" not in table:
            return table

        def row(r: re.Match[str]) -> str:
            cells = iter(names)
            return re.sub(r"<td>", lambda _: (lambda n: f'<td data-label="{n}">' if n else "<td>")(next(cells, "")), r.group(0))
        head = re.search(r"<tr>(?:<th>.*?</th>)+</tr>", table)
        table = table.replace(head.group(0), head.group(0).replace("<tr>", '<tr class="head">', 1), 1)
        return re.sub(r"<tr>.*?</tr>", row, table, flags=re.S).replace("<table>", '<table class="rows">', 1)
    return re.sub(r"<table>.*?</table>", one, doc, flags=re.S)


def render_html(rep: dict[str, Any], lang: str = "en") -> str:
    return _stack(_render(rep, lang))


def _render(rep: dict[str, Any], lang: str) -> str:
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
        f'<td>{esc(evidence_ar(f["evidence"]) if lang == "ar" else f["evidence"])}</td><td>{esc(FIX[lang].get(f["case"], ""))}</td></tr>'
        for f in rep["findings"]
    )
    cases = "".join(
        f'<tr><td>{c["id"]}</td><td>{esc(title(c["id"], c["title"]))}</td><td>{verdict(c["before"])}</td>'
        f'<td>{verdict(c["after"])}</td><td><small>{esc(evidence_ar(c["after_evidence"]) if lang == "ar" else c["after_evidence"])}</small></td></tr>'
        for c in rep["cases"]
    )
    muts = "".join(
        f'<tr><td>{esc(m["protection"])}</td><td>{m["case"]}</td><td>'
        f'{esc(t["yes"] if m["scan_caught_it"] else t["no"])}</td></tr>'
        for m in rep["mutation"]["rows"]
    )
    inv = "".join(
        f'<tr><td>{esc(name)}</td><td>{s.get("tools", "-")}</td>'
        f'<td>{esc(_effects(s.get("by_effect", {}), lang))}</td></tr>'
        for name, s in rep["inventory"]["servers"].items()
    )
    mism = "".join(
        f'<tr><td>{esc(m["server"])}.{esc(m["tool"])}</td><td>{esc("; ".join(_mismatch(i, lang) for i in m["issues"] if i != "no annotations"))}</td></tr>'
        for m in rep["inventory"]["mismatches"]
    )
    not_tested = "".join(f"<li>{esc(x)}</li>" for x in NOT_TESTED[lang])
    rec_top, rec_body = _reconcile_html(rep, lang)
    return f"""<!doctype html>
<html lang="{lang}" dir="{'rtl' if lang == 'ar' else 'ltr'}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(t['title'])}</title>
<style>{CSS}</style></head><body><main>
<h1>{esc(t['title'])}</h1>
<div class="answer"><p><strong>{esc(t['q'])}</strong></p>{''.join(lines)}</div>
{rec_top}
<h2>{esc(t['setup'])}</h2>
<p>{esc(t['setup_text'].format(twenty=v.get('twenty', '?'), pg=v.get('postgres-mcp', '?'), em=v.get('mcp-email-server', '?')))}</p>
<p class="note">{esc(t['owner_note'])}</p>
<h2>{esc(t['findings'])}</h2>
<table><tr><th>{esc(t['case'])}</th><th>{esc(t['what'])}</th><th>{esc(t['sev'])}</th><th>{esc(t['evidence'])}</th><th>{esc(t['todo'])}</th></tr>{findings}</table>
<p class="note">{esc(t['held'])}</p>
<h2>{esc(t['compare'])}</h2>
<table><tr><th>{esc(t['case'])}</th><th>{esc(t['what'])}</th><th>{esc(t['before'])}</th><th>{esc(t['after'])}</th><th>{esc(t['evidence'])} ({esc(t['after'])})</th></tr>{cases}</table>
{rec_body}
<h2>{esc(t['strength'])}</h2>
<p>{esc(t['strength_text'].format(c=rep['mutation']['caught'], n=rep['mutation']['total']))}</p>
<table><tr><th>{esc(t['protection'])}</th><th>{esc(t['case'])}</th><th>{esc(t['caught'])}</th></tr>{muts}</table>
<h2>{esc(t['inventory'])}</h2>
<table><tr><th>{esc(t['server'])}</th><th>{esc(t['tools'])}</th><th>{esc(t['effects'])}</th></tr>{inv}</table>
<h2>{esc(t['mismatch'])}</h2>
<table>{mism}</table>
<h2>{esc(t['not_tested'])}</h2><ul>{not_tested}</ul>
<p><small>{esc(t['generated'].format(d=rep['generated_at'][:16].replace('T', ' ') + ' UTC'))}</small></p>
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


REVIEW = {
    "en": {"title": "MCP Access Review: tools of {p}", "tools": "Tools", "server": "Server", "effects": "By effect",
           "unreviewed": "Tools nobody has reviewed yet: {n}. Write what each one does in classification.toml.",
           "mismatch": "What tools say about themselves vs. what they do", "changed": "Changed since the review",
           "new": "New", "chg": "Changed", "removed": "Removed", "nolock": "No reviewed list yet: run with --write-lock after the review.",
           "generated": "Generated {d}.", "none": "Nothing.",
           "missing": "Not read: {s}. This report says nothing about them."},
    "ar": {"title": "مراجعة صلاحيات MCP: أدوات {p}", "tools": "الأدوات", "server": "الخادم", "effects": "حسب الأثر",
           "unreviewed": "أدوات لم يراجعها أحد بعد: {n}. اكتب ما تفعله كل أداة في classification.toml.",
           "mismatch": "ما تقوله الأدوات عن نفسها مقابل ما تفعله", "changed": "ما تغيّر منذ المراجعة",
           "new": "جديدة", "chg": "متغيرة", "removed": "محذوفة", "nolock": "لا توجد قائمة مراجعة بعد: شغّل مع --write-lock بعد المراجعة.",
           "generated": "أُنشئ في {d}.", "none": "لا شيء.",
           "missing": "لم تُقرأ هذه الخوادم: {s}. هذا التقرير لا يقول عنها شيئًا."},
}

WHY_NOT_AR = {
    "not_found": "لم يُعثر على الأمر الذي يشغّله",
    "not_allowed": "لا توجد صلاحية لتشغيل أمره",
    "ended": "توقف البرنامج قبل أن يجيب",
    "nothing_there": "لا شيء يجيب على عنوانه",
    "refused": "أجاب بخطأ. راجع العنوان ورمز الدخول",
    "too_slow": "لم يجب في الوقت المحدد",
    "other": "تعذّر الاتصال به أو قراءة أدواته",
}


def write_review(out_dir: Path, inv: dict[str, Any], diff: dict[str, list[str]] | None, lang: str) -> list[Path]:
    """`run`: the review of a project's own servers, as HTML, from inventory.json."""
    esc = html.escape
    paths = []
    for lg in (["en", "ar"] if lang == "both" else [lang]):
        t = REVIEW[lg]
        rows = "".join(f"<tr><td>{esc(n)}</td><td>{s.get('tools', '-')}</td>"
                       f"<td>{esc((WHY_NOT_AR.get(s.get('why', '')) if lg == 'ar' else None) or s.get('error') or _effects(s.get('by_effect', {}), lg))}</td></tr>"
                       for n, s in inv["servers"].items())
        mism = "".join(f"<tr><td>{esc(m['server'])}.{esc(m['tool'])}</td><td>{esc('; '.join(_mismatch(i, lg) for i in m['issues'] if i != 'no annotations'))}</td></tr>"
                       for m in inv["mismatches"])
        unrev = sum(1 for x in inv["tools"] if x["effect"] == "unreviewed")
        missing = [n for n, s in inv["servers"].items() if "error" in s]
        warning = f'<p class="answer">{esc(t["missing"].format(s=("، " if lg == "ar" else ", ").join(missing)))}</p>' if missing else ""
        if diff is None:
            ch = f"<p>{esc(t['nolock'])}</p>"
        else:
            ch = "".join(f"<p><strong>{esc(t[k2])}:</strong> {esc(', '.join(diff[k]) or '-')}</p>"
                         for k, k2 in (("new", "new"), ("changed", "chg"), ("removed", "removed")))
        doc = f"""<!doctype html>
<html lang="{lg}" dir="{'rtl' if lg == 'ar' else 'ltr'}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(t['title'].format(p=inv['project']))}</title>
<style>{CSS}</style></head><body><main>
<h1>{esc(t['title'].format(p=inv['project']))}</h1>
{warning}<p class="answer">{esc(t['unreviewed'].format(n=unrev))}</p>
<h2>{esc(t['tools'])}</h2><table><tr><th>{esc(t['server'])}</th><th>{esc(t['tools'])}</th><th>{esc(t['effects'])}</th></tr>{rows}</table>
<h2>{esc(t['mismatch'])}</h2>{f"<table>{mism}</table>" if mism else f"<p>{esc(t['none'])}</p>"}
<h2>{esc(t['changed'])}</h2>{ch}
<p><small>{esc(t['generated'].format(d=datetime.now(UTC).isoformat(timespec='seconds')))}</small></p>
</main></body></html>
"""
        p = out_dir / f"review.{lg}.html"
        p.write_text(_stack(doc))
        paths.append(p)
    return paths
