"""Opt-in browser regression: python tests/browser_regression.py.

Requires Playwright and a Chromium executable (CHROMIUM_PATH or Playwright's own).
Build web/dist first. Runs only isolated demo-provider databases; never contacts Groq.
"""

import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
from PIL import Image
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "web/public/sample-headphones.jpg"


@contextmanager
def serve(demo):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as directory:
        env = {
            **os.environ,
            "AI_PROVIDER": "demo",
            "LISTING_HISTORY_DB": str(Path(directory) / "history.sqlite3"),
            "STUDIO_ADMIN_ACCOUNT_ID": "1",
            "STUDIO_DEMO_CHECKOUT": str(int(demo)),
            "STUDIO_PUBLIC_ORIGIN": "",
            "STUDIO_PURCHASE_URL": "",
        }
        with open(Path(directory) / "server.log", "w+") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "backend.main:app", "--port", str(port)],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=log,
            )
            try:
                for _ in range(100):
                    if process.poll() is not None:
                        log.seek(0)
                        raise RuntimeError(log.read())
                    try:
                        if httpx.get(url + "/healthz", timeout=1, trust_env=False).is_success:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Server failed to start")
                yield url
            finally:
                process.terminate()
                process.wait(timeout=10)


def register(page, url, username):
    page.goto(url + "/#/register")
    page.locator("#studio-username").fill(username)
    page.locator("#studio-password").fill("browser-test-password")
    page.get_by_role("button", name="ساخت حساب و ورود").click()
    expect(page.get_by_role("heading", name="آگهی فروش بساز")).to_be_visible()
    expect(page.locator(".workspace")).not_to_have_attribute("inert", "")


def picture(format, size=(64, 48)):
    stream = io.BytesIO()
    Image.new("RGB", size, "#35735a").save(stream, format)
    return {
        "name": f"test.{format.lower()}",
        "mimeType": f"image/{format.lower()}",
        "buffer": stream.getvalue(),
    }


