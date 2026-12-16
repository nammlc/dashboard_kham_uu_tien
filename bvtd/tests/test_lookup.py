"""Tra lại lịch hẹn khám CÔNG KHAI (/tra-cuu): nhập họ tên và/hoặc số điện thoại (chỉ cần một trong hai).
Bất biến quan trọng (trang ai cũng mở được → bảo vệ thông tin bệnh nhân):
  • không bao giờ hiện SĐT / địa chỉ / CCCD; tên luôn được che; chỉ hiện lịch từ 14 ngày trước trở đi;
  • tra bằng tên một mình: phải đủ họ + tên, trùng quá nhiều người thì KHÔNG hiện gì;
  • nhập cả hai ô thì phải khớp cả hai; TRẦN ≠ TRẢN nhưng gõ không dấu vẫn tìm được;
  • giới hạn lượt tra / lượt không-tìm-thấy theo IP; CSRF + ô ẩn chống máy; lỗi nội bộ không lộ ra ngoài."""
import datetime as dt
import re
import unittest
from unittest import mock

import pandas as pd

import services.lookup as LK
import services.registration as RG
from services import sheets as S
from services.twofa import FailLimiter
from tests.helpers import A, AppTestCase, FakeSheet, HEADERS, CHUA_KHAM, VL
from tests.test_register import RegisterBase

NOW = dt.datetime(2026, 10, 21, 9, 0, 0)
TODAY = NOW.date()


# ═══════════ 1. Kiểm tra dữ liệu nhập ═══════════
class ValidateTests(unittest.TestCase):
    def v(self, name="", phone="", allow=True):
        return LK.validate({"name": name, "phone": phone}, allow)

    def test_need_at_least_one_field(self):
        self.assertIn("form", self.v()[1])
        self.assertIn("form", self.v("  ", "  ")[1])

    def test_either_field_alone_is_enough(self):
        self.assertEqual(self.v(phone="0912 345 678"), ({"name": "", "phone": "0912345678"}, {}))
        self.assertEqual(self.v(name="Nguyễn Văn An"), ({"name": "Nguyễn Văn An", "phone": ""}, {}))
        clean, err = self.v("Nguyễn Văn An", "0912345678")
        self.assertEqual((clean["name"], clean["phone"], err), ("Nguyễn Văn An", "0912345678", {}))

    def test_phone_formats(self):
        for raw in ("0912345678", "0912 345 678", "0912.345.678", "+84912345678", "84912345678", "(0912) 345-678"):
            self.assertEqual(self.v(phone=raw)[0]["phone"], "0912345678", raw)
        for bad in ("12345", "091234567", "09123456789", "abcdefghij", "1912345678", "0000"):
            self.assertIn("phone", self.v(phone=bad)[1], bad)

    def test_name_rules(self):
        self.assertIn("name", self.v("An")[1])                                   # tên một mình phải đủ họ + tên
        self.assertEqual(self.v("An", "0912345678")[1], {})                      # có SĐT thì tên ngắn cũng được
        for bad in ("Nguyen 123", "<script>", "An; DROP", "Văn@An"):
            self.assertIn("name", self.v(bad, "0912345678")[1], bad)
        self.assertEqual(self.v("Trần Thị Mỹ-Linh")[1], {})
        self.assertEqual(self.v("  nguyễn   văn   an ")[0]["name"], "nguyễn văn an")      # gộp khoảng trắng

    def test_phone_required_when_name_only_is_disabled(self):
        self.assertIn("phone", self.v("Nguyễn Văn An", allow=False)[1])
        self.assertEqual(self.v("Nguyễn Văn An", "0912345678", allow=False)[1], {})
        self.assertEqual(self.v(phone="0912345678", allow=False)[1], {})

    def test_mask_name(self):
        self.assertEqual(LK.mask_name("TRẦN VĂN QUỲNH"), "T**N V*N Q***H")
        self.assertEqual(LK.mask_name("Lê An"), "L* A*")
        self.assertEqual(LK.mask_name("A"), "A")
        self.assertEqual(LK.mask_name(""), "")
        self.assertNotIn("VĂN", LK.mask_name("TRẦN VĂN QUỲNH"))


