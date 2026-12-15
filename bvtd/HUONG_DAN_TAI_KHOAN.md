# Phân quyền tài khoản: admin và chỉ-xem

## Hai loại tài khoản
| | **Admin** | **Chỉ-xem (viewer)** |
|---|---|---|
| Đăng nhập | email + mật khẩu + OTP (hoặc Google) như trước | **tên đăng nhập + mật khẩu** (không email, không OTP) |
| Được làm | mọi chức năng | chỉ xem **Báo cáo** và **Danh sách bệnh nhân** |
| Không được | — | sửa/xoá/thêm bệnh nhân, đổi trạng thái, nhập lịch, đối chiếu tái khám, gửi tin nhắn (SMS), xuất CSV, xem lịch sử thay đổi, nhật ký, quản lý tài khoản, tổng quan, lịch khám 3 ngày |

Tài khoản đã có từ trước **đều là admin** (cột `role` mặc định `admin`, không ai bị hạ quyền).

## Admin tạo / sửa tài khoản chỉ-xem
Menu **Hệ thống → Quản lý tài khoản** (`/quan-ly/tai-khoan`):
- **Tạo:** tên đăng nhập (3–30 ký tự: chữ thường không dấu, số, `.` `_` `-`), họ tên, mật khẩu (≥ 8 ký tự; có nút «Tạo ngẫu nhiên»). Đưa tên đăng nhập + mật khẩu cho người dùng.
- **Sửa:** đổi họ tên, **đặt lại mật khẩu** (để trống = giữ nguyên), **bật/tắt** đăng nhập. Đặt lại mật khẩu hoặc tắt tài khoản là **đăng xuất ngay** người đó khỏi mọi thiết bị.
- Trang này chỉ sửa được tài khoản chỉ-xem, **không đụng tới tài khoản admin**. Không có nút xoá (tắt là đủ).
- Mọi thao tác tạo/sửa ghi vào **Nhật ký truy cập** (không ghi mật khẩu). Lần bị chặn của tài khoản chỉ-xem cũng được ghi («Bị chặn»).

## Cách hoạt động (cho người bảo trì)
- Cổng phân quyền `_enforce_viewer_role` (app.py) chạy trước mọi request: tài khoản chỉ-xem chỉ vào được các endpoint trong `VIEWER_ENDPOINTS`. **Đây là danh sách được phép** — route mới thêm sau này mặc định **bị chặn** với tài khoản chỉ-xem. Muốn mở thêm trang cho họ: thêm tên endpoint vào danh sách này (và ẩn nút nguy hiểm trong template bằng `{% if not is_viewer %}`).
- Tên đăng nhập của tài khoản chỉ-xem lưu ở cột `email` của bảng `admin_users` (không có `@`, nên không bao giờ trùng email admin/Google).
- Quên mật khẩu bằng email không áp dụng cho tài khoản chỉ-xem: nhờ admin đặt lại.
- Đăng nhập sai 8 lần / 15 phút (theo IP + tên đăng nhập) hoặc 40 lần / 15 phút (theo IP) thì bị tạm khoá — áp dụng cho cả admin.
- Cơ sở dữ liệu: cột `admin_users.role` tự thêm khi khởi động (`ALTER … IF NOT EXISTS`). Test: `python -m unittest tests.test_roles`.
