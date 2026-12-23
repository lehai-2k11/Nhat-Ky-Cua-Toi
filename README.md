# Nhật ký của tôi — bản triển khai

Website viết và đọc bài với FastAPI, Jinja2, SQLAlchemy và PostgreSQL/SQLite.

## Có gì trong bản này?
- Đăng ký, đăng nhập, đăng xuất; tài khoản độc giả và quản trị.
- Hồ sơ công khai, giới thiệu, ảnh đại diện; theo dõi người viết.
- Viết bài, sửa bài, lưu nháp, riêng tư hoặc công khai.
- Chuyên mục và tìm kiếm theo tiêu đề.
- Lượt đọc, thích, bình luận và trả lời bình luận.
- Thông báo cơ bản khi có người theo dõi/thích/bình luận.
- Bảng quản trị quản lý chuyên mục, bài viết, bình luận, khóa/mở khóa tài khoản.
- Giao diện responsive, chế độ sáng/tối.

## Chạy local trên Windows
1. Cài Python 3.11+.
2. Mở thư mục dự án trong VS Code.
3. Tạo môi trường: `py -m venv .venv`
4. Kích hoạt: `.\.venv\Scripts\Activate.ps1`
5. Cài: `python -m pip install -r requirements.txt`
6. Sao chép `.env.example` thành `.env`, rồi thay `SECRET_KEY` và `ADMIN_PASSWORD`.
7. Chạy: `uvicorn app.main:app --reload`
8. Mở `http://127.0.0.1:8000`

Tạo SECRET_KEY mới:
`python -c "import secrets; print(secrets.token_urlsafe(48))"`

## Triển khai Render + GitHub
1. Tạo repository GitHub mới, tải lên TOÀN BỘ nội dung thư mục này. Không tải `.env`.
2. Trong Render chọn **New + → Blueprint**, kết nối repo và Render đọc `render.yaml`.
3. Khi được hỏi `ADMIN_PASSWORD`, nhập mật khẩu quản trị mạnh. `SECRET_KEY` được Render tự tạo.
4. Tạo PostgreSQL database trên Render (nếu gói tài khoản còn hỗ trợ), sau đó đặt `DATABASE_URL` trong Web Service thành **Internal Database URL** của database.
5. Deploy. Kiểm tra `/health`, rồi đăng nhập `/dang-nhap`.

Nếu không dùng Blueprint: tạo Web Service, Build Command `pip install -r requirements.txt`, Start Command `uvicorn app.main:app --host 0.0.0.0 --port $PORT`; thêm biến môi trường như trên.

## Lưu ý quan trọng
- Render filesystem thường không bền vững ở dịch vụ miễn phí. Ảnh đại diện lưu trong `app/static/uploads`; cần persistent disk hoặc object storage để giữ ảnh qua deploy/restart. Database PostgreSQL là nơi lưu nội dung/tài khoản.
- `create_all()` chỉ tạo bảng mới, không tự nâng cấp schema của database cũ. Bản này dùng schema mở rộng; tốt nhất tạo database mới hoặc backup trước khi chuyển dữ liệu cũ. Không trỏ bản mới vào database cũ đang có dữ liệu nếu chưa migrate.
- Đăng ký tài khoản đang mở công khai; quản trị viên có thể khóa tài khoản.
- Đây là nền tảng cá nhân nhỏ, chưa có xác minh email, khôi phục mật khẩu, giới hạn tốc độ, CAPTCHA, CSRF token đầy đủ, kiểm duyệt tự động hoặc sao lưu tự động. Không lưu thông tin nhạy cảm.
- Bài viết riêng tư chỉ chủ bài và quản trị viên xem được. Bản nháp không hiện công khai.
- `SECRET_KEY` phải được giữ cố định sau khi triển khai; thay đổi sẽ làm người dùng bị đăng xuất.