# ═══════════ 2. Khớp dữ liệu ═══════════
def frame(rows):
    """rows: (tên, SĐT, ngày dd/mm/yyyy, giờ, chuyên khoa, khoa, trạng thái)."""
    recs = [{S.COL_NAME: n, S.COL_PHONE: p, "_date": pd.Timestamp(dt.datetime.strptime(d, "%d/%m/%Y")), S.COL_EXAM_TIME: t,
             S.COL_SPECIALTY: sp, S.COL_KHOA: k, S.COL_STATUS: st} for n, p, d, t, sp, k, st in rows]
    return pd.DataFrame(recs)


def R(name, phone, date, time="08:30", spec="Khám Nội tổng hợp", khoa="", status=CHUA_KHAM):
    return (name, phone, date, time, spec, khoa, status)


class FindTests(unittest.TestCase):
    def setUp(self):
        self.df = frame([
            R("NGUYỄN VĂN AN", "0912345678", "22/10/2026"),
            R("NGUYỄN VĂN AN", "0912345678", "28/10/2026", "07:30"),
            R("TRẦN THỊ BÌNH", "0987654321", "21/10/2026", "14:00", spec="", khoa="Khoa Khám bệnh"),
            R("PHẠM THỊ DUNG", "0922222222", "15/10/2026", status=S.STATUS_ATTENDED),
            R("LÊ VĂN CƯỜNG", "0911111111", "01/10/2026"),                      # quá 14 ngày → không hiện
        ])

    _SAME = object()

    def find(self, name="", phone="", df=_SAME):
        return LK.find(self.df if df is self._SAME else df, name, phone, TODAY)

    def test_by_phone_only(self):
        r = self.find(phone="0912345678")
        self.assertEqual([i["date"].day for i in r["appts"]], [22, 28])           # xếp theo ngày
        self.assertEqual(r["appts"][0]["place"], "Khám Nội tổng hợp")
        self.assertEqual(r["appts"][0]["time"], "08:30")

    def test_phone_stored_in_other_formats_still_matches(self):
        df = frame([R("NGUYỄN VĂN AN", "912345678", "22/10/2026"), R("NGUYỄN VĂN AN", "+84 912 345 678", "23/10/2026")])
        self.assertEqual(len(self.find(phone="0912345678", df=df)["appts"]), 2)

    def test_by_name_only_accent_insensitive(self):
        for q in ("Nguyễn Văn An", "nguyen van an", "NGUYEN  VAN  AN"):
            self.assertEqual(len(self.find(name=q)["appts"]), 2, q)

    def test_tone_conflict_is_a_different_person(self):
        self.assertEqual(self.find(name="Trản Thị Bình")["appts"], [])            # TRẦN ≠ TRẢN
        self.assertEqual(len(self.find(name="Tran Thi Binh")["appts"]), 1)         # thiếu dấu thì vẫn tìm được

    def test_both_fields_must_match(self):
        self.assertEqual(len(self.find("Nguyễn Văn An", "0912345678")["appts"]), 2)
        self.assertEqual(self.find("Nguyễn Văn An", "0987654321")["appts"], [])      # đúng SĐT người khác → không ra
        self.assertEqual(self.find("Trần Thị Bình", "0912345678")["appts"], [])

    def test_partial_or_substring_names_do_not_match(self):
        self.assertEqual(self.find(name="Nguyễn Văn")["appts"], [])
        self.assertEqual(self.find(name="Văn An")["appts"], [])
        self.assertEqual(self.find(phone="091234567")["appts"], [])                   # thiếu số cuối: không khớp "gần đúng"

    def test_only_recent_and_future_appointments(self):
        self.assertEqual(self.find(phone="0911111111")["appts"], [])                  # 20 ngày trước
        df = frame([R("A B", "0900000001", "07/10/2026"), R("C D", "0900000002", "06/10/2026")])    # đúng 14 ngày trước / 15 ngày trước
        self.assertEqual(len(self.find(phone="0900000001", df=df)["appts"]), 1)
        self.assertEqual(self.find(phone="0900000002", df=df)["appts"], [])

    def test_states(self):
        st = lambda ph: self.find(phone=ph)["appts"][0]["state"]
        self.assertEqual(st("0987654321"), "today")
        self.assertEqual(st("0922222222"), "done")
        self.assertEqual(st("0912345678"), "upcoming")
        df = frame([R("A B", "0900000003", "18/10/2026")])
        self.assertEqual(self.find(phone="0900000003", df=df)["appts"][0]["state"], "past")

    def test_place_falls_back_to_khoa_and_blank_values(self):
        self.assertEqual(self.find(phone="0987654321")["appts"][0]["place"], "Khoa Khám bệnh")
        df = frame([R("A B", "0900000004", "22/10/2026", spec="nan", khoa="N/A")])
        self.assertEqual(self.find(phone="0900000004", df=df)["appts"][0]["place"], "")

    def test_nothing_sensitive_leaks(self):
        r = self.find(phone="0912345678")
        blob = repr(r)
        for secret in ("0912345678", "NGUYỄN", "VĂN"):
            self.assertNotIn(secret, blob)                                            # không SĐT, tên chỉ còn dạng che
        self.assertEqual(r["appts"][0]["name"], "N****N V*N A*")

    def test_name_only_with_too_many_namesakes_returns_nothing(self):
        same = [R("HOÀNG VĂN NAM", f"09000000{i:02d}", "22/10/2026") for i in range(4)]
        r = self.find(name="Hoàng Văn Nam", df=frame(same))
        self.assertEqual((r["appts"], r["too_many"], r["people"]), ([], True, 4))
        r = self.find(name="Hoàng Văn Nam", df=frame(same[:3]))                      # ≤ 3 người thì vẫn hiện
        self.assertEqual((len(r["appts"]), r["too_many"]), (3, False))
        r = self.find("Hoàng Văn Nam", "0900000001", df=frame(same))                 # thêm SĐT → đúng 1 người
        self.assertEqual((len(r["appts"]), r["too_many"]), (1, False))

    def test_one_person_with_many_appointments_is_not_too_many(self):
        df = frame([R("HOÀNG VĂN NAM", "0900000001", f"{d}/10/2026") for d in range(21, 29)])
        r = self.find(name="Hoàng Văn Nam", df=df)
        self.assertEqual((r["too_many"], r["people"], len(r["appts"])), (False, 1, 8))

    def test_result_cap(self):
        df = frame([R("HOÀNG VĂN NAM", "0900000001", f"{d:02d}/11/2026") for d in range(1, 15)])
        r = self.find(phone="0900000001", df=df)
        self.assertEqual((len(r["appts"]), r["more"]), (LK.MAX_RESULTS, 4))

    def test_empty_or_bad_frames(self):
        for df in (None, pd.DataFrame(), pd.DataFrame({"x": [1]})):
            self.assertEqual(self.find(phone="0912345678", df=df)["appts"], [])


