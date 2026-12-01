import os
import shutil
import sqlite3
import tempfile
import unittest
from io import BytesIO

TEST_DATA = tempfile.mkdtemp(prefix="azubi-os-tests-")
os.environ["DATA_DIR"] = TEST_DATA
os.environ["SECRET_KEY"] = "azubi-os-tests-only"
os.environ.pop("ADMIN_USERNAME", None)
os.environ.pop("ADMIN_PASSWORD", None)

from app import DB, UPLOAD_DIR, app, bootstrap_admin


def register(client, name, password="SecurePass123"):
    return client.post("/api/register", json={"name": name, "pw": password})


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        app.testing = True
        connection = sqlite3.connect(DB)
        connection.executescript("""
            delete from votes;
            delete from poll_options;
            delete from polls;
            delete from chat;
            delete from awards;
            delete from shared_documents;
            delete from files;
            delete from users;
            delete from app_settings;
        """)
        connection.close()
        for filename in os.listdir(UPLOAD_DIR):
            os.remove(os.path.join(UPLOAD_DIR, filename))
        self.alice = app.test_client()
        self.bob = app.test_client()
        self.carol = app.test_client()
        self.assertEqual(register(self.alice, "Alice").status_code, 201)
        self.assertEqual(register(self.bob, "Bobby").status_code, 201)

    def test_registration_is_separate_from_login(self):
        unknown = app.test_client()
        self.assertEqual(unknown.post("/api/login", json={
            "name": "Charlie", "pw": "SecurePass123"
        }).status_code, 401)
        self.assertIsNone(unknown.get("/api/me").get_json()["user"])
        self.assertEqual(register(unknown, "Charlie").status_code, 201)

        wrong_password = app.test_client()
        self.assertEqual(wrong_password.post("/api/login", json={
            "name": "Alice", "pw": "WrongPassword"
        }).status_code, 401)
        correct_password = app.test_client()
        self.assertEqual(correct_password.post("/api/login", json={
            "name": "Alice", "pw": "SecurePass123"
        }).status_code, 200)

    def test_file_share_is_limited_to_sender_and_recipient(self):
        alice_id = self.alice.get("/api/me").get_json()["user"]["id"]
        bob_id = self.bob.get("/api/me").get_json()["user"]["id"]
        self.alice.get("/api/sync")
        self.bob.get("/api/sync")

        response = self.alice.post("/api/files", data={
            "recipient": str(bob_id),
            "file": (BytesIO(b"shared content"), "team-notes.txt"),
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 201, response.get_json())
        file_id = response.get_json()["id"]

        download = self.bob.get("/api/files/%s/download" % file_id)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.data, b"shared content")
        download.close()
        self.assertEqual(self.alice.get("/api/files").get_json()[0]["sender_id"], alice_id)

        self.bob.post("/api/logout")
        alice_sync = self.alice.get("/api/sync").get_json()
        self.assertNotIn(bob_id, [user["id"] for user in alice_sync["online"]])
        offline_upload = self.alice.post("/api/files", data={
            "recipient": str(bob_id),
            "file": (BytesIO(b"offline"), "offline.txt"),
        }, content_type="multipart/form-data")
        self.assertEqual(offline_upload.status_code, 409)

        self.assertEqual(register(self.carol, "Carol").status_code, 201)
        self.assertEqual(self.carol.get("/api/files/%s/download" % file_id).status_code, 403)

    def test_shared_document_rejects_stale_edits(self):
        created = self.alice.post("/api/documents", json={
            "title": "Team-Notizen", "content": "Start"
        })
        self.assertEqual(created.status_code, 201)
        doc_id = created.get_json()["document"]["id"]
        self.assertEqual(self.bob.get("/api/documents/%s" % doc_id)
                         .get_json()["document"]["content"], "Start")

        saved = self.bob.patch("/api/documents/%s" % doc_id, json={
            "revision": 1, "content": "Änderung von Bobby"
        })
        self.assertEqual(saved.status_code, 200)
        conflict = self.alice.patch("/api/documents/%s" % doc_id, json={
            "revision": 1, "content": "Änderung von Alice"
        })
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.get_json()["latest"]["content"], "Änderung von Bobby")
        self.assertEqual(conflict.get_json()["latest"]["revision"], 2)

    def test_admin_can_manage_accounts_without_locking_out_last_admin(self):
        self.assertEqual(self.alice.get("/api/admin/users").status_code, 403)
        connection = sqlite3.connect(DB)
        self.assertTrue(bootstrap_admin(connection, "RootAdmin", "RootSecurePass123"))
        connection.commit()
        self.assertFalse(bootstrap_admin(connection, "OtherAdmin", "OtherSecurePass123"))
        connection.close()

        admin = app.test_client()
        self.assertEqual(admin.post("/api/login", json={
            "name": "RootAdmin", "pw": "RootSecurePass123"
        }).status_code, 200)
        self.assertEqual(admin.get("/api/me").get_json()["user"]["role"], "admin")
        bob_id = self.bob.get("/api/me").get_json()["user"]["id"]

        updated = admin.patch("/api/admin/users/%s" % bob_id, json={
            "name": "Bobby2", "password": "NewPassword123", "blocked": True
        })
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.get_json()["user"]["name"], "Bobby2")
        self.assertEqual(self.bob.get("/api/sync").status_code, 401)
        blocked_login = app.test_client()
        self.assertEqual(blocked_login.post("/api/login", json={
            "name": "Bobby2", "pw": "NewPassword123"
        }).status_code, 403)

        self.assertEqual(admin.patch("/api/admin/users/%s" % bob_id, json={
            "blocked": False
        }).status_code, 200)
        relogin = app.test_client()
        self.assertEqual(relogin.post("/api/login", json={
            "name": "Bobby2", "pw": "NewPassword123"
        }).status_code, 200)
        self.assertEqual(admin.patch("/api/admin/users/%s" % bob_id, json={
            "name": "Alice"
        }).status_code, 409)

        self.assertEqual(admin.patch("/api/admin/users/%s" % admin.get("/api/me").get_json()["user"]["id"],
                                     json={"role": "user"}).status_code, 409)
        self.assertEqual(admin.delete("/api/admin/users/%s" % admin.get("/api/me").get_json()["user"]["id"])
                         .status_code, 409)

        self.assertEqual(register(self.carol, "Carol").status_code, 201)
        carol_id = self.carol.get("/api/me").get_json()["user"]["id"]
        self.assertEqual(admin.patch("/api/admin/users/%s" % carol_id, json={
            "role": "admin"
        }).status_code, 200)
        self.assertEqual(admin.get("/api/admin/users").get_json()["stats"]["admins"], 2)
        self.assertEqual(admin.delete("/api/admin/users/%s" % carol_id).status_code, 200)
        self.assertNotIn("Carol", [u["name"] for u in admin.get("/api/admin/users").get_json()["users"]])


def tearDownModule():
    shutil.rmtree(TEST_DATA)


if __name__ == "__main__":
    unittest.main()
