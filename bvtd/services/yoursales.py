"""
services/yoursales.py — nhà cung cấp SMS Brandname YourSales (tin CSKH, gửi từng tin).

Tài liệu: https://docs.yoursales.vn  (SMS Brandname → API gửi tin nhắn CSKH)
  POST {YOURSALES_BASE_URL}{YOURSALES_SEND_PATH}      mặc định https://api.yoursales.vn/api/public/sms/send
  Header : Authorization: Basic {YOURSALES_API_KEY} · Content-Type/Accept: application/json
  Body   : {"phone": "84xxxxxxxxx", "msg": "...", "brand": "...", "tracking_id": "..."}
  200/201: {"message": "...", "msg_id": "<uuid>", "status": "200"}   (hoặc {"data": {"msg_id": ...}})
  Trạng thái giao tin: YourSales gọi GET webhook /sms/webhook/yoursales (xem app.py).

Cách phân loại kết quả (khớp với process_queue của sms.py — KHÔNG BAO GIỜ gửi đôi):
  • Không kết nối được tới máy chủ / 429 / lỗi cấu hình trước khi gửi → lỗi TẠM (retryable), tự thử lại tối đa 3 lần.
  • 4xx (sai brand, sai nội dung, sai số…)                           → lỗi VĨNH VIỄN (failed).
  • Hết thời gian chờ sau khi đã gửi request / 5xx / phản hồi lạ    → ném ngoại lệ ⇒ trạng thái `unknown`
    (không biết tin đã đi hay chưa → KHÔNG tự gửi lại, nhân viên kiểm tra rồi mới quyết).
"""
from __future__ import annotations

import re

import requests

from services.sms import Provider, SendResult, cfg

DEFAULT_BASE_URL = "https://api.yoursales.vn"
DEFAULT_SEND_PATH = "/api/public/sms/send"


class YourSalesUncertain(Exception):
    """Không rõ YourSales đã nhận tin hay chưa → để process_queue đánh dấu `unknown`."""


def to_msisdn(phone: str) -> str:
    """0912345678 → 84912345678 (định dạng quốc tế không dấu +)."""
    p = re.sub(r"\D", "", str(phone or ""))
    if p.startswith("84"):
        return p
    return "84" + p[1:] if p.startswith("0") else p


def api_key() -> str:
    """Chuỗi API key YourSales (đúng như được cấp; đưa thẳng vào `Authorization: Basic …`)."""
    k = str(cfg("YOURSALES_API_KEY", "")).strip()
    if k.lower().startswith("basic "):
        k = k[6:].strip()
    return k


def _timeout() -> float:
    try:
        return max(1.0, float(cfg("YOURSALES_TIMEOUT", 10)))
    except (TypeError, ValueError):
        return 10.0


def _msg_id(data) -> str:
    if not isinstance(data, dict):
        return ""
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    return str(data.get("msg_id") or inner.get("msg_id") or "")


def _err_text(resp, data) -> str:
    msg = ""
    if isinstance(data, dict):
        msg = str(data.get("message") or data.get("error") or "")
    return f"YourSales HTTP {resp.status_code}: {msg or (resp.text or '')[:150]}".strip()[:300]


class YourSalesProvider(Provider):
    name = "yoursales"
    real = True

    def __init__(self, session=None):
        self.session = session or requests.Session()

    def send(self, phone: str, text: str, brand: str, ref: str) -> SendResult:
        key = api_key()
        if not key:
            return SendResult(False, error="Chưa cấu hình YOURSALES_API_KEY.", retryable=False)
        url = str(cfg("YOURSALES_BASE_URL", DEFAULT_BASE_URL)).rstrip("/") + str(cfg("YOURSALES_SEND_PATH", DEFAULT_SEND_PATH))
        body = {"phone": to_msisdn(phone), "msg": text, "brand": brand, "tracking_id": str(ref).replace("#", "-")}
        headers = {"Authorization": f"Basic {key}", "Content-Type": "application/json", "Accept": "application/json"}
        try:
            resp = self.session.post(url, json=body, headers=headers, timeout=_timeout())
        except (requests.ConnectTimeout, requests.exceptions.ConnectionError) as e:      # chưa tới được máy chủ → chắc chắn CHƯA gửi
            return SendResult(False, error=f"Không kết nối được YourSales: {type(e).__name__}", retryable=True)
        except requests.RequestException as e:                                          # đã gửi request nhưng không có phản hồi → không rõ
            raise YourSalesUncertain(f"Không rõ kết quả (không nhận được phản hồi): {type(e).__name__}") from e
        try:
            data = resp.json()
        except ValueError:
            data = None
        if resp.status_code in (200, 201):
            mid = _msg_id(data)
            if mid:
                return SendResult(True, msg_id=mid)
            raise YourSalesUncertain(f"Phản hồi {resp.status_code} nhưng không có msg_id: {(resp.text or '')[:150]}")
        if resp.status_code == 429:
            return SendResult(False, error=_err_text(resp, data), retryable=True)
        if resp.status_code in (401, 403):
            return SendResult(False, error=_err_text(resp, data) + " — kiểm tra YOURSALES_API_KEY / quyền dùng brandname.", retryable=False)
        if 400 <= resp.status_code < 500:
            return SendResult(False, error=_err_text(resp, data), retryable=False)
        raise YourSalesUncertain(_err_text(resp, data))                                  # 5xx: máy chủ có thể đã nhận tin