class LimiterTests(unittest.TestCase):
    def setUp(self):
        LK.reset_for_tests()
        self.addCleanup(LK.reset_for_tests)

    def test_total_and_miss_limits_are_per_ip(self):
        with mock.patch.object(LK, "_all_hits", FailLimiter(limit=3, window=600)), mock.patch.object(LK, "_miss_hits", FailLimiter(limit=2, window=600)):
            self.assertFalse(LK.limited("1.1.1.1"))
            LK.count_miss("1.1.1.1"); LK.count_miss("1.1.1.1")
            self.assertTrue(LK.limited("1.1.1.1"))
            self.assertFalse(LK.limited("2.2.2.2"))                                   # IP khác không bị ảnh hưởng
            for _ in range(3):
                LK.count("3.3.3.3")
            self.assertTrue(LK.limited("3.3.3.3"))

    def test_state_checks(self):
        st = LK.new_state()
        ok = {"csrf": st["lk_csrf"]}
        self.assertIsNone(LK.check_state(dict(st, lk_t0=1000), ok, now_ts=1010))
        self.assertIn("hết hạn", LK.check_state(st, {"csrf": "sai"}))
        self.assertIn("hết hạn", LK.check_state({}, ok))
        self.assertIsNotNone(LK.check_state(dict(st, lk_t0=1000), dict(ok, website="http://spam"), now_ts=1010))   # ô ẩn
        self.assertIn("quá lâu", LK.check_state(dict(st, lk_t0=1000), ok, now_ts=1000 + LK.MAX_AGE_SECONDS + 5))
        self.assertIsNotNone(LK.check_state(dict(st, lk_t0=1000), ok, now_ts=1000.5))                              # nhanh như máy


