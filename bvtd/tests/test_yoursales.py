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
