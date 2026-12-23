"""Regression tests for updating one listing UUID without affecting other history."""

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

from backend import auth, main


def photo(color):
    out = BytesIO()
    Image.new("RGB", (32, 32), color).save(out, "PNG")
    return out.getvalue()


class HistoryIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        origin = "https://history-test.invalid"
        self.origin = origin
        env = patch.dict(
            os.environ,
            {
                "LISTING_HISTORY_DB": tmp.name + "/history.sqlite3",
                "AI_PROVIDER": "demo",
                "STUDIO_PUBLIC_ORIGIN": origin,
                "STUDIO_DEMO_CHECKOUT": "0",
                "STUDIO_ADMIN_ACCOUNT_ID": "1",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        auth.attempts.clear()
        self.client = TestClient(main.app, base_url=origin, headers={"Origin": origin})
        self.addCleanup(self.client.close)
        self.register(self.client)
        self.original = photo("green")
        self.studio = photo("white")
        self.ref = self.upload(self.client, self.original)
        self.studio_ref = self.upload(self.client, self.studio)

    def register(self, client):
        r = client.post(
            "/api/auth/register",
            json={
                "username": "u" + uuid4().hex[:12],
                "password": "isolated-test-password",
            },
        )
        self.assertEqual(r.status_code, 204, r.text)

    def upload(self, client, data):
        ref = hashlib.sha256(data).hexdigest()
        response = client.put(
            "/api/image-transfer/" + ref,
            params={"offset": 0, "total": len(data)},
            headers={"Content-Type": "application/octet-stream"},
            content=data,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["ready"])
        return ref

    def item(self, id=None, **changes):
        return {
            "id": id or str(uuid4()),
            "createdAt": 100,
            "title": "هدفون",
            "description": "متن اولیه",
            "featureText": "",
            "details": {
                "categoryGroup": "digital",
                "categoryType": "headphones",
                "condition": "used",
                "brand": "Sony",
            },
            **changes,
        }

    def put(self, item, *, create=False, client=None, ref=None, studio_ref=None):
        client = client or self.client
        body = {
            "record": json.dumps(item),
            "original_ref": ref or self.ref,
            "studio_ref": studio_ref or self.studio_ref,
        }
        return client.put(
            "/api/history/" + item["id"] + "/with-photos",
            params={"create_if_missing": str(create).lower()},
            data=body,
        )

    def test_create_regenerate_and_retry_one_row(self):
        client = self.client
        first = self.item()
        self.assertEqual(self.put(first, create=True).status_code, 204)
        # Retry after an interrupted response or restored draft with its original ID.
        changed = {
            **first,
            "createdAt": 200,
            "description": "متن جدید",
            "title": "هدفون ویرایش شده",
            "details": {**first["details"], "brand": "Soundcore"},
            "missing_information": ["مدل دقیق چیست؟"],
        }
        self.assertEqual(self.put(changed, create=True).status_code, 204)
        self.assertEqual(self.put(changed).status_code, 204)
        # Read through a fresh browser session with the same account cookie.
        with TestClient(
            main.app,
            base_url=self.origin,
            headers={"Origin": self.origin},
            cookies=dict(client.cookies),
        ) as fresh:
            items = fresh.get("/api/history").json()
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["id"], first["id"])
            self.assertEqual(items[0]["createdAt"], 100)
            self.assertEqual(items[0]["description"], "متن جدید")
            self.assertEqual(items[0]["details"]["brand"], "Soundcore")
            self.assertEqual(items[0]["missing_information"], changed["missing_information"])
            self.assertEqual(
                fresh.get("/api/history/archive", params={"q": "Soundcore"}).json()["items"][0][
                    "id"
                ],
                first["id"],
            )
            self.assertEqual(
                fresh.get("/api/history/archive", params={"q": "Sony"}).json()["items"], []
            )
            for kind, content in [("original", self.original), ("studio", self.studio)]:
                self.assertEqual(
                    fresh.get(f"/api/history/{first['id']}/photos/{kind}").content, content
                )
        # Same name and photo, explicitly new UUID: never merge distinct products.
        other = self.item()
        self.assertEqual(self.put(other, create=True).status_code, 204)
        self.assertEqual(
            {i["id"] for i in client.get("/api/history").json()}, {first["id"], other["id"]}
        )

    def test_invalid_update_keeps_text_and_photos_and_no_resurrection(self):
        first = self.item()
        self.assertEqual(self.put(first, create=True).status_code, 204)
        changed = {**first, "title": "Changed"}
        self.assertEqual(self.put(changed, ref="0" * 64).status_code, 404)
        self.assertEqual(self.put({**changed, "details": None}).status_code, 422)
        self.assertEqual(self.client.get("/api/history").json()[0]["title"], first["title"])
        self.assertEqual(
            self.client.get("/api/history/" + first["id"] + "/photos/original").content,
            self.original,
        )
        other = self.item()
        self.assertEqual(self.put(other).status_code, 404)
        self.assertEqual(self.client.delete("/api/history/" + first["id"]).status_code, 204)
        self.assertEqual(self.put(first, create=True).status_code, 404)
        self.assertEqual(self.client.get("/api/history").json(), [])

    def test_regeneration_timestamp_and_pagination_preserve_existing_records(self):
        first = self.item(createdAt=100, updatedAt=9999999999999)
        # Ignore a caller-supplied timestamp on a new save.
        self.assertEqual(self.put(first, create=True).status_code, 204)
        (old,) = self.client.get("/api/history").json()
        self.assertIsNone(old["updatedAt"])
        newer = [self.item(createdAt=200 + i) for i in range(21)]
        self.assertEqual(self.client.post("/api/history", json=newer).status_code, 204)
        archive = "/api/history/archive"
        self.assertNotIn(first["id"], [i["id"] for i in self.client.get(archive).json()["items"]])
        self.assertEqual(
            self.client.get(archive, params={"offset": 20}).json()["items"][-1]["id"], first["id"]
        )
        changed = {**first, "description": "New notes only"}
        self.assertEqual(self.put(changed, ref="0" * 64).status_code, 404)
        self.assertEqual(self.client.get("/api/history").json()[-1], old)
        self.assertEqual(self.put(changed).status_code, 204)
        items = self.client.get("/api/history").json()
        self.assertEqual(len(items), 22)
        top = items[0]
        self.assertEqual(top["id"], first["id"])
        self.assertEqual(top["createdAt"], 100)
        self.assertGreater(top["updatedAt"], 220)
        self.assertLess(top["updatedAt"], first["updatedAt"])
        self.assertEqual(top["description"], "New notes only")
        self.assertEqual(self.client.get(archive).json()["items"][0], top)
        self.assertEqual(
            self.client.get(
                archive, params={"q": "Sony", "group": "digital", "kind": "headphones"}
            ).json()["items"][0],
            top,
        )
        for kind, content in [("original", self.original), ("studio", self.studio)]:
            self.assertEqual(
                self.client.get(f"/api/history/{first['id']}/photos/{kind}").content, content
            )

    def test_legacy_post_stays_idempotent_and_account_isolation(self):
        first = self.item()
        body = {
            "record": json.dumps(first),
            "original_ref": self.ref,
            "studio_ref": self.studio_ref,
        }
        self.assertEqual(self.client.post("/api/history/with-photos", data=body).status_code, 204)
        self.assertEqual(self.put({**first, "title": "Update"}).status_code, 204)
        self.assertEqual(self.client.post("/api/history/with-photos", data=body).status_code, 204)
        self.assertEqual(self.client.get("/api/history").json()[0]["title"], "Update")
        wrong = self.client.put(
            "/api/history/" + str(uuid4()) + "/with-photos?create_if_missing=true", data=body
        )
        self.assertEqual(wrong.status_code, 422)
        with TestClient(main.app, base_url=self.origin, headers={"Origin": self.origin}) as other:
            self.register(other)
            self.assertEqual(other.get("/api/history").json(), [])
            self.assertEqual(self.put(first, create=True, client=other).status_code, 404)
            r = self.upload(other, self.original)
            s = self.upload(other, self.studio)
            self.assertEqual(self.put(first, client=other, ref=r, studio_ref=s).status_code, 404)
            self.assertEqual(
                self.put(first, create=True, client=other, ref=r, studio_ref=s).status_code, 204
            )
            self.assertEqual(other.get("/api/history").json()[0]["title"], first["title"])
        self.assertEqual(self.client.get("/api/history").json()[0]["title"], "Update")


if __name__ == "__main__":
    unittest.main()
