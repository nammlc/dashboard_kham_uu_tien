"""
services/lookup.py — bệnh nhân tự TRA LẠI lịch hẹn khám (trang công khai /tra-cuu).

Nhập họ tên và/hoặc số điện thoại — chỉ cần MỘT trong hai (nhập cả hai thì phải khớp cả hai).

Vì đây là trang CÔNG KHAI (ai cũng mở được) nên thông tin trả về được giữ ở mức tối thiểu:
  • chỉ hiện: ngày, giờ, chuyên khoa/khoa, trạng thái, họ tên đã che bớt (T**n V*n A) — KHÔNG hiện SĐT, địa chỉ, CCCD, triệu chứng;
  • chỉ tra lịch từ LOOKBACK_DAYS ngày trước trở đi (không lộ lịch sử khám cũ);
  • SĐT phải đủ 10 số; tra bằng họ tên một mình thì phải đủ họ + tên (≥ 2 từ) và nếu trùng quá nhiều người thì KHÔNG hiện kết quả
    (yêu cầu nhập thêm SĐT) — để không ai dò được lịch của người trùng tên;
  • giới hạn số lần tra theo IP (tổng số lượt, và riêng số lượt KHÔNG tìm thấy để chặn dò SĐT hàng loạt), CSRF + ô ẩn chống máy.
"""
from __future__ import annotations

import hmac
import re
import secrets
import time
from datetime import date, timedelta

import pandas as pd

from services import registration as RG
from services.sheets import (COL_EXAM_TIME, COL_KHOA, COL_NAME, COL_PHONE, COL_SPECIALTY, COL_STATUS, STATUS_ATTENDED,
                             accent_compare, norm_name, norm_phone_key)
from services.twofa import FailLimiter

LOOKBACK_DAYS = 14             # chỉ tra từ 14 ngày trước đến mọi lịch sắp tới
MAX_RESULTS = 10
NAME_ONLY_MAX_PEOPLE = 3       # tra bằng tên một mình: trùng quá số người này thì không hiện kết quả
MIN_FILL_SECONDS = 2
MAX_AGE_SECONDS = 6 * 3600
IP_LIMIT, IP_WINDOW = 60, 600          # tổng lượt tra / IP / 10 phút (bệnh viện có thể dùng chung 1 wifi → để rộng)
MISS_LIMIT = 20                        # lượt KHÔNG tìm thấy / IP / 10 phút (dò số điện thoại thì phần lớn là "không thấy")
_all_hits = FailLimiter(limit=IP_LIMIT, window=IP_WINDOW)
_miss_hits = FailLimiter(limit=MISS_LIMIT, window=IP_WINDOW)

_NEEDED = [COL_NAME, COL_PHONE, "_date", COL_EXAM_TIME, COL_SPECIALTY, COL_KHOA, COL_STATUS]
_BLANK = {"", "nan", "n/a", "na", "none", "-", "—", "chưa xác định"}
_WEEKDAYS = ("Thứ hai", "Thứ ba", "Thứ tư", "Thứ năm", "Thứ sáu", "Thứ bảy", "Chủ nhật")
_NAME_OK = re.compile(r"^[^\W\d_]+(?:[ .'’-]+[^\W\d_]+)*\.?$", re.UNICODE)


# ── Phiên / chống lạm dụng ──────────────────────────────────────────────────────────────────────────────────────
def new_state() -> dict:
    return {"lk_csrf": secrets.token_urlsafe(24), "lk_t0": int(time.time())}


def check_state(session_state, form, now_ts: float | None = None) -> str | None:
    now_ts = now_ts or time.time()
    token = session_state.get("lk_csrf")
    if not token or not hmac.compare_digest(str(token), str(form.get("csrf", ""))):
        return "Trang đã hết hạn. Vui lòng tải lại trang rồi nhập lại."
    if form.get("website"):                                   # ô ẩn (honeypot) — chỉ máy mới điền
        return "Không thể tra cứu lúc này."
    t0 = session_state.get("lk_t0") or 0
    if now_ts - t0 > MAX_AGE_SECONDS:
        return "Trang đã mở quá lâu. Vui lòng tải lại trang rồi nhập lại."
    if now_ts - t0 < MIN_FILL_SECONDS:
        return "Vui lòng kiểm tra lại thông tin rồi bấm Tra cứu."
    return None


def limited(ip: str) -> bool:
    return _all_hits.locked(ip or "?") or _miss_hits.locked(ip or "?")


def count(ip: str) -> None:
    _all_hits.fail(ip or "?")


def count_miss(ip: str) -> None:
    _miss_hits.fail(ip or "?")


def reset_for_tests() -> None:
    _all_hits._d.clear()
    _miss_hits._d.clear()


