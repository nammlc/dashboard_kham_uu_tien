"""Phân quyền: tài khoản CHỈ-XEM (viewer) chỉ xem được Báo cáo + Danh sách bệnh nhân, đăng nhập chỉ cần tên + mật khẩu;
admin tạo/sửa tài khoản chỉ-xem. Bất biến quan trọng:
  • mọi đường dẫn ngoài danh sách cho phép đều bị chặn với tài khoản chỉ-xem (quét TOÀN BỘ route, kể cả route thêm sau này);
  • không ai ngoài admin tạo/sửa được tài khoản, và không sửa được tài khoản admin qua trang quản lý;
  • tài khoản cũ (chưa có cột role) vẫn là admin; tắt/đổi mật khẩu là đăng xuất ngay; dò mật khẩu bị chặn."""
import re
import time
import unittest
from unittest import mock

from services import admin_users as ADM
from tests.helpers import A, AppTestCase
from tests.sqlite_pool import Pool, SCHEMA_PATH
from tests.test_google_login import _real_flask_login
from tests.test_sms import Base

ADMIN = "admin@bvtd.vn"
ADMIN_PW = "admin-mat-khau-1"


# ── Bảng admin_users thật (dịch từ schema.sql sang SQLite) + lớp AdminUsers thật ──
def make_store() -> "ADM.AdminUsers":
    pool = Pool()
    txt = open(SCHEMA_PATH, encoding="utf-8").read()
    i = txt.index("CREATE TABLE IF NOT EXISTS admin_users")
    block = txt[i: txt.index("\n);", i) + 3]
    assert "role" in block, "schema.sql: bảng admin_users thiếu cột role"
    block = "\n".join(l.split("--")[0] for l in block.splitlines())
    block = re.sub(r"BIGSERIAL\s+PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT", block).replace("now()", "CURRENT_TIMESTAMP")
    pool.raw.executescript(block)
    for col in ("totp_secret TEXT NOT NULL DEFAULT ''", "totp_enabled_at TEXT", "totp_last_step INTEGER NOT NULL DEFAULT 0"):
        pool.raw.execute("ALTER TABLE admin_users ADD COLUMN " + col)
    pool.raw.create_function("now", 0, lambda: "2026-12-15 08:00:00")

    class Store(ADM.AdminUsers):
        def __init__(self):
            self.pool = pool

        def _one(self, sql, args=()):
            with self.pool.connection() as c:
                r = c.execute(sql, args).fetchone()
                return dict(r) if r else None

        def _all(self, sql, args=()):
            with self.pool.connection() as c:
                return [dict(r) for r in c.execute(sql, args).fetchall()]

    s = Store()
    s.add(ADMIN, ADMIN_PW, "Quản trị")
    return s


# ═══════════ 1. Dịch vụ tài khoản ═══════════
class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.s = make_store()

    def test_existing_accounts_are_admin_by_default(self):
        self.assertEqual(self.s.get(ADMIN)["role"], "admin")

    def test_add_viewer_and_verify(self):
        self.assertTrue(self.s.add_viewer("NguyenVanA", "Nguyễn Văn A", "matkhau-1"))
        u = self.s.get("nguyenvana")
        self.assertEqual((u["role"], u["name"]), ("viewer", "Nguyễn Văn A"))
        self.assertNotIn("matkhau-1", u["password_hash"])                           # chỉ lưu bản băm
        self.assertEqual(self.s.verify("nguyenvana", "matkhau-1")["email"], "nguyenvana")
        self.assertIsNone(self.s.verify("nguyenvana", "sai-mat-khau"))
        self.assertFalse(self.s.add_viewer("nguyenvana", "Trùng", "matkhau-2"))      # trùng tên đăng nhập

    def test_username_and_password_rules(self):
        for bad in ("ab", "Nguyen Van A", "a@b.vn", "ten-có-dấu", "-abc", "x" * 31, ""):
            with self.assertRaises(ValueError, msg=bad):
                self.s.add_viewer(bad, "A", "matkhau-1")
        with self.assertRaises(ValueError):
            self.s.add_viewer("hople", "A", "ngan")
        for ok in ("abc", "a.b-c_d", "nv01", "x" * 30):
            self.assertTrue(self.s.add_viewer(ok, "A", "matkhau-1"), ok)

    def test_update_viewer_never_touches_admins(self):
        self.s.add_viewer("nv1", "Cũ", "matkhau-1")
        before = self.s.get(ADMIN)
        self.assertFalse(self.s.update_viewer(ADMIN, name="Bị sửa", password="hacked-pw-1", active=False))   # admin: không đụng tới
        self.assertEqual(self.s.get(ADMIN), before)
        self.assertTrue(self.s.update_viewer("nv1", name="Mới", password="matkhau-2", active=False))
        u = self.s.get("nv1")
        self.assertEqual(u["name"], "Mới")
        self.assertIsNone(self.s.verify("nv1", "matkhau-2"))                          # đã tắt → không đăng nhập được
        self.s.update_viewer("nv1", active=True)
        self.assertIsNotNone(self.s.verify("nv1", "matkhau-2")); self.assertIsNone(self.s.verify("nv1", "matkhau-1"))
        self.s.update_viewer("nv1", password="")                                      # mật khẩu trống = giữ nguyên
        self.assertIsNotNone(self.s.verify("nv1", "matkhau-2"))
        with self.assertRaises(ValueError):
            self.s.update_viewer("nv1", name="  ")

    def test_lists_only_viewers(self):
        self.s.add_viewer("nv1", "A", "matkhau-1"); self.s.add_viewer("nv2", "B", "matkhau-1")
        self.assertEqual([u["email"] for u in self.s.list_viewers()], ["nv1", "nv2"])
        self.assertIsNone(self.s.get_viewer(ADMIN))
        self.assertEqual({u["email"]: u["role"] for u in self.s.list()}, {ADMIN: "admin", "nv1": "viewer", "nv2": "viewer"})


