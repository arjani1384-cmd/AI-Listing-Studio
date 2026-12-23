"""Opt-in full browser regression against a fresh Vite build and isolated demo database."""

import os
import shutil

from browser_regression import register, serve
from playwright.sync_api import expect, sync_playwright


def history_request(page, base):
    r = page.request.get(base + "/api/history")
    assert r.ok, r.status
    return r.json()


def generate(page, *, existing=False):
    name = "تولید دوباره و جایگزینی متن" if existing else "تولید آگهی"
    with page.expect_response(
        lambda r: r.request.method == "PUT" and "/api/history/" in r.url and "/with-photos" in r.url
    ) as result:
        page.get_by_role("button", name=name, exact=True).click()
    assert result.value.status == 204, result.value.status
    expect(page.locator(".listing-output")).to_be_visible()
    expect(page.get_by_text("در حال ذخیرهٔ آگهی و تصاویر در تاریخچه…", exact=True)).to_have_count(0)


def sample(page):
    page.get_by_role("button", name="با عکس نمونه امتحان کن", exact=False).click()
    expect(page.get_by_alt_text("عکس اصلی محصول", exact=True)).to_be_visible()
    expect(page.get_by_text("پیش‌نویس در سرور ذخیره شد.", exact=True)).to_be_visible(timeout=20000)


def normal(browser, base):
    ctx = browser.new_context()
    page = ctx.new_page()
    page.set_default_timeout(20000)
    register(page, base, "identity-normal")
    sample(page)
    brand = page.get_by_placeholder("مثلاً Sony")
    brand.fill("First brand")
    generate(page)
    (first,) = history_request(page, base)
    brand.fill("Updated brand")
    generate(page, existing=True)
    (updated,) = history_request(page, base)
    assert updated["id"] == first["id"] and updated["createdAt"] == first["createdAt"]
    assert updated["details"]["brand"] == "Updated brand"
    # Starting a separate listing, even with identical sample and details, is independent.
    page.get_by_role("button", name="آگهی جدید", exact=True).click()
    sample(page)
    brand.fill("Updated brand")
    generate(page)
    items = history_request(page, base)
    assert len(items) == 2 and first["id"] in {i["id"] for i in items}
    page.reload()
    expect(page.locator(".workspace")).not_to_have_attribute("inert", "")
    history = page.get_by_role("button", name="تاریخچه", exact=True)
    if history.get_attribute("aria-expanded") != "true":
        history.click()
    expect(page.locator("#listing-history .archive-item")).to_have_count(2)
    ctx.close()
    print("BROWSER SAME LISTING REGENERATION AND NEW LISTING: PASS", flush=True)


def lost_response(browser, base):
    ctx = browser.new_context()
    page = ctx.new_page()
    page.set_default_timeout(20000)
    register(page, base, "identity-retry")
    sample(page)
    original_id = page.request.get(base + "/api/drafts").json()[0]["id"]
    lost = []

    def intercept(route):
        if route.request.method == "PUT" and "/with-photos" in route.request.url and not lost:
            reply = route.fetch()
            assert reply.status == 204
            lost.append(route.request.url)
            route.abort()
        else:
            route.continue_()

    page.route("**/api/history/**", intercept)
    page.get_by_role("button", name="تولید آگهی", exact=True).click()
    expect(
        page.get_by_text("دسترسی به تاریخچه یا ذخیرهٔ تغییرات ناموفق بود.", exact=False)
    ).to_be_visible()
    assert lost
    (first,) = history_request(page, base)
    assert first["id"] == original_id
    page.unroute("**/api/history/**", intercept)
    page.reload()
    expect(page.get_by_alt_text("عکس اصلی محصول", exact=True)).to_be_visible()
    page.get_by_placeholder("مثلاً Sony").fill("Recovered draft")
    generate(page)
    (updated,) = history_request(page, base)
    assert updated["id"] == first["id"] and updated["details"]["brand"] == "Recovered draft"
    ctx.close()
    print("BROWSER LOST SAVE RESPONSE + DRAFT RESTORE + REGENERATION: PASS", flush=True)


def reopen_older_listing(browser, base):
    ctx = browser.new_context()
    page = ctx.new_page()
    page.set_default_timeout(20000)
    register(page, base, "identity-reopen")
    sample(page)
    page.get_by_placeholder("مثلاً Sony").fill("Older listing")
    generate(page)
    (first,) = history_request(page, base)
    page.get_by_role("button", name="آگهی جدید", exact=True).click()
    sample(page)
    page.get_by_placeholder("مثلاً Sony").fill("Newer listing")
    generate(page)
    newer, older = history_request(page, base)
    assert older["id"] == first["id"]
    page.reload()
    expect(page.locator(".workspace")).not_to_have_attribute("inert", "")
    toggle = page.get_by_role("button", name="تاریخچه", exact=True)
    if toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    rows = page.locator("#listing-history .archive-item")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("Newer listing")
    rows.last.click()
    expect(page.get_by_alt_text("عکس اصلی محصول", exact=True)).to_be_visible()
    expect(page.get_by_placeholder("مثلاً Sony")).to_have_value("Older listing")
    page.get_by_text("اطلاعات تکمیلی", exact=True).click()
    note = "کابل همراه کالا است."
    page.get_by_placeholder("مثلاً جعبه و کابل همراه کالا هستند").fill(note)
    generate(page, existing=True)
    expect(rows.first).to_contain_text("Older listing")
    expect(rows.first.locator("time")).to_contain_text("آخرین ویرایش")
    updated, untouched = history_request(page, base)
    assert updated["id"] == first["id"] and updated["createdAt"] == first["createdAt"]
    assert updated["updatedAt"] > newer["createdAt"]
    assert updated["title"] == first["title"] and note in updated["description"]
    assert untouched == newer
    date = rows.first.locator("time").get_attribute("datetime")
    page.reload()
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("Older listing")
    expect(rows.first.locator("time")).to_have_attribute("datetime", date)
    rows.first.click()
    expect(page.locator(".listing-output textarea").first).to_have_value(updated["description"])
    expect(page.get_by_alt_text("عکس اصلی محصول", exact=True)).to_be_visible()
    ctx.close()
    print("BROWSER REOPEN + NOTES-ONLY REGENERATION + MOVE TO TOP + RELOAD: PASS", flush=True)


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"),
            args=["--no-sandbox"],
        )
        try:
            with serve(False) as base:
                normal(browser, base)
                lost_response(browser, base)
                reopen_older_listing(browser, base)
        finally:
            browser.close()
