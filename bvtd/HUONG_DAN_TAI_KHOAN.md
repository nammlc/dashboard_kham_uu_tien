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

## Bệnh nhân tự tra lại lịch hẹn (`/tra-cuu`, công khai)
Trang không cần đăng nhập: bệnh nhân nhập **số điện thoại và/hoặc họ tên** — chỉ cần một trong hai (nhập cả hai thì phải khớp cả hai). Link nằm ở trang đăng ký và trang «Đăng ký thành công».
- Chỉ hiện **ngày, giờ, chuyên khoa/khoa, trạng thái** và **họ tên đã che** (T**N V*N A*); không hiện SĐT, địa chỉ, CCCD. Chỉ tra lịch từ 14 ngày trước trở đi.
- Tra bằng họ tên một mình: phải đủ họ + tên (≥ 2 từ); nếu trùng quá 3 người thì **không hiện gì** và yêu cầu nhập thêm SĐT.
- Gõ có dấu hoặc không dấu đều được (TRẦN và TRẢN là hai tên khác nhau).
- Chống lạm dụng: tối đa 60 lượt / 10 phút / IP, và 20 lượt «không tìm thấy» / 10 phút / IP; có CSRF + ô ẩn chống máy; trang không được lưu bộ nhớ đệm/không lập chỉ mục. Bị chặn thì ghi vào Nhật ký truy cập (không ghi SĐT).
- Cấu hình (biến môi trường): `LOOKUP_ENABLED=0` tắt hẳn trang; `LOOKUP_ALLOW_NAME_ONLY=0` bắt buộc nhập SĐT (không cho tra bằng tên một mình — an toàn hơn về riêng tư). `SMS_HOTLINE` được hiện làm số hỗ trợ.
- Đơn vừa đăng ký tra cứu thấy ngay; lịch do nhân viên sửa/nhập thì trang tra cứu cập nhật trong tối đa 30 giây.

## Email báo admin khi có người mới đặt lịch
Khi bệnh nhân bấm gửi đăng ký ở `/dang-ky` và **đơn được ghi thành công**, hệ thống gửi email cho admin (chạy nền, không làm chậm trang của bệnh nhân).
- **Cần cấu hình email gửi đi** (đã dùng cho «Quên mật khẩu»): `GMAIL_USER` + `GMAIL_APP_PASSWORD` (hoặc `SMTP_HOST`, `SMTP_FROM`, …). Chưa cấu hình thì không gửi (đơn vẫn được ghi bình thường).
- **Người nhận:** `REG_NOTIFY_EMAILS="a@benhvien.vn, b@benhvien.vn"`. Để trống = tất cả tài khoản **admin đang bật** có email (tài khoản chỉ-xem không nhận).
- **Tắt:** `REG_NOTIFY=0`. Đặt `ADMIN_BASE_URL` (vd `https://quanly.ten-mien.vn`) để trong email có link mở danh sách bệnh nhân.
- **Nội dung tối thiểu:** họ tên, năm sinh, số điện thoại, ngày giờ khám, chuyên khoa — **không** có địa chỉ, CCCD, triệu chứng. Tiêu đề chỉ chứa ngày khám.
- **Không báo** đơn trùng (bấm gửi 2 lần), đơn nhập sai, đơn bị giới hạn, hoặc đơn ghi dữ liệu lỗi.
- **Chống ngập hộp thư:** tối đa 40 email báo / giờ; quá mức thì bỏ qua email (đơn vẫn được ghi đủ, có ghi log).