# ═══════════ 2. Cổng phân quyền: quét TOÀN BỘ route ═══════════
def fake_user(role=None, email="viewer1"):
    d = {"is_authenticated": True, "name": "v", "email": email, "picture": ""}
    if role:
        d["role"] = role
    return type("U", (), d)()


class GuardTests(AppTestCase, Base):
    def setUp(self):
        AppTestCase.setUp(self); Base.setUp(self)
        p = mock.patch("services.sheets.USE_POSTGRES", True); p.start(); self.addCleanup(p.stop)
        self.events = []
        p = mock.patch.object(A, "_log", lambda ev, **kw: self.events.append((ev, kw))); p.start(); self.addCleanup(p.stop)
        with self.client.session_transaction() as s:
            s["csrf"] = "tok"; s["last_active"] = time.time()

    def as_viewer(self):
        A.current_user = fake_user("viewer")

    def test_whitelist_names_are_real_endpoints(self):
        eps = {r.endpoint for r in A.app.url_map.iter_rules()}
        self.assertEqual(sorted(A.VIEWER_ENDPOINTS - eps), [])                        # gõ sai tên → không ai biết là đang mở/đóng nhầm

    def test_viewer_cannot_reach_anything_outside_the_whitelist(self):
        self.as_viewer(); blocked = []
        for rule in A.app.url_map.iter_rules():
            if rule.endpoint in A.VIEWER_ENDPOINTS:
                continue
            path = re.sub(r"<\w+:\w+>|<\w+>", lambda m: "1" if m.group(0).startswith("<int:") else "x", str(rule))
            method = "GET" if "GET" in rule.methods else "POST"
            r = self.client.open(path, method=method, data={"csrf": "tok"} if method == "POST" else None)
            self.assertIn(r.status_code, (302, 403), f"{method} {path} ({rule.endpoint}) → {r.status_code}")
            if r.status_code == 302:
                self.assertTrue(r.headers["Location"].endswith("/benh-nhan"), f"{path} → {r.headers['Location']}")
            blocked.append(rule.endpoint)
        self.assertGreater(len(blocked), 45)                                          # có quét thật, không rỗng
        for must in ("patient_edit", "patient_delete", "patient_new", "api_update_status", "import_excel", "import_confirm",
                     "reconcile_page", "reconcile_apply", "sms_index", "sms_compose", "sms_event_unlock", "report_csv",
                     "patient_history", "access_log", "users_page", "user_create", "user_edit", "dashboard", "upcoming", "refresh_cache"):
            self.assertIn(must, blocked)

    def test_viewer_sees_list_and_report(self):
        self.as_viewer()
        for path in ("/benh-nhan", "/bao-cao"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.post("/api/keepalive").status_code, 200)

    def test_viewer_pages_hide_controls_and_menu(self):
        self.as_viewer()
        hrefs = lambda html: re.findall(r'href="([^"]+)"', html)
        for path in ("/benh-nhan", "/bao-cao"):
            html = self.client.get(path).get_data(as_text=True)
            bad = [h for h in hrefs(html) if re.match(r"/(import|doi-chieu|sms|nhat-ky|quan-ly|lich-kham|refresh|tai-khoan|benh-nhan/(them|\d))|/bao-cao/csv", h)]
            self.assertEqual(bad, [], path)
            self.assertNotIn("Thêm bệnh nhân", html); self.assertNotIn("Tài khoản &amp; bảo mật", html)
        menu = hrefs(self.client.get("/benh-nhan").get_data(as_text=True))
        self.assertIn("/benh-nhan", menu); self.assertIn("/bao-cao", menu)
        # admin thì vẫn đủ
        A.current_user = fake_user(None, "t@x.vn")
        html = self.client.get("/benh-nhan").get_data(as_text=True)
        self.assertIn("Thêm bệnh nhân", html)
        for h in ("/import", "/doi-chieu", "/nhat-ky", "/quan-ly/tai-khoan", "/lich-kham"):
            self.assertIn(h, hrefs(html))

    def test_viewer_cannot_delete_or_edit_patients(self):
        pid = Base_create_patient()
        self.as_viewer()
        self.assertEqual(self.client.post(f"/benh-nhan/{pid}/xoa", data={"csrf": "tok"}).status_code, 403)
        self.assertEqual(self.client.post(f"/benh-nhan/{pid}/sua", data={"csrf": "tok", "full_name": "BỊ SỬA"}).status_code, 403)
        from services import patient_db as PD
        p = PD.get_patient(pid)
        self.assertIsNotNone(p); self.assertEqual(p["full_name"], "TRẦN VĂN QUỲNH")
        self.assertTrue(any(e == "forbidden" for e, _ in self.events))

    def test_json_clients_get_403_json(self):
        self.as_viewer()
        r = self.client.post("/api/status", data={"csrf": "tok"}, headers={"X-Requested-With": "fetch", "Accept": "application/json"})
        self.assertEqual((r.status_code, r.get_json()["ok"]), (403, False))

    def test_dashboard_redirects_quietly_to_the_list(self):
        self.as_viewer()
        r = self.client.get("/")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/benh-nhan"))
        self.assertNotIn("chỉ được xem", self.client.get("/benh-nhan").get_data(as_text=True))    # không báo lỗi vô cớ

    def test_unknown_or_missing_role_defaults(self):
        A.current_user = fake_user(None, "old@x.vn")                                 # tài khoản cũ chưa có role → admin
        self.assertEqual(self.client.get("/import").status_code, 200)
        A.current_user = fake_user("lạ")                                             # vai trò lạ → bị hạn chế (không phải admin)
        self.assertEqual(self.client.get("/import").status_code, 302)