# ═══════════ 3. Trang /tra-cuu ═══════════
def lrow(stt, name, phone, hen, *, time="08:30", spec="Khám Nội tổng hợp", khoa="", status=CHUA_KHAM, addr="Thôn 3, xã Trung Chính"):
    row = {h: "" for h in HEADERS}
    row.update({"NGUỒN BỆNH NHÂN": VL, "TRẠNG THÁI": status, "STT": str(stt), "NGÀY KHÁM": hen, "1. HỌ VÀ TÊN BỆNH NHÂN": name,
                "5. SỐ ĐIÊN THOẠI": phone, "GIỜ KHÁM DỰ KIẾN": time, "CHUYÊN KHOA MONG MUỐN KHÁM": spec,
                "KHOA KHÁM CHỮA BỆNH": khoa, "2. ĐỊA CHỈ (THÔN/XÃ)": addr})
    return [row[h] for h in HEADERS]


class PageTests(AppTestCase):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(RG, "vn_now", lambda: NOW), mock.patch.object(LK, "MIN_FILL_SECONDS", 0)):
            p.start(); self.addCleanup(p.stop)
        LK.reset_for_tests(); self.addCleanup(LK.reset_for_tests)
        A.app.config.update(LOOKUP_ENABLED=True, LOOKUP_ALLOW_NAME_ONLY=True, SMS_HOTLINE="02373 123 456")
        self.events = []
        p = mock.patch.object(A, "_log", lambda ev, **kw: self.events.append((ev, kw))); p.start(); self.addCleanup(p.stop)
        self.install_sheet(FakeSheet([
            lrow(1, "NGUYỄN VĂN AN", "0912345678", "22/10/2026"),
            lrow(2, "NGUYỄN VĂN AN", "0912345678", "28/10/2026", time="07:30"),
            lrow(3, "TRẦN THỊ BÌNH", "0987654321", "21/10/2026", time="14:00", spec="Khám Tim mạch"),
            lrow(4, "PHẠM THỊ DUNG", "0922222222", "15/10/2026", status=S.STATUS_ATTENDED),
            lrow(5, "LÊ VĂN CƯỜNG", "0911111111", "01/10/2026"),
        ]))

    def csrf(self):
        return re.search(r'name="csrf" value="([^"]+)"', self.client.get("/tra-cuu").get_data(as_text=True)).group(1)

    def post(self, name="", phone="", **extra):
        d = {"csrf": self.csrf(), "name": name, "phone": phone, "website": ""}
        d.update(extra)
        return self.client.post("/tra-cuu", data=d)

    def html(self, r):
        return re.sub(r"\s+", " ", r.get_data(as_text=True))

    def test_page_loads_and_neither_field_is_required(self):
        r = self.client.get("/tra-cuu")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertIn("noindex", r.headers["X-Robots-Tag"])
        h = r.get_data(as_text=True)
        self.assertIn('name="phone"', h); self.assertIn('name="name"', h)
        self.assertNotRegex(h, r'<input[^>]*name="(phone|name)"[^>]*\brequired\b')           # không bắt buộc nhập đủ cả 2 (cũng không bắt buộc từng ô)
        self.assertIn('href="/dang-ky"', h)

    def test_lookup_by_phone(self):
        h = self.html(self.post(phone="0912 345 678"))
        self.assertIn("Tìm thấy 2 lịch hẹn", h)
        self.assertIn("22/10/2026", h); self.assertIn("28/10/2026", h); self.assertIn("08:30", h); self.assertIn("07:30", h)
        self.assertIn("Khám Nội tổng hợp", h); self.assertIn("Sắp tới", h)
        self.assertNotIn("TRẦN", h)                                                           # người khác không lọt vào

    def test_lookup_by_name_without_accents(self):
        h = self.html(self.post(name="tran thi binh"))
        self.assertIn("Tìm thấy 1 lịch hẹn", h); self.assertIn("Hôm nay", h); self.assertIn("14:00", h); self.assertIn("Khám Tim mạch", h)

    def test_lookup_by_both(self):
        self.assertIn("Tìm thấy 2 lịch hẹn", self.html(self.post("Nguyễn Văn An", "0912345678")))
        self.assertIn("Không tìm thấy", self.html(self.post("Nguyễn Văn An", "0987654321")))

    def test_attended_and_old_appointments(self):
        self.assertIn("Đã khám", self.html(self.post(phone="0922222222")))
        self.assertIn("Không tìm thấy", self.html(self.post(phone="0911111111")))            # quá 14 ngày

    def test_no_personal_details_are_ever_shown(self):
        h = self.post(phone="0912345678").get_data(as_text=True)
        res = re.search(r'<section class="card res".*?</section>', h, re.S).group(0)         # phần kết quả (ô nhập chỉ nhắc lại đúng thứ người dùng gõ)
        for secret in ("NGUYỄN", "Nguyễn", "Thôn 3", "Trung Chính", "0912345678", "912345678", "VĂN"):
            self.assertNotIn(secret, res, secret)
        for secret in ("NGUYỄN", "Thôn 3", "Trung Chính"):
            self.assertNotIn(secret, h, secret)                                               # tên thật / địa chỉ không xuất hiện ở bất kỳ đâu trên trang
        self.assertIn("N****N V*N A*", res)                                                   # chỉ còn tên đã che

    def test_validation_errors_do_not_count_toward_limits(self):
        for _ in range(30):
            r = self.post()
            self.assertEqual(r.status_code, 422)
        self.assertIn("chỉ cần một trong hai", self.html(self.post()))
        self.assertEqual(self.post(phone="12345").status_code, 422)
        self.assertEqual(self.post(name="An").status_code, 422)
        self.assertEqual(self.post(phone="0912345678").status_code, 200)                      # vẫn tra được bình thường

    def test_csrf_honeypot_and_missing_session(self):
        self.client.get("/tra-cuu")
        self.assertEqual(self.client.post("/tra-cuu", data={"csrf": "sai", "phone": "0912345678"}).status_code, 400)
        self.assertEqual(self.post(phone="0912345678", website="http://spam").status_code, 400)
        fresh = A.app.test_client()                                                          # chưa mở trang (không có phiên)
        self.assertEqual(fresh.post("/tra-cuu", data={"phone": "0912345678"}).status_code, 400)

    def test_too_many_requests_are_blocked_and_logged(self):
        with mock.patch.object(LK, "_miss_hits", FailLimiter(limit=3, window=600)):
            for _ in range(3):
                self.assertEqual(self.post(phone="0999999999").status_code, 200)             # không tìm thấy → tính vào hạn mức dò
            r = self.post(phone="0912345678")
            self.assertEqual(r.status_code, 429)
            self.assertIn("quá nhiều lần", self.html(r)); self.assertNotIn("22/10/2026", self.html(r))
        self.assertTrue(any(e == "lookup_blocked" for e, _ in self.events))
        self.assertTrue(all("0999999999" not in str(kw) for _, kw in self.events))            # nhật ký không chứa SĐT

    def test_successful_lookups_do_not_burn_the_miss_budget(self):
        with mock.patch.object(LK, "_miss_hits", FailLimiter(limit=3, window=600)):
            for _ in range(6):
                self.assertEqual(self.post(phone="0912345678").status_code, 200)

    def test_namesakes_are_not_listed(self):
        rows = [lrow(10 + i, "HOÀNG VĂN NAM", f"09000000{i:02d}", "22/10/2026") for i in range(4)]
        self.install_sheet(FakeSheet(rows))
        h = self.html(self.post(name="Hoàng Văn Nam"))
        self.assertIn("nhập thêm số điện thoại", h); self.assertNotIn("22/10/2026", h)
        self.assertIn("22/10/2026", self.html(self.post("Hoàng Văn Nam", "0900000001")))

    def test_name_only_can_be_switched_off(self):
        A.app.config["LOOKUP_ALLOW_NAME_ONLY"] = False
        r = self.post(name="Nguyễn Văn An")
        self.assertEqual(r.status_code, 422); self.assertIn("số điện thoại", self.html(r))
        self.assertEqual(self.post(phone="0912345678").status_code, 200)

    def test_feature_can_be_switched_off(self):
        A.app.config["LOOKUP_ENABLED"] = False
        self.assertEqual(self.client.get("/tra-cuu").status_code, 404)
        self.assertEqual(self.client.post("/tra-cuu", data={"phone": "0912345678"}).status_code, 404)

    def test_internal_errors_are_not_leaked(self):
        with mock.patch.object(LK, "find", side_effect=RuntimeError("mật khẩu DB: secret123")):
            r = self.post(phone="0912345678")
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("secret123", r.get_data(as_text=True)); self.assertNotIn("RuntimeError", r.get_data(as_text=True))

    def test_hotline_is_shown_when_configured(self):
        h = self.html(self.post(phone="0999999999"))
        self.assertIn("02373 123 456", h); self.assertIn('href="tel:02373123456"', h)

    def test_links_from_registration_pages(self):
        self.assertIn('href="/tra-cuu"', self.client.get("/dang-ky").get_data(as_text=True))

    def test_available_on_the_patient_only_host(self):
        import app as module
        self.assertIn("/tra-cuu", module._PATIENT_PUBLIC_PATHS)
        self.assertIn("Disallow: /tra-cuu", self.client.get("/robots.txt").get_data(as_text=True))