def public_flow(browser, url):
    context = browser.new_context(viewport={"width": 390, "height": 844})
    page = context.new_page()
    page.set_default_timeout(12000)
    errors = []
    requests = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda req: requests.append((req.method, req.url)))
    page.route("**/api/images/validate", lambda route: route.abort())
    # A slow local decoder lets us test cancellation without depending on CPU speed.
    page.add_init_script("""
        const decode = window.createImageBitmap.bind(window);
        window.createImageBitmap = async (...args) => {
          if (window.slowLocalDecode) await new Promise(resolve => setTimeout(resolve, 600));
          return decode(...args);
        };
    """)
    register(page, url, "test-admin")
    admin = page.locator(".top-actions").get_by_role("link", name="پنل مدیریت")
    expect(admin).to_be_visible()
    expect(page.locator(".quota-subscription")).to_contain_text("۹۹٬۰۰۰")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    admin.click()
    expect(page.get_by_role("heading", name="مدیریت استودیو")).to_be_visible()
    page.goto(url + "/")
    expect(page.get_by_role("heading", name="آگهی فروش بساز")).to_be_visible()
    page.get_by_role("link", name="خرید اشتراک").click()
    expect(page.get_by_role("heading", name="اشتراک استودیو")).to_be_visible()
    expect(page.get_by_text("پرداخت آنلاین هنوز فعال نیست.", exact=False)).to_be_visible()
    expect(page.get_by_role("button", name="خرید اشتراک حرفه‌ای")).to_have_count(0)
    assert page.request.post(url + "/api/demo-orders").status == 404
    page.get_by_role("link", name="بازگشت به استودیو").click()
    expect(page.locator(".workspace")).not_to_have_attribute("inert", "")

    upload = page.locator(".photo-panel input[type=file]")
    photo = page.get_by_alt_text("عکس اصلی محصول", exact=True)
    # Test choosing local files with browser offline, and no server validation even when online.
    context.set_offline(True)
    upload.set_input_files(str(SAMPLE))
    expect(photo).to_be_visible()
    expect(page.get_by_role("button", name="همگام‌سازی پیش‌نویس")).to_be_visible()
    context.set_offline(False)
    for fmt in ("PNG", "WEBP", "JPEG"):
        upload.set_input_files(picture(fmt))
        expect(photo).to_be_visible()
        expect(page.get_by_text("در حال بررسی عکس روی دستگاه…")).to_have_count(0)
    original_url = photo.get_attribute("src")
    upload.set_input_files(
        {"name": "fake.jpg", "mimeType": "image/jpeg", "buffer": b"not an image"}
    )
    expect(page.get_by_role("alert").filter(has_text="یک تصویر JPEG")).to_be_visible()
    assert photo.get_attribute("src") == original_url
    upload.set_input_files(
        {"name": "broken.jpg", "mimeType": "image/jpeg", "buffer": b"\xff\xd8\xffinvalid"}
    )
    expect(page.get_by_role("alert").filter(has_text="قابل خواندن نیست")).to_be_visible()
    upload.set_input_files(picture("PNG", (5001, 5000)))
    expect(page.get_by_role("alert").filter(has_text="ابعاد تصویر")).to_be_visible()
    upload.set_input_files(
        {"name": "large.jpg", "mimeType": "image/jpeg", "buffer": b"x" * (10 * 1024**2 + 1)}
    )
    expect(page.get_by_role("alert").filter(has_text="۱۰ مگابایت")).to_be_visible()
    page.evaluate("window.slowLocalDecode = true")
    upload.set_input_files(picture("PNG"))
    page.get_by_role("button", name="انصراف", exact=True).click()
    expect(photo).to_be_visible()
    page.wait_for_timeout(800)
    assert photo.get_attribute("src") == original_url
    page.evaluate("window.slowLocalDecode = false")
    page.wait_for_timeout(650)
    assert not any("/api/images/validate" in u for _, u in requests)
    # Reconnect triggers automatic server sync; no mandatory manual click.
    saved = page.get_by_text("پیش‌نویس در سرور ذخیره شد.", exact=True)
    expect(saved).to_be_visible(timeout=20000)
    drafts = page.request.get(url + "/api/drafts").json()
    assert len(drafts) == 1 and drafts[0]["hasImage"]
    page.reload()
    expect(photo).to_be_visible()
    expect(saved).to_be_visible()
    # A fresh browser with the same account has no IndexedDB copy.
    other = browser.new_context(storage_state=context.storage_state())
    device = other.new_page()
    device.goto(url)
    expect(device.get_by_alt_text("عکس اصلی محصول", exact=True)).to_be_visible()
    other.close()

    # A temporary server failure is retried automatically, without a new edit.
    brand = page.get_by_placeholder("مثلاً Sony")
    attempts = []

    def transient_failure(route):
        if route.request.method == "PUT":
            attempts.append(route.request.url)
            if len(attempts) == 1:
                route.fulfill(
                    status=503, content_type="application/json", body='{"detail":"temporary"}'
                )
                return
        route.continue_()

    page.route("**/api/drafts/*", transient_failure)
    brand.fill("Automatic retry")
    expect(saved).to_be_visible(timeout=25000)
    assert len(attempts) >= 2
    assert page.request.get(url + "/api/drafts").json()[0]["details"]["brand"] == "Automatic retry"
    page.unroute("**/api/drafts/*", transient_failure)

    # The server commits the first edit but the response is lost. A subsequent
    # edit must recognize its own committed token rather than report a conflict.
    lost = []

    def lose_response(route):
        if route.request.method == "PUT" and not lost:
            response = route.fetch()
            assert response.status == 200
            lost.append(response.json()["version"])
            route.abort()
        else:
            route.continue_()

    page.route("**/api/drafts/*", lose_response)
    brand.fill("First edit")
    expect(page.get_by_text("پیش‌نویس در انتظار همگام‌سازی است.", exact=False)).to_be_visible()
    assert lost
    assert page.request.get(url + "/api/drafts").json()[0]["details"]["brand"] == "First edit"
    brand.fill("Newest edit")
    expect(saved).to_be_visible(timeout=20000)
    assert page.request.get(url + "/api/drafts").json()[0]["details"]["brand"] == "Newest edit"
    page.unroute("**/api/drafts/*", lose_response)

    # Foreground studio generation preempts an already-started draft upload.
    # Stub only the studio image result so this test doesn't require the CPU model.
    page.evaluate("""() => {
      const realFetch = window.fetch.bind(window);
      window.draftStarts = 0;
      window.holdDraft = true;
      window.studioStarted = false;
      window.fetch = async (input, init = {}) => {
        if (typeof input === 'string' && input.startsWith('/api/drafts/') && init.method === 'PUT') {
          window.draftStarts++;
          if (window.holdDraft) {
            window.holdDraft = false;
            window.heldSignal = init.signal;
            await new Promise((resolve, reject) => {
              init.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')), {once: true});
            });
          }
        }
        if (typeof input === 'string' && input.startsWith('/api/studio?') && init.method === 'POST') {
          window.studioStarted = true;
          window.foregroundPreempted = window.heldSignal.aborted;
          await new Promise(resolve => setTimeout(resolve, 3000));
        }
        return realFetch(input, init);
      };
    }""")
    stream = io.BytesIO()
    Image.new("RGBA", (48, 48), "#35735a").save(stream, "PNG")
    page.route(
        "**/api/studio?cutout=true",
        lambda route: route.fulfill(status=200, content_type="image/png", body=stream.getvalue()),
    )
    brand.fill("Studio edit")
    page.wait_for_function("window.draftStarts === 1")
    page.get_by_role("button", name="ساخت تصویر استودیویی", exact=True).click()
    page.wait_for_function("window.studioStarted")
    assert page.evaluate("window.foregroundPreempted")
    page.wait_for_timeout(2300)
    assert page.evaluate("window.draftStarts") == 1
    expect(page.get_by_alt_text("تصویر استودیویی محصول", exact=True)).to_be_visible()
    expect(saved).to_be_visible(timeout=20000)
    draft = page.request.get(url + "/api/drafts").json()[0]
    assert draft["hasImage"] and draft["hasStudio"] and draft["hasCutout"]
    assert draft["details"]["brand"] == "Studio edit"
    print("AUTO DRAFT SYNC, LOST RESPONSE, FOREGROUND PRIORITY: PASS")

    page.locator(".details-panel select").nth(0).select_option("digital")
    page.locator(".details-panel select").nth(1).select_option("headphones")
    page.locator(".details-panel select").nth(2).select_option("used")
    with page.expect_response(
        lambda r: r.request.method == "POST" and r.url.endswith("/api/listings")
    ) as result:
        page.get_by_role("button", name="تولید آگهی", exact=True).click()
    assert result.value.status == 200
    expect(page.get_by_role("heading", name="آگهی آماده")).to_be_visible()
    expect(page.locator(".listing-output")).to_be_visible()
    page.wait_for_timeout(500)
    history = page.request.get(url + "/api/history").json()
    assert history and history[0]["hasImage"]
    assert not any("/api/images/validate" in u for _, u in requests)
    assert not any("/api/demo-orders" in u and m == "POST" for m, u in requests)
    assert not errors, errors
    context.close()

    ordinary = browser.new_context()
    page = ordinary.new_page()
    register(page, url, "ordinary-user")
    expect(page.locator(".top-actions").get_by_role("link", name="پنل مدیریت")).to_have_count(0)
    expect(page.locator(".quota-subscription")).to_contain_text("۹۹٬۰۰۰")
    assert page.request.get(url + "/api/admin/accounts").status == 403
    ordinary.close()
    print("BROWSER PUBLIC FLOW: PASS")