def Base_create_patient():
    from services import patient_db as PD
    return PD.create_patient({"full_name": "TRẦN VĂN QUỲNH", "exam_date": "2026-10-21", "birth_year": "1960"}, "t@x.vn")


# ═══════════ 3. Đăng nhập thật (flask_login thật) ═══════════
@unittest.skipUnless(_real_flask_login(), "flask_login là bản giả trong môi trường test")
class LoginTests(AppTestCase):
    def setUp(self):
        super().setUp()
        A.current_user = _real_flask_login().current_user
        keys = ("LOGIN_DISABLED", "TWO_FACTOR_ENABLED")
        old = {k: A.app.config.get(k) for k in keys}
        A.app.config.update(LOGIN_DISABLED=False, TWO_FACTOR_ENABLED=True)
        self.addCleanup(lambda: A.app.config.update(old))
        self.store, self.events = make_store(), []
        self.store.add_viewer("letan01", "Lễ tân 01", "matkhau-letan")
        for lim in (A._login_limiter, A._login_ip_limiter, A._otp_limiter):
            lim.reset(); self.addCleanup(lim.reset)
        for p in (mock.patch.object(A, "_admins", lambda: self.store),
                  mock.patch.object(A, "_log", lambda ev, **kw: self.events.append((ev, kw)))):
            p.start(); self.addCleanup(p.stop)

    def login(self, user="letan01", pw="matkhau-letan", **q):
        return self.client.post("/login", data={"email": user, "password": pw}, query_string=q)

    def logged_in(self):
        return self.client.get("/api/session-status").status_code == 200

    def test_viewer_logs_in_with_username_and_password_only(self):
        r = self.login()
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/benh-nhan"))   # không qua OTP dù 2 bước đang bật, vào thẳng danh sách
        self.assertTrue(self.logged_in())
        self.assertEqual([kw["detail"] for e, kw in self.events if e == "login_ok"], ["Tên đăng nhập + mật khẩu"])
        self.assertEqual(self.client.get("/benh-nhan").status_code, 200)
        self.assertEqual(self.client.get("/bao-cao").status_code, 200)
        for path in ("/import", "/sms", "/doi-chieu", "/nhat-ky", "/quan-ly/tai-khoan", "/tai-khoan", "/lich-kham"):
            r = self.client.get(path)
            self.assertEqual((r.status_code, r.headers["Location"]), (302, "/benh-nhan"), path)
        self.assertEqual(self.client.get("/").headers["Location"], "/benh-nhan")

    def test_login_form_accepts_a_username(self):
        html = self.client.get("/login").get_data(as_text=True)
        self.assertIn('type="text" name="email"', html); self.assertNotIn('type="email"', html)

    def test_admin_login_is_unchanged_and_still_needs_otp(self):
        r = self.login(ADMIN, ADMIN_PW)
        self.assertTrue(r.headers["Location"].endswith("/login/2fa"), r.headers["Location"])
        self.assertFalse(self.logged_in())

    def test_wrong_password_and_lockout(self):
        r = self.login(pw="sai")
        self.assertEqual(r.status_code, 200); self.assertFalse(self.logged_in())
        for _ in range(7):
            self.login(pw="sai")
        r = self.login()                                                              # đã sai 8 lần → ngay cả mật khẩu ĐÚNG cũng bị chặn tạm
        self.assertEqual(r.status_code, 429); self.assertFalse(self.logged_in())
        self.assertEqual(self.login(ADMIN, ADMIN_PW).status_code, 302)                # tài khoản khác không bị ảnh hưởng

    def test_correct_login_resets_the_counter(self):
        for _ in range(5):
            self.login(pw="sai")
        self.assertEqual(self.login().status_code, 302)
        self.client.get("/logout")
        for _ in range(5):
            self.login(pw="sai")
        self.assertEqual(self.login().status_code, 302)

    def test_disabling_or_resetting_password_logs_the_viewer_out(self):
        self.login(); self.assertTrue(self.logged_in())
        self.store.update_viewer("letan01", active=False)
        self.assertFalse(self.logged_in())
        self.assertEqual(self.login().status_code, 200)                               # tắt rồi thì không vào lại được
        self.store.update_viewer("letan01", active=True)
        self.assertEqual(self.login().status_code, 302)
        self.store.update_viewer("letan01", password="matkhau-moi-1")                 # đặt lại mật khẩu → mọi phiên cũ mất hiệu lực
        self.assertFalse(self.logged_in())
        self.assertEqual(self.login(pw="matkhau-letan").status_code, 200)
        self.assertEqual(self.login(pw="matkhau-moi-1").status_code, 302)

    def test_role_change_takes_effect_on_the_next_request(self):
        self.login(); self.assertEqual(self.client.get("/import").status_code, 302)
        self.store._write("UPDATE admin_users SET role = 'admin' WHERE email = 'letan01'")
        self.assertEqual(self.client.get("/import").status_code, 200)

    def test_forgot_password_email_is_never_sent_to_a_username(self):
        with self.client.session_transaction() as s:
            s["csrf"] = "tok"
        sent = []
        with mock.patch.object(A, "_mail_enabled", lambda: True), mock.patch.object(A, "_send_mail_async", lambda *a, **k: sent.append(a)):
            self.client.post("/quen-mat-khau", data={"csrf": "tok", "action": "email", "email": "letan01"})
            self.assertEqual(sent, [])
            self.client.post("/quen-mat-khau", data={"csrf": "tok", "action": "email", "email": ADMIN})
            self.assertEqual(len(sent), 1)                                            # admin vẫn nhận được


