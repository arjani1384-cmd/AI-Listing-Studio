"""Public simulated checkout; isolated accounts and no external payment service."""

import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import auth, main, plans


class PublicDemoCheckoutTests(unittest.TestCase):
    def test_registered_accounts_can_pay_without_admin_access(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {
                    "LISTING_HISTORY_DB": tmp + "/history.sqlite3",
                    "AI_PROVIDER": "demo",
                    "STUDIO_DEMO_CHECKOUT": "1",
                    "STUDIO_ADMIN_ACCOUNT_ID": "1",
                    "STUDIO_PUBLIC_ORIGIN": "",
                    "STUDIO_PASSWORD": "",
                },
            ),
        ):
            auth.attempts.clear()
            with TestClient(main.app) as admin, TestClient(main.app) as buyer:
                self.assertEqual(buyer.post("/api/demo-orders").status_code, 401)
                for client, name, is_admin in [
                    (admin, "test-admin", True),
                    (buyer, "test-buyer", False),
                ]:
                    result = client.post(
                        "/api/auth/register",
                        json={"username": name, "password": "isolated-test-password"},
                    )
                    self.assertEqual(result.status_code, 204, result.text)
                    session = client.get("/api/auth/session").json()
                    self.assertEqual(session["isAdmin"], is_admin)
                    self.assertTrue(session["demoCheckout"])
                    self.assertEqual(session["amount"], 99000)
                    self.assertFalse(session["paid"])
                self.assertEqual(admin.get("/api/admin/accounts").status_code, 200)
                self.assertEqual(buyer.get("/api/admin/accounts").status_code, 403)

                def create(client):
                    r = client.post("/api/demo-orders")
                    self.assertEqual(r.status_code, 200, r.text)
                    return "/api/demo-orders/" + r.json()["id"]

                for decision, status in [("fail", "failed"), ("cancel", "cancelled")]:
                    path = create(buyer)
                    self.assertEqual(buyer.post(path + "/" + decision).json()["status"], status)
                    self.assertEqual(buyer.post(path + "/pay").json()["status"], status)
                    self.assertFalse(buyer.get("/api/auth/session").json()["paid"])

                path = create(buyer)
                self.assertEqual(admin.get(path).status_code, 404)
                self.assertEqual(admin.post(path + "/pay").status_code, 404)
                paid = buyer.post(path + "/pay").json()
                self.assertEqual(paid["status"], "paid")
                self.assertEqual(paid["amount"], 99000)
                self.assertEqual(paid["days"], 30)
                self.assertEqual(buyer.post(path + "/pay").json(), paid)
                self.assertTrue(buyer.get("/api/auth/session").json()["paid"])
                self.assertFalse(admin.get("/api/auth/session").json()["paid"])
                renewed = buyer.post(create(buyer) + "/pay").json()
                self.assertEqual(renewed["until"], paid["until"] + plans.MONTH)
                self.assertEqual(admin.post(create(admin) + "/pay").json()["status"], "paid")


if __name__ == "__main__":
    unittest.main()
