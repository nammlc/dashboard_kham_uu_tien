"""YourSales: gửi từng tin qua API (giả lập HTTP — KHÔNG gọi mạng, KHÔNG gửi tin thật), phân loại lỗi, webhook trạng thái."""
import time
import unittest
from unittest import mock

import requests

from services import sms as SMS, yoursales as YS
from tests.helpers import A, AppTestCase
from tests.test_sms import Base


class FakeResp:
    def __init__(self, code, data=None, text=""):
        self.status_code, self._data, self.text = code, data, text or str(data or "")

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeSession:
    def __init__(self, result):
        self.result, self.calls = result, []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def provider(result):
    return YS.YourSalesProvider(session=FakeSession(result))


class Unit(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict("os.environ", {"YOURSALES_API_KEY": "KEY123", "YOURSALES_BASE_URL": "https://api.yoursales.vn"})
        p.start(); self.addCleanup(p.stop)

    def test_msisdn(self):
        self.assertEqual(YS.to_msisdn("0912345678"), "84912345678")
        self.assertEqual(YS.to_msisdn("84912345678"), "84912345678")
        self.assertEqual(YS.to_msisdn("091 234 5678"), "84912345678")

    def test_request_shape_and_success(self):
        pr = provider(FakeResp(200, {"message": "Thành công", "msg_id": "abc-1", "status": "200"}))
        r = pr.send("0912345678", "Xin chao", "BvdkTamDuc", "7#retry")
        self.assertEqual((r.ok, r.msg_id), (True, "abc-1"))
        c = pr.session.calls[0]
        self.assertEqual(c["url"], "https://api.yoursales.vn/api/public/sms/send")
        self.assertEqual(c["json"], {"phone": "84912345678", "msg": "Xin chao", "brand": "BvdkTamDuc", "tracking_id": "7-retry"})
        self.assertEqual(c["headers"]["Authorization"], "Basic KEY123")

    def test_basic_prefix_not_doubled_and_nested_msg_id(self):
        with mock.patch.dict("os.environ", {"YOURSALES_API_KEY": "Basic KEY123"}):
            pr = provider(FakeResp(201, {"message": "ok", "data": {"msg_id": "n-1"}}))
            self.assertEqual(pr.send("0912345678", "x", "B", "1").msg_id, "n-1")
            self.assertEqual(pr.session.calls[0]["headers"]["Authorization"], "Basic KEY123")

    def test_missing_key_is_permanent_error(self):
        with mock.patch.dict("os.environ", {"YOURSALES_API_KEY": ""}):
            r = provider(FakeResp(200, {})).send("0912345678", "x", "B", "1")
            self.assertFalse(r.ok); self.assertFalse(r.retryable)

    def test_error_classification(self):
        self.assertTrue(provider(requests.ConnectionError("x")).send("0912345678", "x", "B", "1").retryable)       # chưa tới máy chủ → thử lại
        self.assertTrue(provider(FakeResp(429, {"message": "slow"})).send("0912345678", "x", "B", "1").retryable)
        r = provider(FakeResp(400, {"message": "Brandname không tồn tại"})).send("0912345678", "x", "B", "1")
        self.assertEqual((r.ok, r.retryable), (False, False)); self.assertIn("Brandname", r.error)
        r = provider(FakeResp(401, {"message": "bad key"})).send("0912345678", "x", "B", "1")
        self.assertEqual((r.ok, r.retryable), (False, False))
        for bad in (requests.ReadTimeout("t"), FakeResp(500, {"message": "boom"}), FakeResp(200, {"message": "ok"})):   # không rõ → unknown
            with self.assertRaises(YS.YourSalesUncertain):
                provider(bad).send("0912345678", "x", "B", "1")


class Queue(Base):
    """Chạy qua process_queue thật để chắc chắn: lỗi không rõ → `unknown`, KHÔNG tự gửi lại."""

    def setUp(self):
        super().setUp()
        p = mock.patch.dict("os.environ", {"SMS_PROVIDER": "yoursales", "YOURSALES_API_KEY": "KEY123"})
        p.start(); self.addCleanup(p.stop)
        self.enable()

    def make_campaign(self):
        rec = {"patient_id": None, "name": "Nguyễn Văn An", "phone": "0912345678", "exam_date": __import__("datetime").date(2026, 11, 18), "exam_time": "08:30"}
        with SMS.PD._conn() as c:
            cid, _ = SMS.create_campaign(c, kind="test", name="t", body=SMS.DEFAULT_APPOINTMENT_TEMPLATE, eligible=[rec], skipped=[], created_by="t")
        return cid

    def run_with(self, result):
        sess = FakeSession(result)
        with mock.patch.object(YS.requests, "Session", lambda: sess):
            return SMS.process_queue(limit=10), sess

    def test_success_stores_provider_id(self):
        self.make_campaign()
        out, sess = self.run_with(FakeResp(200, {"msg_id": "m-9"}))
        self.assertEqual(out["sent"], 1)
        m = self.msgs()[0]
        self.assertEqual((m["status"], m["provider_msg_id"]), ("sent", "m-9"))
        self.assertEqual(sess.calls[0]["json"]["brand"], "BvdkTamDuc")

    def test_timeout_becomes_unknown_and_is_not_resent(self):
        self.make_campaign()
        self.run_with(requests.ReadTimeout("t"))
        self.assertEqual(self.msgs()[0]["status"], "unknown")
        out, sess = self.run_with(FakeResp(200, {"msg_id": "x"}))
        self.assertEqual(sess.calls, []); self.assertEqual(self.msgs()[0]["status"], "unknown")

    def test_connection_error_retries_then_gives_up(self):
        self.make_campaign()
        for _ in range(3):
            self.run_with(requests.ConnectionError("down"))
        self.assertEqual(self.msgs()[0]["status"], "failed")

    def test_delivery_webhook_logic(self):
        self.make_campaign(); self.run_with(FakeResp(200, {"msg_id": "m-1"}))
        self.assertEqual(SMS.apply_delivery_status("m-1", "success"), 1)
        self.assertEqual(self.msgs()[0]["status"], "delivered")
        self.assertEqual(SMS.apply_delivery_status("không-có", "success"), 0)
        self.assertEqual(SMS.apply_delivery_status("m-1", "weird"), 0)

    def test_delivery_failed_status(self):
        self.make_campaign(); self.run_with(FakeResp(200, {"msg_id": "m-2"}))
        SMS.apply_delivery_status("m-2", "failed", "103")
        m = self.msgs()[0]; self.assertEqual(m["status"], "failed"); self.assertIn("103", m["error"])


class Webhook(AppTestCase, Base):
    def setUp(self):
        AppTestCase.setUp(self); Base.setUp(self)

    def test_webhook_needs_token(self):
        A.app.config["YOURSALES_WEBHOOK_TOKEN"] = ""
        self.assertEqual(self.client.get("/sms/webhook/yoursales?msg_id=a&status=success").status_code, 404)
        A.app.config["YOURSALES_WEBHOOK_TOKEN"] = "s3cret"
        self.assertEqual(self.client.get("/sms/webhook/yoursales?msg_id=a&status=success&token=sai").status_code, 403)
        r = self.client.get("/sms/webhook/yoursales?msg_id=a&status=success&token=s3cret")
        self.assertEqual((r.status_code, r.get_json()["ok"]), (200, True))


if __name__ == "__main__":
    unittest.main()


class Diagnosis(Base):
    def make(self):
        rec = {"patient_id": None, "name": "An", "phone": "0912345678", "exam_date": __import__("datetime").date(2026, 11, 18), "exam_time": ""}
        with SMS.PD._conn() as c:
            SMS.create_campaign(c, kind="test", name="t", body=SMS.DEFAULT_APPOINTMENT_TEMPLATE, eligible=[rec], skipped=[], created_by="t")

    def test_reasons(self):
        self.assertEqual(SMS.queue_diagnosis(), {"waiting": 0, "reason": None})
        self.make()
        self.assertIn("TẮT", SMS.queue_diagnosis()["reason"])                       # công tắc tắt
        self.enable()
        self.assertIsNone(SMS.queue_diagnosis()["reason"])
        SMS.set_setting("daily_cap", "0", "t")
        self.assertIn("hạn mức", SMS.queue_diagnosis()["reason"])

    def test_drain_sends_sandbox(self):
        self.make(); self.enable()
        self.assertEqual(SMS.process_queue()["sent"], 1)
        self.assertEqual(SMS.queue_diagnosis()["waiting"], 0)


class DrainRoute(AppTestCase, Base):
    def setUp(self):
        AppTestCase.setUp(self); Base.setUp(self)
        A.app.config.update(SMS_HOTLINE="02373 123 456", SMS_BRANDNAME="BvdkTamDuc", SMS_PROVIDER="sandbox", SMS_ADMIN_EMAILS="t@x.vn")
        with self.client.session_transaction() as s:
            s["csrf"] = "tok"; s["last_active"] = time.time()

    def test_drain_button_reports_switch_off_then_sends(self):
        rec = {"patient_id": None, "name": "An", "phone": "0912345678", "exam_date": __import__("datetime").date(2026, 11, 18), "exam_time": ""}
        with SMS.PD._conn() as c:
            SMS.create_campaign(c, kind="test", name="t", body=SMS.DEFAULT_APPOINTMENT_TEMPLATE, eligible=[rec], skipped=[], created_by="t")
        html = self.client.get("/sms").get_data(as_text=True)
        self.assertIn("1 tin đang chờ gửi", html); self.assertIn("TẮT", html)
        r = self.client.post("/sms/gui-ngay", data={"csrf": "tok"}, follow_redirects=True)
        self.assertIn("Công tắc gửi SMS đang TẮT", r.get_data(as_text=True))
        self.enable()
        r = self.client.post("/sms/gui-ngay", data={"csrf": "tok"}, follow_redirects=True)
        self.assertIn("Đã gửi 1", r.get_data(as_text=True))


# ═══════════ Đợt khám lưu động: phân trang, trang lịch sử riêng, khoá / mở khoá (mật khẩu + OTP) ═══════════
import datetime as _dt


def _mk_event(name, locked=False, day=1):
    eid = SMS.create_event(name, "dan", _dt.date(2026, 12, day), "07:30", "Trạm y tế", "", "t@x.vn")
    if locked:
        SMS.lock_event(eid, "t@x.vn")
    return eid


class EventPagesAndLock(AppTestCase, Base):
    def setUp(self):
        AppTestCase.setUp(self); Base.setUp(self)
        A.app.config.update(SMS_HOTLINE="02373 123 456", SMS_BRANDNAME="BvdkTamDuc", SMS_PROVIDER="sandbox", SMS_ADMIN_EMAILS="t@x.vn")
        with self.client.session_transaction() as s:
            s["csrf"] = "tok"; s["last_active"] = time.time()

    def test_events_paginated_10_per_page_and_history_is_separate(self):
        for i in range(23):
            _mk_event(f"Đợt số {i:02d}", day=1 + i % 28)
        p1 = self.client.get("/sms/su-kien").get_data(as_text=True)
        self.assertEqual(p1.count("Soạn tin</a>"), 10)
        self.assertIn("23 đợt · trang 1/3", p1)
        self.assertNotIn("Các lần gửi tin khám lưu động gần đây", p1)           # đã tách sang trang riêng
        self.assertEqual(self.client.get("/sms/su-kien?trang=3").get_data(as_text=True).count("Soạn tin</a>"), 3)
        self.assertIn("trang 3/3", self.client.get("/sms/su-kien?trang=999").get_data(as_text=True))   # trang quá lớn → trang cuối
        self.assertIn("trang 1/3", self.client.get("/sms/su-kien?trang=abc").get_data(as_text=True))
        h = self.client.get("/sms/su-kien/lich-su")
        self.assertEqual(h.status_code, 200)
        self.assertIn("Lịch sử gửi tin khám lưu động", h.get_data(as_text=True))

    def test_lock_blocks_campaign_and_holds_queue(self):
        eid = _mk_event("Khám Trường Văn")
        rec = {"patient_id": None, "contact_id": None, "name": "An", "phone": "0912345678", "exam_date": _dt.date(2026, 12, 12), "exam_time": ""}
        with SMS.PD._conn() as c:
            cid, _ = SMS.create_campaign(c, kind="mobile", name="t", body="Xin chao {ten}", eligible=[rec], skipped=[], created_by="t", event_id=eid)
        self.enable()
        self.assertTrue(SMS.lock_event(eid, "t@x.vn"))
        self.assertFalse(SMS.lock_event(eid, "t@x.vn"))                                   # khoá lần 2: không đổi gì
        self.assertEqual(SMS.process_queue()["sent"], 0)                                  # tin đang chờ bị giữ
        self.assertEqual(SMS.queue_diagnosis()["waiting"], 0)
        with SMS.PD._conn() as c, self.assertRaises(ValueError):                          # tạo lần gửi mới cũng bị chặn
            SMS.create_campaign(c, kind="mobile", name="t2", body="Xin chao {ten}", eligible=[rec], skipped=[], created_by="t", event_id=eid)
        self.assertTrue(SMS.unlock_event(eid))
        self.assertEqual(SMS.process_queue()["sent"], 1)                                  # mở khoá → tin đi tiếp

    def test_lock_button_and_locked_ui(self):
        eid = _mk_event("Đợt A")
        r = self.client.post(f"/sms/su-kien/{eid}/khoa", data={"csrf": "tok"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("Đã khoá đợt khám", r); self.assertIn("🔓 Mở khoá", r)
        self.assertEqual(self.client.post(f"/sms/su-kien/{eid}/khoa", data={"csrf": "sai"}).status_code, 400)
        # luồng soạn tin: chọn đợt đã khoá → không đi tiếp được sang bước sau
        r = self.client.post("/sms/gui", data={"csrf": "tok", "kind": "mobile", "step": "recipients", "event_id": str(eid), "aud": ["contacts"]}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("đang bị KHOÁ", r)
        self.assertIn("ĐÃ KHOÁ", self.client.get("/sms/gui?kind=mobile").get_data(as_text=True))     # ô chọn đợt có nhãn khoá

    def test_unlock_requires_password_and_otp(self):
        eid = _mk_event("Đợt B", locked=True)
        row = {"email": "t@x.vn", "password_hash": "x", "totp_secret": "enc", "totp_last_step": 0}
        fake = mock.MagicMock()
        fake.verify.side_effect = lambda e, pw: row if pw == "dung" else None
        fake.use_totp_step.return_value = True
        base = [mock.patch.object(A, "_account_row", lambda: row), mock.patch.object(A, "_admins", lambda: fake),
                mock.patch.object(A.TF, "decrypt", lambda *a, **k: "SECRET")]
        for p in base:
            p.start(); self.addCleanup(p.stop)
        url = f"/sms/su-kien/{eid}/mo-khoa"
        self.assertEqual(self.client.get(url).status_code, 200)
        # sai mật khẩu → vẫn khoá, mã OTP không bị tiêu
        with mock.patch.object(A.TF, "verify", return_value=5):
            self.client.post(url, data={"csrf": "tok", "password": "sai", "code": "123456"})
        self.assertIsNotNone(self._ev(eid)["locked_at"]); fake.use_totp_step.assert_not_called()
        # đúng mật khẩu, sai OTP → vẫn khoá
        with mock.patch.object(A.TF, "verify", return_value=None):
            self.client.post(url, data={"csrf": "tok", "password": "dung", "code": "000000"})
        self.assertIsNotNone(self._ev(eid)["locked_at"])
        # thiếu CSRF → vẫn khoá
        with mock.patch.object(A.TF, "verify", return_value=5):
            self.client.post(url, data={"password": "dung", "code": "123456"})
        self.assertIsNotNone(self._ev(eid)["locked_at"])
        # đúng cả hai → mở
        with mock.patch.object(A.TF, "verify", return_value=5):
            r = self.client.post(url, data={"csrf": "tok", "password": "dung", "code": "123456"}, follow_redirects=True)
        self.assertIsNone(self._ev(eid)["locked_at"]); self.assertIn("Đã mở khoá", r.get_data(as_text=True))

    def test_unlock_blocked_without_password_or_otp_setup(self):
        eid = _mk_event("Đợt C", locked=True)
        row = {"email": "t@x.vn", "password_hash": "", "totp_secret": "", "totp_last_step": 0}
        p = mock.patch.object(A, "_account_row", lambda: row); p.start(); self.addCleanup(p.stop)
        html = self.client.get(f"/sms/su-kien/{eid}/mo-khoa").get_data(as_text=True)
        self.assertIn("chưa có mật khẩu", html)
        self.client.post(f"/sms/su-kien/{eid}/mo-khoa", data={"csrf": "tok", "password": "", "code": ""})
        self.assertIsNotNone(self._ev(eid)["locked_at"])

    def _ev(self, eid):
        with SMS.PD._conn() as c:
            return SMS.get_event(c, eid)


class AppointmentHistoryPaging(AppTestCase, Base):
    def setUp(self):
        AppTestCase.setUp(self); Base.setUp(self)
        A.app.config.update(SMS_HOTLINE="02373 123 456", SMS_BRANDNAME="BvdkTamDuc", SMS_PROVIDER="sandbox", SMS_ADMIN_EMAILS="t@x.vn")
        with self.client.session_transaction() as s:
            s["csrf"] = "tok"; s["last_active"] = time.time()

    def test_reminder_history_is_separate_page_and_paginated(self):
        with SMS.PD._conn() as c:
            for i in range(35):
                SMS.create_campaign(c, kind="appointment", name=f"Lần nhắc số {i:02d}", body="Xin chao {ten}", eligible=[], skipped=[], created_by="t")
        home = self.client.get("/sms").get_data(as_text=True)
        self.assertNotIn("Lần nhắc số 34", home)                                       # trang tổng quan không còn bảng lịch sử
        self.assertIn("/sms/lich-su", home)                                            # nhưng có tab / liên kết sang trang riêng
        p1 = self.client.get("/sms/lich-su").get_data(as_text=True)
        self.assertIn("35 lần · trang 1/3", p1)
        self.assertIn("Lần nhắc số 34", p1); self.assertNotIn("Lần nhắc số 19", p1)    # mới nhất trước, 15 lần/trang
        p3 = self.client.get("/sms/lich-su?trang=3").get_data(as_text=True)
        self.assertIn("Lần nhắc số 04", p3); self.assertNotIn("Lần nhắc số 20", p3)
        self.assertIn("trang 3/3", self.client.get("/sms/lich-su?trang=99").get_data(as_text=True))
        self.assertIn("?trang=2", p1)


class UnlockModal(AppTestCase, Base):
    HDR = {"X-Requested-With": "fetch", "Accept": "application/json"}

    def setUp(self):
        AppTestCase.setUp(self); Base.setUp(self)
        A.app.config.update(SMS_HOTLINE="02373 123 456", SMS_BRANDNAME="BvdkTamDuc", SMS_PROVIDER="sandbox", SMS_ADMIN_EMAILS="t@x.vn")
        with self.client.session_transaction() as s:
            s["csrf"] = "tok"; s["last_active"] = time.time()
        self.row = {"email": "t@x.vn", "password_hash": "x", "totp_secret": "enc", "totp_last_step": 0}
        self.fake = mock.MagicMock()
        self.fake.verify.side_effect = lambda e, pw: self.row if pw == "dung" else None
        self.fake.use_totp_step.return_value = True
        for p in (mock.patch.object(A, "_account_row", lambda: self.row), mock.patch.object(A, "_admins", lambda: self.fake),
                  mock.patch.object(A.TF, "decrypt", lambda *a, **k: "SECRET")):
            p.start(); self.addCleanup(p.stop)

    def test_modal_markup_only_when_something_is_locked(self):
        _mk_event("Đợt mở")
        self.assertNotIn('id="unlock-modal"', self.client.get("/sms/su-kien").get_data(as_text=True))
        eid = _mk_event("Đợt khoá", locked=True)
        html = self.client.get("/sms/su-kien").get_data(as_text=True)
        self.assertIn('id="unlock-modal"', html)
        self.assertIn(f'data-unlock-url="/sms/su-kien/{eid}/mo-khoa"', html)
        self.assertIn('name="password"', html); self.assertIn('name="code"', html)           # cả mật khẩu lẫn OTP
        self.assertIn('id="unlock-modal"', self.client.get(f"/sms/su-kien/{eid}").get_data(as_text=True))

    def test_modal_json_errors_stay_in_modal_and_success_unlocks(self):
        eid = _mk_event("Đợt J", locked=True); url = f"/sms/su-kien/{eid}/mo-khoa"
        with mock.patch.object(A.TF, "verify", return_value=7):
            r = self.client.post(url, data={"csrf": "tok", "password": "sai", "code": "123456"}, headers=self.HDR)
            self.assertEqual((r.status_code, r.get_json()["ok"]), (403, False)); self.assertIn("Mật khẩu", r.get_json()["message"])
            self.fake.use_totp_step.assert_not_called()
        with mock.patch.object(A.TF, "verify", return_value=None):
            r = self.client.post(url, data={"csrf": "tok", "password": "dung", "code": "000000"}, headers=self.HDR)
            self.assertFalse(r.get_json()["ok"]); self.assertIn("OTP", r.get_json()["message"])
        self.assertIsNotNone(self._ev(eid)["locked_at"])
        with mock.patch.object(A.TF, "verify", return_value=7):
            r = self.client.post(url, data={"csrf": "tok", "password": "dung", "code": "123456"}, headers=self.HDR)
        self.assertEqual((r.status_code, r.get_json()["ok"]), (200, True))
        self.assertIsNone(self._ev(eid)["locked_at"])
        self.assertIn("Đã mở khoá", self.client.get("/sms/su-kien").get_data(as_text=True))   # thông báo hiện sau khi tải lại

    def test_modal_shows_reason_when_account_cannot_unlock(self):
        eid = _mk_event("Đợt K", locked=True)
        self.row.update(password_hash="")
        html = self.client.get("/sms/su-kien").get_data(as_text=True)
        self.assertIn("chưa có mật khẩu", html); self.assertNotIn('id="um-form"', html)
        r = self.client.post(f"/sms/su-kien/{eid}/mo-khoa", data={"csrf": "tok", "password": "", "code": ""}, headers=self.HDR)
        self.assertEqual(r.status_code, 403); self.assertIsNotNone(self._ev(eid)["locked_at"])

    def _ev(self, eid):
        with SMS.PD._conn() as c:
            return SMS.get_event(c, eid)


# ═══════════ Sửa bệnh nhân: lưu xong quay về danh sách (giữ bộ lọc / trang), không ở lại form ═══════════
class PatientEditRedirect(AppTestCase, Base):
    def setUp(self):
        AppTestCase.setUp(self); Base.setUp(self)
        p = mock.patch("services.sheets.USE_POSTGRES", True); p.start(); self.addCleanup(p.stop)
        with self.client.session_transaction() as s:
            s["csrf"] = "tok"; s["last_active"] = time.time()
        self.pid = SMS.PD.create_patient({"full_name": "TRẦN VĂN QUỲNH", "exam_date": "2026-10-21", "birth_year": "1960"}, "t@x.vn")
        self.url = f"/benh-nhan/{self.pid}/sua"

    def _form(self, **over):
        p = SMS.PD.get_patient(self.pid)
        d = {"csrf": "tok", "version": str(p["version"]), "full_name": "TRẦN VĂN QUỲNH", "exam_date": "2026-10-21", "birth_year": "1960", "status": ""}
        d.update(over); return d

    def test_save_goes_back_to_list_with_filters(self):
        back = "/benh-nhan?q=quynh&page=2"
        r = self.client.post(self.url, data=self._form(full_name="TRẦN VĂN QUỲNH A", next=back))
        self.assertEqual((r.status_code, r.headers["Location"]), (302, back))
        self.assertEqual(SMS.PD.get_patient(self.pid)["full_name"], "TRẦN VĂN QUỲNH A")
        self.assertIn("Đã lưu thay đổi", self.client.get(back).get_data(as_text=True))          # thông báo hiện ở danh sách

    def test_no_change_also_goes_back_and_default_is_list(self):
        r = self.client.post(self.url, data=self._form())
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/benh-nhan"))

    def test_unsafe_next_is_ignored(self):
        for bad in ("https://evil.example/x", "//evil.example", "/dang-xuat", "/benh-nhan/1/sua", "/benh-nhan\\evil"):
            r = self.client.post(self.url, data=self._form(next=bad))
            self.assertEqual(r.headers["Location"], "/benh-nhan", bad)

    def test_list_links_carry_current_view_and_form_keeps_it(self):
        from urllib.parse import parse_qs, urlsplit
        from flask import render_template_string
        with A.app.test_request_context("/benh-nhan?q=quynh&page=2"):                      # đúng biểu thức dùng trong patients.html
            link = render_template_string("{{ url_for('patient_edit', pid=7, next=request.full_path.rstrip('?')) }}")
        u = urlsplit(link)
        self.assertEqual(u.path, "/benh-nhan/7/sua")
        self.assertEqual(parse_qs(u.query)["next"], ["/benh-nhan?q=quynh&page=2"])
        self.assertTrue("next=request.full_path" in open("templates/dashboard/patients.html", encoding="utf-8").read())
        form = self.client.get(self.url + "?next=/benh-nhan%3Fq%3Dquynh").get_data(as_text=True)
        self.assertTrue('name="next" value="/benh-nhan?q=quynh"' in form)
        self.assertTrue('href="/benh-nhan?q=quynh" class="text-sm text-slate-500 hover:underline">Huỷ' in form)

    def test_validation_error_stays_on_form_and_keeps_next(self):
        r = self.client.post(self.url, data=self._form(full_name="", next="/benh-nhan?q=x"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue('name="next" value="/benh-nhan?q=x"' in r.get_data(as_text=True))