class RegisterThenLookup(RegisterBase):
    """Vừa đăng ký xong, tra cứu phải thấy ngay (đăng ký xoá cache của trang tra cứu)."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(LK, "MIN_FILL_SECONDS", 0); p.start(); self.addCleanup(p.stop)
        LK.reset_for_tests(); self.addCleanup(LK.reset_for_tests)
        A.app.config.update(LOOKUP_ENABLED=True, LOOKUP_ALLOW_NAME_ONLY=True)

    def lookup(self, **kw):
        tok = re.search(r'name="csrf" value="([^"]+)"', self.client.get("/tra-cuu").get_data(as_text=True)).group(1)
        return re.sub(r"\s+", " ", self.client.post("/tra-cuu", data=dict({"csrf": tok, "website": ""}, **kw)).get_data(as_text=True))

    def test_new_registration_is_found_at_once(self):
        self.assertIn("Không tìm thấy", self.lookup(phone="0912345678"))                     # kết quả "không thấy" đã được cache
        r = self.submit()
        self.assertEqual(r.status_code, 302)                                                  # đăng ký thành công
        h = self.lookup(phone="0912345678")
        self.assertIn("Tìm thấy 1 lịch hẹn", h); self.assertIn("22/10/2026", h); self.assertIn("08:30", h)
        self.assertIn("Khám Nội tổng hợp", h)
        self.assertIn("Tìm thấy 1 lịch hẹn", self.lookup(name="Nguyen Van An"))             # tra bằng tên không dấu cũng thấy


if __name__ == "__main__":
    unittest.main()