# ── Kiểm tra dữ liệu nhập ───────────────────────────────────────────────────────────────────────────────────────
def validate(form, allow_name_only: bool = True):
    """→ (dữ liệu sạch {'name','phone'}, lỗi {'form'|'name'|'phone': thông báo})."""
    name = RG.clean_text(form.get("name"), 80)
    raw_phone = RG.clean_text(form.get("phone"), 30)
    phone, errors = "", {}
    if raw_phone:
        phone = RG.normalize_phone(raw_phone)
        if not re.fullmatch(r"0\d{9}", phone):
            errors["phone"] = "Số điện thoại chưa đúng: cần đủ 10 chữ số, bắt đầu bằng số 0."
    if name and not _NAME_OK.fullmatch(name):
        errors["name"] = "Họ tên chỉ gồm chữ cái (không có số hoặc ký tự đặc biệt)."
    if not name and not raw_phone:
        errors["form"] = "Vui lòng nhập họ tên hoặc số điện thoại (chỉ cần một trong hai)."
    elif not errors and name and not phone:
        if not allow_name_only:
            errors["phone"] = "Vui lòng nhập số điện thoại để tra cứu."
        elif len(name.split()) < 2:
            errors["name"] = "Hãy nhập đầy đủ họ và tên (ít nhất 2 từ), hoặc nhập số điện thoại."
    return {"name": name, "phone": phone}, errors


# ── Dữ liệu ─────────────────────────────────────────────────────────────────────────────────────────────────────
def window(df, today: date) -> pd.DataFrame:
    """Chỉ giữ lịch từ LOOKBACK_DAYS ngày trước trở đi và các cột cần dùng (nhỏ → tra nhanh, và tránh giữ thừa dữ liệu cá nhân)."""
    if df is None or getattr(df, "empty", True) or "_date" not in df.columns:
        return pd.DataFrame(columns=_NEEDED)
    sub = df[df["_date"] >= pd.Timestamp(today - timedelta(days=LOOKBACK_DAYS))]
    return sub[[c for c in _NEEDED if c in sub.columns]].copy()


def mask_name(name: str) -> str:
    """'TRẦN VĂN QUỲNH' → 'T**N V*N Q***H' (giữ chữ đầu + chữ cuối mỗi từ)."""
    out = []
    for w in str(name or "").split():
        out.append(w if len(w) == 1 else w[0] + "*" if len(w) == 2 else w[0] + "*" * (len(w) - 2) + w[-1])
    return " ".join(out)


def _pkey(v) -> str:
    """SĐT lưu ở mọi dạng ('912345678', '+84 912 345 678', '0912.345.678') → một khoá '0912345678' (hoặc '' nếu không hợp lệ)."""
    return norm_phone_key(RG.normalize_phone(v))


def _text(v) -> str:
    s = str(v if v is not None else "").strip()
    return "" if s.lower() in _BLANK else s


def _same_name(query: str, stored: str) -> bool:
    return norm_name(query) == norm_name(stored) and accent_compare(query, stored)[0] != "conflict"    # TRẦN ≠ TRẢN


def find(df, name: str, phone: str, today: date) -> dict:
    """→ {"appts": [...], 'people': số người khớp, 'too_many': True nếu tra bằng tên một mình mà trùng quá nhiều người}."""
    pk = _pkey(phone) if phone else ""
    sub = window(df, today)
    items, people = [], set()
    for _, r in sub.iterrows():
        stored_name = str(r.get(COL_NAME, "") or "")
        stored_pk = _pkey(r.get(COL_PHONE, ""))
        if pk and stored_pk != pk:
            continue
        if name and not _same_name(name, stored_name):
            continue
        d = r["_date"].date()
        attended = _text(r.get(COL_STATUS, "")).upper() == STATUS_ATTENDED.upper()
        state = "done" if attended else "past" if d < today else "today" if d == today else "upcoming"
        etime = _text(r.get(COL_EXAM_TIME, ""))
        items.append({
            "date": d, "date_label": f"{_WEEKDAYS[d.weekday()]}, {d:%d/%m/%Y}", "state": state,
            "time": etime[:5] if ":" in etime else etime,
            "place": _text(r.get(COL_SPECIALTY, "")) or _text(r.get(COL_KHOA, "")),
            "name": mask_name(stored_name),
        })
        people.add((stored_pk, norm_name(stored_name)))
    if name and not phone and len(people) > NAME_ONLY_MAX_PEOPLE:
        return {"appts": [], "people": len(people), "too_many": True}
    items.sort(key=lambda x: (x["date"], x["time"] or "99"))
    return {"appts": items[:MAX_RESULTS], "people": len(people), "too_many": False, "more": max(0, len(items) - MAX_RESULTS)}
