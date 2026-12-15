"""Đọc file 01-1 (nhật ký ĐK khám): báo rõ khi cột «Họ tên» toàn số (HIS xuất thiếu tên) thay vì trả về 0 bản ghi trong im lặng."""
import io
import unittest

import openpyxl

from services.excel_parser import parse_minh_lo_visit_log

HEAD = ["STT", "Mã BN", "Mã KCB", "Họ tên", "Ngày tháng năm sinh", "Năm sinh", "Tuổi", "Giới tính", "Xã,phường", "Huyện,tỉnh", "Đối tượng", "Dân tộc",
        "Quốc tịch", "Số CMND", "Nơi chuyển đến", "Ngày ĐK", "Giờ ĐK", "Ngày KT", "Giờ KT", "Khoa ĐK", "Phòng ĐK", "Điện thoại", "Địa chỉ", "Chẩn đoán", "Mã thẻ BHYT"]


def book(names):
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append([]); ws.append(["BÁO CÁO ĐK KHÁM CHỮA BỆNH"]); ws.append(["Từ ngày 30/11/2026 đến ngày 14/12/2026"]); ws.append([]); ws.append(HEAD)
    for i, n in enumerate(names, 1):
        ws.append([i, 580000 + i, 2600069530 + i, n, "01/01/1970", 1970, "56 tuổi", "Nữ", "Xã A", "-Tỉnh B", "BHYT", "Kinh", "Việt Nam", "",
                   None, "01/12/2026", "08:00", None, None, "Khám Nội", "P1", "0912345678", "Xã A--Tỉnh B", "J18", ""])
    bio = io.BytesIO(); wb.save(bio); return bio.getvalue()


class VisitLog(unittest.TestCase):
    def test_normal_file(self):
        rec, err, warn = parse_minh_lo_visit_log(book(["NGUYỄN VĂN AN", "TRẦN THỊ BÌNH"]))
        self.assertEqual((len(rec), err, warn), (2, None, None))

    def test_numeric_names_give_clear_error(self):
        rec, err, warn = parse_minh_lo_visit_log(book([2600069531, 2600069532, 2600069533]))
        self.assertEqual(rec, []); self.assertIn("Họ tên", err); self.assertIn("3 dòng", err)

    def test_partial_missing_names_warn_but_still_read(self):
        rec, err, warn = parse_minh_lo_visit_log(book(["NGUYỄN VĂN AN", 2600069532]))
        self.assertEqual((len(rec), err), (1, None)); self.assertIn("1 dòng", warn)


if __name__ == "__main__":
    unittest.main()
