# Đàm thoại trên CameraHome

1. Mở Trực tiếp, chọn camera. Icon điện thoại xuất hiện sau khi hệ thống xác nhận camera có kênh nhận âm thanh PCMA/PCMU.
2. Nếu chưa có icon: Quản trị → Camera → Cài đặt camera → Đàm thoại Tapo. Nhập mật khẩu **tài khoản Tapo**, khác Camera Account. Mật khẩu gửi qua HTTPS, máy chủ chỉ lưu khóa SHA-256/MD5 trong cấu hình riêng để tương thích firmware; không lưu mật khẩu gốc. Khóa này vẫn là thông tin bí mật, không chia sẻ cấu hình chứa khóa.
3. Bấm gọi và cho phép micro. Chờ “Đang đàm thoại”, nói; bấm lại để tắt. Đổi camera, đóng trang, chuyển ứng dụng/tab hoặc mất mạng sẽ tắt micro; không tự bật lại micro sau khi nối mạng.
4. Tài khoản phụ cần cả quyền Xem trực tiếp, Đàm thoại và được cấp đúng camera. Chỉ quản trị được cấu hình khóa Tapo.

Micro yêu cầu HTTPS. Luôn yêu cầu trình duyệt bật echoCancellation, noiseSuppression, autoGainControl; thêm lọc dải giọng nói và nén mức âm. Khả năng khử vang phụ thuộc trình duyệt, thiết bị và camera. Dùng tai nghe nếu vẫn nghe tiếng vọng.

Âm thanh chỉ truyền trực tiếp trong bộ nhớ qua WebSocket cùng miền → engine → go2rtc → loa camera; không lưu micro thành file và không mở thêm cổng ra Internet. Khi mới kết nối/mạng bị chậm, không tích lũy tiếng nói để phát trễ. Mỗi camera nhận một cuộc gọi tại một thời điểm.

Kiểm thử tự động kiểm tra quyền theo camera, hủy xin micro, đóng cuộc gọi, ngắt mạng, hàng đợi giới hạn, PCM/WAV → PCMA bằng FFmpeg, không phát âm thanh khi chỉ kiểm tra khả năng. Cần người ở gần camera xác nhận âm thanh thực tế và độ vọng; không coi tín hiệu kết nối là bằng chứng loa đã phát rõ.
