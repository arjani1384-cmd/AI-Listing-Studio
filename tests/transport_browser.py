"""Exercise the actual browser upload module through a local HTTP server.

Requires playwright + Chromium; does not need Vite or the CPU model.
"""

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from socket import socket

import uvicorn
from fastapi.responses import FileResponse, HTMLResponse
from playwright.sync_api import sync_playwright

from backend.main import app

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as path:
        os.environ.update(
            {
                "LISTING_HISTORY_DB": path + "/history.sqlite3",
                "AI_PROVIDER": "demo",
                "STUDIO_PUBLIC_ORIGIN": "",
                "STUDIO_PASSWORD": "",
                "STUDIO_DEMO_CHECKOUT": "0",
            }
        )
        app.add_api_route("/browser-test", lambda: HTMLResponse("<html><body>test</body></html>"))
        app.add_api_route(
            "/transport.mjs",
            lambda: FileResponse(ROOT / "web/src/image-transfer.mjs", media_type="text/javascript"),
        )
        with socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        try:
            with sync_playwright() as pw:
                launch = {"headless": True, "args": ["--no-sandbox"]}
                if Path("/usr/bin/chromium").is_file():
                    launch["executable_path"] = "/usr/bin/chromium"
                browser = pw.chromium.launch(**launch)
                page = browser.new_page()
                base = f"http://127.0.0.1:{port}"
                page.goto(base + "/browser-test")
                assert (
                    page.request.post(
                        base + "/api/auth/register",
                        data={
                            "username": "browser-test",
                            "password": "test-only-password",
                        },
                    ).status
                    == 204
                )
                chunks = []
                faults = []

                def filter_requests(route):
                    if route.request.method != "PUT":
                        return route.continue_()
                    data = route.request.post_data_buffer
                    chunks.append(len(data))
                    if not faults:
                        faults.append("408")
                        return route.fulfill(status=408, body="")
                    if len(faults) == 1:
                        response = route.fetch()
                        assert response.status == 200
                        faults.append("lost")
                        return route.abort()
                    return route.continue_()

                page.route("**/api/image-transfer/**", filter_requests)
                result = page.evaluate("""async () => {
                  const { uploadImage } = await import('/transport.mjs');
                  const canvas = document.createElement('canvas');
                  canvas.width = canvas.height = 256;
                  const ctx = canvas.getContext('2d');
                  const d = ctx.createImageData(256, 256);
                  let state = 123456;
                  for (let i=0; i<d.data.length; i+=4) {
                    state = (state * 1664525 + 1013904223) >>> 0;
                    d.data[i] = state & 255; d.data[i+1] = state>>>8 & 255;
                    d.data[i+2] = state>>>16 & 255; d.data[i+3] = 255;
                  }
                  ctx.putImageData(d, 0, 0);
                  const image = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
                  const first = await uploadImage(image, undefined, {accountId: 1, original: true});
                  const second = await uploadImage(image, undefined, {accountId: 1, original: true});
                  const form = new FormData();
                  form.append('image_ref', first);
                  form.append('details', JSON.stringify({category:'هدفون',condition:'used'}));
                  const response = await fetch('/api/listings',{method:'POST',body:form});
                  const listing = await response.json();
                  return {same:first===second, status:response.status, demo:listing.demo};
                }""")
                assert result == {"same": True, "status": 200, "demo": True}, result
                assert faults == ["408", "lost"]
                assert chunks[0] == 16384 and chunks[1] <= 4096
                assert max(chunks[2:]) <= 4096
                print("BROWSER: 408 RECOVERY, LOST RESPONSE, SMALLER CHUNKS, REF REUSE: PASS")
                print(json.dumps({"chunks": len(chunks), "first": chunks[0], "final": chunks[-1]}))
                browser.close()
        finally:
            server.should_exit = True
            thread.join(5)


if __name__ == "__main__":
    main()