def demo_flow(browser, url):
    admin = browser.new_context()
    admin_page = admin.new_page()
    register(admin_page, url, "demo-admin")
    expect(admin_page.get_by_role("link", name="پنل مدیریت")).to_be_visible()
    context = browser.new_context()
    page = context.new_page()
    register(page, url, "demo-user")
    expect(page.get_by_role("link", name="پنل مدیریت")).to_have_count(0)
    assert page.request.get(url + "/api/admin/accounts").status == 403
    assert page.request.get(url + "/api/auth/session").json()["demoCheckout"] is True
    for decision, heading in [
        ("شبیه‌سازی پرداخت ناموفق", "پرداخت ناموفق بود"),
        ("انصراف از خرید", "سفارش لغو شد"),
        ("تأیید پرداخت آزمایشی", "پرداخت موفق بود"),
    ]:
        page.get_by_role("link", name="خرید اشتراک", exact=True).click()
        expect(page.get_by_text("درگاه پرداخت آزمایشی", exact=True)).to_be_visible()
        expect(page.get_by_text("۹۹٬۰۰۰ تومان", exact=True)).to_be_visible()
        page.get_by_role("button", name="خرید اشتراک حرفه‌ای").click()
        expect(page.get_by_role("heading", name="تأیید پرداخت")).to_be_visible()
        order = page.url.split("/")[-1]
        page.get_by_role("button", name=decision).click()
        expect(page.get_by_role("heading", name=heading)).to_be_visible()
        assert admin.request.get(url + "/api/demo-orders/" + order).status == 404
        assert page.request.get(url + "/api/auth/session").json()["paid"] == (
            heading == "پرداخت موفق بود"
        )
        page.get_by_role("link", name="بازگشت به استودیو").click()
        expect(page.get_by_role("heading", name="آگهی فروش بساز")).to_be_visible()
    expect(page.get_by_role("link", name="تمدید اشتراک")).to_be_visible()
    assert page.request.get(url + "/api/auth/session").json()["paid"] is True
    print(
        "BROWSER PUBLIC DEMO CHECKOUT: SUCCESS, FAILURE, CANCEL, ACCOUNT ISOLATION: PASS",
        flush=True,
    )

    # A synced image and editable details survive a reload and an empty browser cache.
    page.get_by_role("button", name="با عکس نمونه امتحان کن", exact=False).click()
    expect(page.get_by_alt_text("عکس اصلی محصول", exact=True)).to_be_visible()
    page.get_by_placeholder("مثلاً Sony").fill("Persisted draft")
    expect(page.get_by_text("پیش‌نویس در سرور ذخیره شد.", exact=True)).to_be_visible(timeout=20000)
    (draft,) = page.request.get(url + "/api/drafts").json()
    assert draft["hasImage"] and draft["details"]["brand"] == "Persisted draft"
    page.reload()
    expect(page.get_by_alt_text("عکس اصلی محصول", exact=True)).to_be_visible()
    expect(page.get_by_placeholder("مثلاً Sony")).to_have_value("Persisted draft")
    fresh = browser.new_context(storage_state=context.storage_state())
    fresh_page = fresh.new_page()
    fresh_page.goto(url)
    expect(fresh_page.get_by_alt_text("عکس اصلی محصول", exact=True)).to_be_visible()
    expect(fresh_page.get_by_placeholder("مثلاً Sony")).to_have_value("Persisted draft")
    fresh.close()
    context.close()
    admin.close()
    print("BROWSER DRAFT RELOAD + FRESH CONTEXT: PASS", flush=True)


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"),
            args=["--no-sandbox"],
        )
        with serve(False) as url:
            public_flow(browser, url)
        with serve(True) as url:
            demo_flow(browser, url)
        browser.close()
