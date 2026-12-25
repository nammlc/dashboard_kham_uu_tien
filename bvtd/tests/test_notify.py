"""Email báo admin khi có người mới đặt lịch: chỉ báo đơn THẬT, nội dung tối thiểu, không bao giờ làm hỏng việc đăng ký."""
import unittest
from unittest import mock

import services.notify as NT
from tests.helpers import A
from tests.test_register import RegisterBase

SUMMARY = {"name": "NGUYỄN VĂN AN", "birth_year": "1958", "phone": "0912345678", "exam_date": "22/10/2026",
           "exam_time": "08:30", "specialty": "Khám Nội tổng hợp"}


class ServiceTests(unittest.TestCase):
    def setUp(self):
        NT.reset_for_tests(); self.addCleanup(NT.reset_for_tests)

    def test_parse_addresses(self):
        self.assertEqual(NT.parse_addresses("A@x.vn, b@y.vn; a@x.vn  c@z.com"), ["a@x.vn", "b@y.vn", "c@z.com"])
        self.assertEqual(NT.parse_addresses("rác, @x.vn, a@, a b@c.vn, <x>@y.vn, Tên <ten@x.vn>"), ["b@c.vn", "ten@x.vn"])
        self.assertEqual(NT.parse_addresses(""), []); self.assertEqual(NT.parse_addresses(None), [])

    def test_explicit_recipients_win_over_admin_accounts(self):
        rows = [{"email": "admin@bv.vn", "is_active": True, "role": "admin"}]
        self.assertEqual(NT.recipients({"REG_NOTIFY_EMAILS": "boss@bv.vn"}, rows), ["boss@bv.vn"])

    def test_falls_back_to_active_admins_only(self):
        rows = [{"email": "a@bv.vn", "is_active": True, "role": "admin"},
                {"email": "off@bv.vn", "is_active": False, "role": "admin"},          # đã tắt
                {"email": "letan01", "is_active": True, "role": "viewer"},             # chỉ-xem (không có email)
                {"email": "view@bv.vn", "is_active": True, "role": "viewer"},          # chỉ-xem: không phải người nhận
                {"email": "old@bv.vn", "is_active": True}]                             # tài khoản cũ chưa có role → admin
        self.assertEqual(NT.recipients({}, rows), ["a@bv.vn", "old@bv.vn"])
        self.assertEqual(NT.recipients({}, []), [])

    def test_compose_is_minimal_and_safe(self):
        s, b = NT.compose(dict(SUMMARY, name="TRẦN\nBCC: x@evil.vn"), "https://quanly.bv.vn", "09:00 16/12/2026")
        self.assertNotIn("\n", s); self.assertNotIn("TRẦN", s); self.assertIn("22/10/2026", s)     # tiêu đề không có chữ người dùng nhập
        for need in ("0912345678", "1958", "22/10/2026 08:30", "Khám Nội tổng hợp", "09:00 16/12/2026", "https://quanly.bv.vn/benh-nhan"):
            self.assertIn(need, b)
        s, b = NT.compose(SUMMARY)
        self.assertNotIn("http", b); self.assertNotIn("Đăng ký lúc", b)                            # thiếu cấu hình thì bỏ link / giờ
        s, b = NT.compose(dict(SUMMARY, exam_time="", birth_year="", specialty=""))
        self.assertIn("Ngày giờ khám: 22/10/2026\n", b)

    def test_hourly_cap(self):
        with mock.patch.object(NT, "MAX_PER_HOUR", 3):
            self.assertEqual([NT.allow(now=1000 + i) for i in range(5)], [True, True, True, False, False])
            self.assertTrue(NT.allow(now=1000 + 3601))                                              # qua 1 giờ thì gửi lại được


