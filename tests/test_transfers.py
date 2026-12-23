"""Regression coverage for weak-network photo transfer (also runnable standalone)."""

import hashlib
import json
import os
import tempfile
import unittest
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from backend import auth, main, transfers


def photo(fmt="PNG"):
    stream = BytesIO()
    Image.new("RGB", (48, 48), "green").save(stream, fmt)
    return stream.getvalue()


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env = patch.dict(
            os.environ,
            {
                "LISTING_HISTORY_DB": self.temp.name + "/history.sqlite3",
                "AI_PROVIDER": "demo",
                "STUDIO_DEMO_CHECKOUT": "0",
                "STUDIO_ADMIN_ACCOUNT_ID": "1",
                "STUDIO_PUBLIC_ORIGIN": "https://studio-test.invalid",
                "STUDIO_PASSWORD": "",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        auth.attempts.clear()
        self.origin = "https://studio-test.invalid"
        self.client = TestClient(main.app, base_url=self.origin, headers={"Origin": self.origin})
        self.addCleanup(self.client.close)
        self.register(self.client)

    def register(self, client):
        r = client.post(
            "/api/auth/register",
            json={"username": "u" + uuid4().hex[:16], "password": "test-only-password"},
        )
        self.assertEqual(r.status_code, 204, r.text)

    def chunk(self, data, ref, offset, part, client=None, **kwargs):
        return (client or self.client).put(
            "/api/image-transfer/" + ref,
            params={"offset": offset, "total": len(data)},
            content=part,
            headers={"Content-Type": "application/octet-stream", **kwargs},
        )

    def upload(self, data):
        ref = hashlib.sha256(data).hexdigest()
        r = self.chunk(data, ref, 0, data)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"offset": len(data), "ready": True})
        return ref

    def test_resume_reuse_and_roundtrip(self):
        c = self.client
        data = photo()
        ref = hashlib.sha256(data).hexdigest()
        path = "/api/image-transfer/" + ref
        self.assertEqual(c.get(path).json(), {"offset": 0, "ready": False})
        self.assertEqual(self.chunk(data, ref, 0, data[:20]).json(), {"offset": 20, "ready": False})
        # Identical offset after lost response does not append twice.
        self.assertEqual(self.chunk(data, ref, 0, data[:10]).json(), {"offset": 20, "ready": False})
        details = {"categoryGroup": "digital", "categoryType": "headphones", "condition": "used"}
        form = {"image_ref": ref, "details": json.dumps(details)}
        self.assertEqual(c.post("/api/listings", data=form).status_code, 404)
        self.assertTrue(self.chunk(data, ref, 20, data[20:]).json()["ready"])
        self.assertTrue(c.get(path).json()["ready"])
        response = c.post("/api/listings", data=form)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["demo"])
        with patch("backend.main.studio_cutout_png", return_value=data):
            r = c.post("/api/studio?cutout=true", data={"image_ref": ref})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.content, data)

        draft = "/api/drafts/" + str(uuid4())
        record = {"details": details, "updatedAt": 1, "writeVersion": str(uuid4())}
        payload = {
            "record": json.dumps(record),
            "original_ref": ref,
            "studio_ref": ref,
            "cutout_ref": ref,
        }
        saved = c.put(draft, data=payload)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(c.put(draft, data=payload).json(), saved.json())
        self.assertEqual(c.get(draft + "/photos/original").content, data)
        item_id = str(uuid4())
        item = {
            "id": item_id,
            "createdAt": 1,
            "title": "عنوان",
            "description": "شرح",
            "featureText": "",
            "details": details,
        }
        saved = c.post(
            "/api/history/with-photos",
            data={
                "record": json.dumps(item),
                "original_ref": ref,
                "studio_ref": ref,
            },
        )
        self.assertEqual(saved.status_code, 204, saved.text)
        self.assertEqual(c.get("/api/history/" + item_id + "/photos/original").content, data)
        self.assertEqual(
            c.put("/api/history/" + item_id + "/studio", data={"photo_ref": ref}).status_code, 204
        )
        self.assertEqual(c.get("/api/admin/accounts").status_code, 200)
        self.assertEqual(c.post("/api/demo-orders").status_code, 404)
        self.assertEqual(c.get("/api/auth/session").json()["amount"], 99000)

    def test_security_and_limits(self):
        c = self.client
        data = photo()
        ref = self.upload(data)
        path = "/api/image-transfer/" + ref
        with TestClient(main.app, base_url=self.origin, headers={"Origin": self.origin}) as other:
            self.assertEqual(other.get(path).status_code, 401)
            self.register(other)
            self.assertEqual(other.get(path).json(), {"offset": 0, "ready": False})
            self.assertEqual(other.post("/api/studio", data={"image_ref": ref}).status_code, 404)
            self.assertEqual(other.get("/api/admin/accounts").status_code, 403)
        self.assertEqual(c.get(path, headers={"X-Studio-Account": "2"}).status_code, 403)
        self.assertEqual(
            self.chunk(data, ref, 0, data, Origin="https://evil.invalid").status_code, 403
        )
        self.assertEqual(c.get("/api/image-transfer/not-a-digest").status_code, 422)
        self.assertEqual(self.chunk(data, "0" * 64, 0, data).status_code, 422)
        bad = b"not an image"
        self.assertEqual(self.chunk(bad, hashlib.sha256(bad).hexdigest(), 0, bad).status_code, 422)
        large = b"x" * (transfers.MAX_CHUNK + 1)
        self.assertEqual(
            self.chunk(large, hashlib.sha256(large).hexdigest(), 0, large).status_code, 413
        )
        self.assertEqual(
            c.post(
                "/api/studio", data={"image_ref": ref}, files={"image": ("a.png", data)}
            ).status_code,
            422,
        )
        jpeg = photo("JPEG")
        jpeg_ref = self.upload(jpeg)
        draft = "/api/drafts/" + str(uuid4())
        self.assertEqual(
            c.put(
                draft,
                data={
                    "record": json.dumps({"details": {}, "updatedAt": 1}),
                    "studio_ref": jpeg_ref,
                },
            ).status_code,
            422,
        )
        with patch("backend.transfers.TTL", -1):
            self.assertEqual(c.get(path).json(), {"offset": 0, "ready": False})
            self.assertEqual(c.post("/api/studio", data={"image_ref": ref}).status_code, 404)

    def test_legacy_and_sample(self):
        c = self.client
        details = {"category": "هدفون", "condition": "used"}
        self.assertEqual(
            c.post(
                "/api/listings",
                data={"details": json.dumps(details)},
                files={"image": ("old.png", photo())},
            ).status_code,
            200,
        )
        ref = transfers.SAMPLE_DIGEST
        data = transfers.sample_bytes(ref)
        self.assertIsNotNone(data)
        self.assertEqual(
            c.get("/api/image-transfer/" + ref).json(), {"offset": len(data), "ready": True}
        )
        self.assertEqual(
            c.post(
                "/api/listings", data={"details": json.dumps(details), "image_ref": ref}
            ).status_code,
            200,
        )


if __name__ == "__main__":
    unittest.main()