# ═══════════ 4. Trang quản lý tài khoản (admin) ═══════════
class ManageTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.store, self.events = make_store(), []
        for p in (mock.patch.object(A, "_admins", lambda: self.store),
                  mock.patch.object(A, "_log", lambda ev, **kw: self.events.append((ev, kw)))):
            p.start(); self.addCleanup(p.stop)
        with self.client.session_transaction() as s:
            s["csrf"] = "tok"; s["last_active"] = time.time()

    def create(self, **over):
        d = {"csrf": "tok", "username": "nguyenvana", "name": "Nguyễn Văn A", "password": "matkhau-1"}
        d.update(over)
        return self.client.post("/quan-ly/tai-khoan/them", data=d)

    def test_create_account(self):
        r = self.create(username="NguyenVanA")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/quan-ly/tai-khoan"))
        u = self.store.get_viewer("nguyenvana")
        self.assertEqual((u["name"], u["is_active"]), ("Nguyễn Văn A", 1))
        self.assertIsNotNone(self.store.verify("nguyenvana", "matkhau-1"))
        html = self.client.get("/quan-ly/tai-khoan").get_data(as_text=True)
        self.assertIn("nguyenvana", html); self.assertNotIn(ADMIN, html)              # chỉ liệt kê tài khoản chỉ-xem
        ev = [kw["detail"] for e, kw in self.events if e == "user_create"]
        self.assertEqual(len(ev), 1); self.assertNotIn("matkhau-1", ev[0])           # nhật ký không chứa mật khẩu

    def test_create_validation_errors_keep_the_form(self):
        cases = [({"username": "ab"}, "Tên đăng nhập gồm 3–30"), ({"username": "a b c"}, "Tên đăng nhập gồm 3–30"),
                 ({"username": "a@b.vn"}, "Tên đăng nhập gồm 3–30"), ({"password": "123"}, "ít nhất 8 ký tự")]
        for over, msg in cases:
            r = self.create(**over)
            self.assertEqual(r.status_code, 200, over)
            self.assertIn(msg, r.get_data(as_text=True))
        self.create()
        r = self.create()
        self.assertIn("đã tồn tại", r.get_data(as_text=True))
        self.assertIn('value="nguyenvana"', r.get_data(as_text=True))                  # giữ lại những gì đã gõ
        self.assertEqual(self.create(csrf="sai").status_code, 400)
        self.assertEqual(len(self.store.list_viewers()), 1)

    def test_edit_account(self):
        self.create()
        page = self.client.get("/quan-ly/tai-khoan/nguyenvana/sua").get_data(as_text=True)
        self.assertIn("Nguyễn Văn A", page); self.assertIn('name="password"', page)
        r = self.client.post("/quan-ly/tai-khoan/nguyenvana/sua", data={"csrf": "tok", "name": "Nguyễn Văn B", "password": "", "active": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.store.get("nguyenvana")["name"], "Nguyễn Văn B")
        self.assertIsNotNone(self.store.verify("nguyenvana", "matkhau-1"))           # mật khẩu trống = giữ nguyên
        self.client.post("/quan-ly/tai-khoan/nguyenvana/sua", data={"csrf": "tok", "name": "Nguyễn Văn B", "password": "matkhau-moi", "active": "1"})
        self.assertIsNone(self.store.verify("nguyenvana", "matkhau-1")); self.assertIsNotNone(self.store.verify("nguyenvana", "matkhau-moi"))
        self.client.post("/quan-ly/tai-khoan/nguyenvana/sua", data={"csrf": "tok", "name": "Nguyễn Văn B"})     # bỏ tick = tắt
        self.assertIsNone(self.store.verify("nguyenvana", "matkhau-moi"))
        details = [kw["detail"] for e, kw in self.events if e == "user_edit"]
        self.assertEqual(len(details), 3)
        self.assertIn("đặt lại mật khẩu", details[1]); self.assertTrue(all("matkhau" not in d for d in details))
        r = self.client.post("/quan-ly/tai-khoan/nguyenvana/sua", data={"csrf": "tok", "name": "  ", "active": "1"})
        self.assertEqual(r.status_code, 200); self.assertIn("không được để trống", r.get_data(as_text=True))
        self.assertEqual(self.client.post("/quan-ly/tai-khoan/nguyenvana/sua", data={"name": "x"}).status_code, 400)   # thiếu CSRF

    def test_cannot_edit_admin_accounts_through_this_page(self):
        before = self.store.get(ADMIN)
        r = self.client.get(f"/quan-ly/tai-khoan/{ADMIN}/sua")
        self.assertEqual(r.status_code, 302)
        r = self.client.post(f"/quan-ly/tai-khoan/{ADMIN}/sua", data={"csrf": "tok", "name": "Bị sửa", "password": "hacked-pw-1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.store.get(ADMIN), before)

    def test_viewers_cannot_manage_accounts(self):
        self.create()
        A.current_user = fake_user("viewer", "nguyenvana")
        before = self.store.list_viewers()
        for method, path, data in (("GET", "/quan-ly/tai-khoan", None), ("POST", "/quan-ly/tai-khoan/them", {"csrf": "tok", "username": "hack", "name": "x", "password": "matkhau-1"}),
                                   ("POST", "/quan-ly/tai-khoan/nguyenvana/sua", {"csrf": "tok", "name": "x", "password": "hacked-pw-1"})):
            r = self.client.open(path, method=method, data=data)
            self.assertIn(r.status_code, (302, 403), path)
        self.assertEqual(self.store.list_viewers(), before)
        self.assertIsNotNone(self.store.verify("nguyenvana", "matkhau-1"))


if __name__ == "__main__":
    unittest.main()
