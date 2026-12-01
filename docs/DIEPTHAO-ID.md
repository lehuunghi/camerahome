# Đăng nhập CameraHome bằng DIEPTHAO ID

CameraHome là OIDC client của `https://id.diepthao.net`, tương thích mã nguồn `lehuunghi/DIEPTHAOID`. Đăng nhập dùng Authorization Code, PKCE S256, state gắn với cookie trình duyệt và nonce. Thư viện OIDC kiểm tra chữ ký, issuer, audience và hạn ID token trước khi tạo phiên CameraHome.

## Thiết lập

1. Trong quản trị DIEPTHAO ID, đăng ký hoặc sửa client CameraHome. Đặt callback chính xác là `https://camera.nghi.org/auth/diepthao/callback`. Nếu cài CameraHome trên domain khác, dùng callback hiển thị trong quản trị CameraHome, được tạo từ `PUBLIC_ORIGIN` HTTPS.
2. Chọn client backend nếu dùng Client secret. Client công khai dùng PKCE cũng được hỗ trợ khi không đặt secret. Chỉ nhập secret trực tiếp trong quản trị CameraHome; không đưa vào Git, chat hoặc mã JavaScript.
3. Đăng nhập CameraHome bằng admin hiện có. Vào **Quản trị → Tài khoản → Đăng nhập bằng DIEPTHAO ID**.
4. Nhập Client ID và secret nếu client yêu cầu. Để trống secret để giữ giá trị đã lưu. Muốn chuyển sang client công khai, tích **Xóa secret đã lưu**.
5. Tạo tài khoản CameraHome và cấp quyền camera trước. Thêm mỗi liên kết theo một dòng `sub = tên-tài-khoản-CameraHome`, ví dụ `ma-dinh-danh-on-dinh = nguoi_xem`. Lấy `sub` của tài khoản ID từ quản trị ID, hoặc đăng nhập ID lần đầu để CameraHome hiển thị mã `sub` khi chưa được liên kết; không dùng email hoặc tên đăng nhập có thể thay đổi. Chỉ liên kết `sub` của chủ hệ thống với `admin` khi muốn cấp toàn quyền.
6. Bật đăng nhập ID và lưu. Các phiên CameraHome hiện có bị thu hồi khi lưu cấu hình; đăng nhập lại ở `/login`, chọn **Đăng nhập bằng DIEPTHAO ID**.

## Quyền và phiên

- Không tự tạo tài khoản, không tự liên kết email, không lấy quyền admin từ tên hoặc claim của ID. Tài khoản ID chưa liên kết bị từ chối.
- Tài khoản CameraHome bị khóa không thể đăng nhập qua ID. Mọi API và luồng camera vẫn dùng cơ chế phân quyền hiện có.
- Cấu hình và secret lưu trong `/app-data/diepthao-id.json`, quyền file `600`; API quản trị chỉ trả trạng thái đã có secret, không trả nội dung secret. Sao lưu file này trong nơi riêng được bảo vệ.
- Phiên CameraHome giữ cơ chế đăng nhập lâu dài hiện có. Đăng xuất CameraHome chỉ kết thúc phiên CameraHome; phiên SSO tại ID có thể còn hiệu lực. Khóa tài khoản chỉ ở ID không tự thu hồi phiên CameraHome đã cấp; hãy khóa tài khoản tương ứng tại CameraHome khi cần chặn ngay.
- Các lượt đăng nhập đang chờ hết hạn sau 10 phút và bị hủy khi web khởi động lại hoặc khi thay đổi cấu hình. Bắt đầu lại từ trang đăng nhập nếu gặp lỗi callback.
- Khi đổi sang Client ID khác, nhập secret mới hoặc chọn xóa secret cũ. Không giữ nhầm secret của client trước.

## Kiểm thử sau cấu hình

Thử đăng nhập thành công, hủy trên ID, callback sai state, tài khoản ID chưa liên kết và tài khoản CameraHome đã khóa. Dùng tài khoản chỉ được xem một camera để kiểm tra không truy cập được camera khác, trang quản trị hoặc bản ghi chưa được cấp quyền. Thử đăng xuất và đăng nhập lại để xác nhận SSO. Không tắt đăng nhập admin bằng mật khẩu cho đến khi kiểm thử hoàn tất.
