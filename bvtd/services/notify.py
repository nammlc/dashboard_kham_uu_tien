"""
services/notify.py — email báo cho admin khi CÓ NGƯỜI MỚI ĐẶT LỊCH khám (đăng ký công khai thành công).

  • Người nhận: biến REG_NOTIFY_EMAILS (nhiều địa chỉ, cách nhau bằng , ; hoặc dấu cách). Để trống → tất cả tài khoản admin đang bật có email.
  • Chỉ báo khi đơn được GHI THẬT (không báo đơn trùng, đơn lỗi, đơn bị giới hạn).
  • Nội dung tối thiểu: họ tên, năm sinh, SĐT, ngày giờ khám, chuyên khoa. KHÔNG có địa chỉ, CCCD, triệu chứng. Tiêu đề KHÔNG chứa chữ do người dùng nhập.
  • Chống dồn dập: tối đa MAX_PER_HOUR email báo / giờ (trang đăng ký công khai bị spam cũng không làm ngập hộp thư admin).
  • Không bao giờ làm hỏng việc đăng ký: mọi lỗi chỉ ghi log.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from email.utils import parseaddr

MAX_PER_HOUR = 40
_sent: deque[float] = deque()
_lock = threading.Lock()


def allow(now: float | None = None) -> bool:
    """Ghi nhận 1 email báo; False nếu đã quá MAX_PER_HOUR trong 1 giờ qua (khi đó bỏ qua email, đơn vẫn được ghi)."""
    now = now if now is not None else time.time()
    with _lock:
        while _sent and now - _sent[0] > 3600:
            _sent.popleft()
        if len(_sent) >= MAX_PER_HOUR:
            return False
        _sent.append(now)
        return True


def reset_for_tests() -> None:
    with _lock:
        _sent.clear()


def parse_addresses(raw) -> list[str]:
    """'a@x.vn, B@y.vn; a@x.vn rác' → ['a@x.vn', 'b@y.vn'] (bỏ trùng, bỏ địa chỉ sai, giữ thứ tự)."""
    out: list[str] = []
    for part in re.split(r"[,;\s]+", str(raw or "")):
        addr = parseaddr(part)[1].strip().lower()
        if re.fullmatch(r"[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+", addr) and addr not in out:
            out.append(addr)
    return out


def recipients(cfg, admin_rows=()) -> list[str]:
    """REG_NOTIFY_EMAILS nếu có; nếu không → email của các tài khoản admin đang bật (tài khoản chỉ-xem không có email nên bị loại)."""
    explicit = parse_addresses(cfg.get("REG_NOTIFY_EMAILS", ""))
    if explicit:
        return explicit
    return parse_addresses(" ".join(r["email"] for r in admin_rows
                                    if r.get("is_active") and (r.get("role") or "admin") == "admin" and "@" in str(r.get("email", ""))))


def compose(summary: dict, base_url: str = "", when: str = "") -> tuple[str, str]:
    """→ (tiêu đề, nội dung). summary lấy từ trang đăng ký: name, birth_year, phone, exam_date (dd/mm/yyyy), exam_time, specialty."""
    when_exam = f"{summary['exam_date']} {summary['exam_time']}".strip() if summary.get("exam_time") else summary["exam_date"]
    subject = f"[Đặt lịch khám] Có người mới đăng ký khám ngày {summary['exam_date']}"          # không đưa chữ người dùng nhập vào tiêu đề
    lines = [
        "Có người mới đặt lịch hẹn khám trên trang đăng ký của bệnh viện.", "",
        f"Họ tên:        {summary['name']}",
        f"Năm sinh:      {summary.get('birth_year') or '—'}",
        f"Số điện thoại: {summary['phone']}",
        f"Ngày giờ khám: {when_exam}",
        f"Chuyên khoa:   {summary.get('specialty') or '—'}",
    ]
    if when:
        lines += ["", f"Đăng ký lúc: {when} (giờ Việt Nam)"]
    if base_url:
        lines += ["", f"Xem trong hệ thống: {base_url}/benh-nhan"]
    lines += ["", "—", "Email tự động từ hệ thống đặt lịch. Vui lòng không trả lời email này.",
              "Muốn đổi người nhận hoặc tắt thông báo: đặt biến REG_NOTIFY_EMAILS / REG_NOTIFY=0."]
    return subject, "\n".join(lines)
