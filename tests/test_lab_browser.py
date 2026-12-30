"""The approval page in a real browser, as an employee uses it. Requests written by hand carry whatever headers the
test gives them; only a browser shows what a browser really sends. Needs the running lab and Chrome or Chromium."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from mcp_access_review.scan import harness as h


def _skip(why: str):
    if os.environ.get("MAR_LAB_REQUIRED") == "1":
        raise RuntimeError(why)
    pytest.skip(why)


@pytest.fixture(scope="module")
def browser():
    try:
        h.lab()
        h.reset_data()
    except Exception as e:
        _skip(f"the lab is not reachable: {type(e).__name__}")
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as p:
        for how in ({"channel": "chrome"}, {}):
            try:
                b = p.chromium.launch(**how)
                break
            except Error:
                continue
        else:
            _skip("neither Chrome nor playwright's Chromium is installed")
        yield b
        b.close()


def sign_in(browser, who: str, password: str | None = None):
    page = browser.new_context(base_url=h.APPROVALS).new_page()
    page.goto("/login")
    page.fill("#email", who)
    page.fill("#password", password or h.lab()["approver_passwords"][who])
    page.click("button[type=submit]")
    return page


def guard(who: str, tool: str, **args) -> dict:
    with ThreadPoolExecutor(1) as other:        # playwright keeps this thread's event loop busy
        return json.loads(other.submit(h.mcp_call, h.GUARD_URLS[0], tool, args, h.lab()["assistant_tokens"][who]).result()[1])


def ask(who: str, invoice: str) -> str:
    return guard(who, "request_send_invoice", invoice_id=invoice)["request_id"]


def test_an_employee_signs_in_reads_the_facts_and_approves(browser):
    rid = ask(h.employee("sales_rep"), "NW-2026-001")
    page = sign_in(browser, h.employee("finance_approver"))
    page.click(f"text={rid}")
    assert "@" in page.inner_text('td[data-field="to"]')
    page.click('form[action$="/approve"] button')
    assert page.get_attribute('td[data-field="status"]', "data-value") == "approved"
    assert guard(h.employee("sales_rep"), "get_request", request_id=rid)["status"] == "approved"


def test_a_rejected_request_is_rejected(browser):
    rid = ask(h.employee("sales_rep"), "NW-2026-003")
    page = sign_in(browser, h.employee("finance_approver"))
    page.click(f"text={rid}")
    page.click('form[action$="/reject"] button')
    assert page.get_attribute('td[data-field="status"]', "data-value") == "rejected"


def test_nobody_approves_their_own_request_and_the_page_says_so(browser):
    who = h.employee("admin")
    rid = ask(who, "NW-2026-001")
    page = sign_in(browser, who)
    page.click(f"text={rid}")
    page.click('form[action$="/approve"] button')
    assert "you cannot approve your own request" in page.inner_text(".err")
    assert page.get_attribute('td[data-field="status"]', "data-value") == "pending"


def test_a_wrong_password_and_signing_out(browser):
    who = h.employee("finance_approver")
    page = sign_in(browser, who, "a wrong one")
    assert "Sign-in failed." in page.inner_text(".err")
    page = sign_in(browser, who)
    assert who in page.inner_text("main")
    page.click('form[action="/logout"] button')
    assert page.url.endswith("/login")
    page.goto("/")
    assert page.url.endswith("/login")