class FlowTests(RegisterBase):
    def setUp(self):
        super().setUp()
        keys = ("SMTP_HOST", "SMTP_FROM", "SMTP_USER", "REG_NOTIFY", "REG_NOTIFY_EMAILS", "ADMIN_BASE_URL")
        old = {k: A.app.config.get(k) for k in keys}
        A.app.config.update(SMTP_HOST="smtp.example.com", SMTP_FROM="BV <no-reply@bv.vn>", REG_NOTIFY=True,
                            REG_NOTIFY_EMAILS="admin@bv.vn, boss@bv.vn", ADMIN_BASE_URL="https://quanly.bv.vn")
        self.addCleanup(lambda: A.app.config.update(old))
        NT.reset_for_tests(); self.addCleanup(NT.reset_for_tests)
        self.sent = []
        p = mock.patch.object(A, "_send_mail_many_async", lambda to, subject, body: self.sent.append((to, subject, body)))
        p.start(); self.addCleanup(p.stop)

    def test_email_sent_once_to_all_recipients_on_success(self):
        r = self.submit()
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/dang-ky/xong"))
        self.assertEqual(len(self.sent), 1)
        to, subject, body = self.sent[0]
        self.assertEqual(to, ["admin@bv.vn", "boss@bv.vn"])
        self.assertIn("22/10/2026", subject); self.assertNotIn("NGUYỄN", subject)
        for need in ("NGUYỄN VĂN AN", "0912345678", "1958", "22/10/2026 08:30", "https://quanly.bv.vn/benh-nhan"):
            self.assertIn(need, body)
        for private in ("Đau đầu", "chóng mặt"):                                                  # triệu chứng không đi qua email
            self.assertNotIn(private, body)

    def test_duplicate_or_failed_submissions_send_nothing(self):
        csrf = self.csrf()
        self.submit(csrf=csrf)
        self.submit(csrf=csrf)                                                                      # bấm gửi lần 2 cùng nội dung → "đã đăng ký"
        self.assertEqual(len(self.sent), 1)
        self.submit(full_name="")                                                                   # sai dữ liệu
        self.submit(csrf="sai")                                                                     # sai CSRF
        self.assertEqual(len(self.sent), 1)
        with mock.patch("services.registration.submit", return_value=(False, "lỗi ghi")):           # ghi dữ liệu thất bại → 503, không báo
            r = self.submit(full_name="LÊ VĂN B", phone="0988 111 222")
        self.assertEqual(r.status_code, 503); self.assertEqual(len(self.sent), 1)

    def test_every_new_registration_is_reported(self):
        self.submit(); self.submit(full_name="TRẦN THỊ BÌNH", phone="0987 654 321")
        self.assertEqual(len(self.sent), 2)
        self.assertIn("TRẦN THỊ BÌNH", self.sent[1][2])

    def test_can_be_switched_off_or_not_configured(self):
        A.app.config["REG_NOTIFY"] = False
        self.assertEqual(self.submit().status_code, 302); self.assertEqual(self.sent, [])
        A.app.config.update(REG_NOTIFY=True, SMTP_HOST="", SMTP_FROM="", SMTP_USER="")             # chưa cấu hình email
        self.assertEqual(self.submit(full_name="LÊ VĂN B", phone="0988 111 222").status_code, 302)
        self.assertEqual(self.sent, [])

    def test_falls_back_to_admin_accounts(self):
        A.app.config["REG_NOTIFY_EMAILS"] = ""
        store = mock.MagicMock()
        store.list.return_value = [{"email": "a@bv.vn", "is_active": True, "role": "admin"}, {"email": "x", "is_active": True, "role": "viewer"}]
        with mock.patch.object(A, "_admins", lambda: store):
            self.assertEqual(self.submit().status_code, 302)
        self.assertEqual(self.sent[0][0], ["a@bv.vn"])

    def test_no_recipients_is_harmless(self):
        A.app.config["REG_NOTIFY_EMAILS"] = ""
        store = mock.MagicMock(); store.list.return_value = []
        with mock.patch.object(A, "_admins", lambda: store):
            self.assertEqual(self.submit().status_code, 302)
        self.assertEqual(self.sent, [])

    def test_failures_never_break_the_registration(self):
        A.app.config["REG_NOTIFY_EMAILS"] = ""
        with mock.patch.object(A, "_admins", side_effect=RuntimeError("DB sập")):
            r = self.submit()
        self.assertEqual(r.status_code, 302); self.assertEqual(len(self.rows()), 1)                 # đơn vẫn được ghi
        A.app.config["REG_NOTIFY_EMAILS"] = "admin@bv.vn"
        with mock.patch.object(A, "_send_mail_many_async", side_effect=RuntimeError("SMTP sập")):
            r = self.submit(full_name="LÊ VĂN B", phone="0988 111 222")
        self.assertEqual(r.status_code, 302); self.assertEqual(len(self.rows()), 2)

    def test_flood_cannot_flood_the_inbox(self):
        with mock.patch.object(NT, "MAX_PER_HOUR", 2):
            for i in range(4):
                self.assertEqual(self.submit(full_name=f"NGUYỄN VĂN {'ABCD'[i]}", phone=f"09123456{i}0").status_code, 302)
        self.assertEqual((len(self.sent), len(self.rows())), (2, 4))                                # đơn vẫn ghi đủ, email bị chặn bớt


class AsyncSenderTests(unittest.TestCase):
    def test_each_recipient_gets_own_mail_and_one_failure_does_not_stop_others(self):
        calls = []

        def fake_send(cfg, to, subject, body):
            calls.append(to)
            if to == "hong@bv.vn":
                raise A.MAIL.MailError("hỏng")

        class Inline:                                                                               # chạy luồng nền ngay tại chỗ
            def __init__(self, target, daemon=None): self.target = target
            def start(self): self.target()
        with mock.patch.object(A.MAIL, "send", fake_send), mock.patch.object(A.threading, "Thread", Inline):
            A._send_mail_many_async(["a@bv.vn", "hong@bv.vn", "c@bv.vn"], "s", "b")
        self.assertEqual(calls, ["a@bv.vn", "hong@bv.vn", "c@bv.vn"])


if __name__ == "__main__":
    unittest.main()
