import os

class Config:
    # ── Bảo mật ──────────────────────────────────────────────────────────────
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-thay-doi-truoc-khi-deploy")

    # ── Google OAuth (cho nút "Đăng nhập bằng Google") ───────────────────────
    GOOGLE_CLIENT_ID     = os.environ.get("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
    # Tuỳ chọn: ép địa chỉ callback (vd https://quanly.example.com/login/google/callback) khi proxy không gửi đúng
    # X-Forwarded-Proto/Host. Để trống = tự lấy theo địa chỉ trang đang mở. PHẢI trùng "Authorized redirect URI" trên Google.
    GOOGLE_REDIRECT_URI  = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()

    # ── Danh sách email được phép đăng nhập (phân cách bởi dấu phẩy) ─────────
    ALLOWED_EMAILS = set(
        e.strip() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()
    )

    # ── Xác minh quyền sở hữu website với công cụ tìm kiếm (tuỳ chọn): chỉ dán phần "content" của thẻ meta ──
    GOOGLE_SITE_VERIFICATION = os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip()
    BING_SITE_VERIFICATION   = os.environ.get("BING_SITE_VERIFICATION", "").strip()

    # ── Xác thực 2 bước (mã OTP 6 số từ Google Authenticator) sau khi đăng nhập bằng mật khẩu / Google ──
    # 1 = bắt buộc với mọi admin (lần đăng nhập đầu sẽ hiện mã QR để quét). 0 = tắt (chỉ dùng khi khẩn cấp).
    TWO_FACTOR_ENABLED = os.environ.get("TWO_FACTOR_ENABLED", "1") != "0"
    TWO_FACTOR_ISSUER  = os.environ.get("TWO_FACTOR_ISSUER", "BVĐK Tâm Đức Cầu Quan").strip() or "BVĐK Tâm Đức Cầu Quan"

    # Cho phép "Quên mật khẩu" bằng mã OTP của Google Authenticator (không cần email). 0 = chỉ cho đặt lại qua liên kết email.
    PASSWORD_RESET_VIA_OTP = os.environ.get("PASSWORD_RESET_VIA_OTP", "1") != "0"

    # ── Gửi email (quên mật khẩu / đổi điện thoại) — xem HUONG_DAN_QUEN_MAT_KHAU.md ──
    # Chưa điền SMTP_HOST + SMTP_FROM (hoặc SMTP_USER) + ADMIN_BASE_URL thì các liên kết "Quên mật khẩu", "Mất điện thoại" tự ẩn.
    # LỐI TẮT GMAIL: chỉ cần GMAIL_USER + GMAIL_APP_PASSWORD (+ ADMIN_BASE_URL) — tự dùng smtp.gmail.com:587.
    # GMAIL_APP_PASSWORD là "Mật khẩu ứng dụng" 16 ký tự do Google cấp (KHÔNG phải mật khẩu Gmail); dấu cách Google hiển thị được tự bỏ.
    GMAIL_USER         = os.environ.get("GMAIL_USER", "").strip()
    GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    # SMTP_* tự điền theo Gmail nếu có GMAIL_USER; đặt SMTP_* riêng thì ưu tiên giá trị đó (dùng cho nhà cung cấp email khác).
    SMTP_HOST     = os.environ.get("SMTP_HOST", "").strip() or ("smtp.gmail.com" if GMAIL_USER else "")
    SMTP_PORT     = int(os.environ.get("SMTP_PORT", "587") or 587)
    SMTP_USER     = os.environ.get("SMTP_USER", "").strip() or GMAIL_USER
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "") or GMAIL_APP_PASSWORD
    SMTP_FROM     = os.environ.get("SMTP_FROM", "").strip() or (f"{TWO_FACTOR_ISSUER} <{GMAIL_USER}>" if GMAIL_USER else "")   # vd: BVĐK Tâm Đức <no-reply@benhvien.vn>
    SMTP_SECURITY = os.environ.get("SMTP_SECURITY", "starttls").strip().lower()    # starttls | ssl | none

    # Địa chỉ gốc của trang ADMIN, dùng dựng liên kết trong email (KHÔNG lấy từ header Host để tránh bị giả mạo địa chỉ).
    ADMIN_BASE_URL = os.environ.get("ADMIN_BASE_URL", "").strip().rstrip("/")  # vd: https://quanly.ten-mien.vn

    # ── Phiên đăng nhập admin: sau N phút KHÔNG thao tác trên trang web thì tự đăng xuất ──
    SESSION_IDLE_MINUTES = int(os.environ.get("SESSION_IDLE_MINUTES", "15"))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_HTTPONLY = True

    # ── Cơ sở dữ liệu PostgreSQL: bảng admin_users (tài khoản admin) + access_log (nhật ký truy cập) ──
    # Dạng: postgresql://USER:MAT_KHAU@HOST:5432/TEN_DB   (mật khẩu có ký tự đặc biệt phải mã hoá URL, vd @ → %40)
    # Trên Coolify: dùng "Postgres URL (internal)" của database đã tạo. Xem HUONG_DAN_POSTGRES.md.
    DATABASE_URL = os.environ.get("DATABASE_URL", "")
    ACCESS_LOG_ENABLED = os.environ.get("ACCESS_LOG_ENABLED", "1") != "0"
    LOG_RETENTION_DAYS = int(os.environ.get("LOG_RETENTION_DAYS", "90"))        # nhật ký cũ hơn N ngày tự xoá

    # ── Mật khẩu admin LẦN ĐẦU (chỉ dùng để tạo tài khoản khi bảng admin_users còn trống) ──────────
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

    # ── SMS (nhắc lịch) ───────────────────────────────────────────────────────
    SMS_PROVIDER      = os.environ.get("SMS_PROVIDER", "sandbox")              # sandbox = chỉ thử, không gửi ra ngoài
    SMS_BRANDNAME     = os.environ.get("SMS_BRANDNAME", "")                    # tối đa 11 ký tự, chữ+số không dấu
    SMS_HOTLINE       = os.environ.get("SMS_HOTLINE", "")                      # SĐT bệnh viện ghi trong tin
    SMS_ADMIN_EMAILS  = os.environ.get("SMS_ADMIN_EMAILS", "")                 # email được gửi tin, cách nhau bằng dấu phẩy; trống = không ai
    SMS_STRIP_ACCENTS = os.environ.get("SMS_STRIP_ACCENTS", "1")
    SMS_QUIET_START   = os.environ.get("SMS_QUIET_START", "22:00")
    SMS_QUIET_END     = os.environ.get("SMS_QUIET_END", "07:00")
    SMS_AUTO_WINDOW   = os.environ.get("SMS_AUTO_WINDOW", "17:00-21:30")
    SMS_MAX_RECIPIENTS    = int(os.environ.get("SMS_MAX_RECIPIENTS", "1000"))      # tối đa người nhận mỗi lần gửi
    SMS_PRICE_PER_SEGMENT = int(os.environ.get("SMS_PRICE_PER_SEGMENT", "450"))    # đ/tin — chỉ để ước tính chi phí
    # YourSales (SMS_PROVIDER=yoursales) — API key tuyệt đối KHÔNG ghi vào code/git, chỉ đặt ở biến môi trường
    YOURSALES_API_KEY       = os.environ.get("YOURSALES_API_KEY", "")
    YOURSALES_BASE_URL      = os.environ.get("YOURSALES_BASE_URL", "https://api.yoursales.vn")
    YOURSALES_SEND_PATH     = os.environ.get("YOURSALES_SEND_PATH", "/api/public/sms/send")
    YOURSALES_TIMEOUT       = os.environ.get("YOURSALES_TIMEOUT", "10")
    YOURSALES_WEBHOOK_TOKEN = os.environ.get("YOURSALES_WEBHOOK_TOKEN", "")        # chuỗi bí mật gắn vào URL webhook (?token=...)

    # ── Google Sheets ─────────────────────────────────────────────────────────
    SHEET_ID   = os.environ.get("SHEET_ID", "1EYiRA3ar41aue8DlbWA7JTKoLL0M2tiLTcZINhdMfTs")
    SHEET_NAME = os.environ.get("SHEET_NAME", "Câu trả lời biểu mẫu 1")
    # Nơi lưu dữ liệu bệnh nhân: "sheets" (Google Sheet, mặc định) hoặc "postgres" (đọc trong services/sheets.py)
    STORAGE_BACKEND = os.environ.get("STORAGE_BACKEND", "sheets")
    # Tab bản sao chỉ-đọc mà lệnh export-sheet ghi (KHÔNG bao giờ là tab gốc)
    SHEET_MIRROR_NAME = os.environ.get("SHEET_MIRROR_NAME", "Bản sao từ CSDL (chỉ đọc)")

    # ── Trang đăng ký khám công khai (/dang-ky). Đặt REG_ENABLED=0 để tạm đóng ──────────
    REG_ENABLED = os.environ.get("REG_ENABLED", "1") != "0"
    # ── Email báo admin khi có người mới đặt lịch (cần SMTP_* hoặc GMAIL_* ở trên).
    # REG_NOTIFY=0 → tắt. REG_NOTIFY_EMAILS="a@x.vn, b@y.vn" → người nhận; để trống = tất cả tài khoản admin đang bật.
    REG_NOTIFY = os.environ.get("REG_NOTIFY", "1") != "0"
    REG_NOTIFY_EMAILS = os.environ.get("REG_NOTIFY_EMAILS", "").strip()
    # ── Trang tra lại lịch hẹn công khai (/tra-cuu). LOOKUP_ENABLED=0 → tắt hẳn (404).
    # LOOKUP_ALLOW_NAME_ONLY=0 → bắt buộc nhập số điện thoại (không cho tra bằng họ tên một mình — an toàn hơn về riêng tư).
    LOOKUP_ENABLED = os.environ.get("LOOKUP_ENABLED", "1") != "0"
    LOOKUP_ALLOW_NAME_ONLY = os.environ.get("LOOKUP_ALLOW_NAME_ONLY", "1") != "0"

    # ── Upload (file Excel Minh Lộ) ──────────────────────────────────────────
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024   # tối đa 10MB

    # ── Cache ─────────────────────────────────────────────────────────────────
    CACHE_TYPE           = "SimpleCache"
    CACHE_DEFAULT_TIMEOUT = 300   # 5 phút


class ProductionConfig(Config):
    DEBUG = False


class DevelopmentConfig(Config):
    DEBUG = True
    CACHE_DEFAULT_TIMEOUT = 30
