# Kiểm chứng camera và các bước ghi hình

Trong Trực tiếp hoặc Quản trị → Camera, mỗi camera có bốn trạng thái riêng:

| Bước | Bằng chứng | Khi cảnh báo |
|---|---|---|
| Nhận hình | Khung hình mới từ luồng nhận diện | Quá 15 giây không có hình, ngoài thời gian khởi động |
| Nhận diện | Bộ phân tích cập nhật; thời điểm sự kiện lấy từ SQLite | Nhận diện chuyển động/âm thanh không cập nhật hoặc model tiếng khóc thiếu |
| Tạo video | Đoạn đệm đã đóng và file MP4 đã đăng ký | Luồng ghi không tiến triển quá 30 giây, sự kiện không xuất thành video hoặc ổ thiếu chỗ |
| Sao lưu | Xác nhận thành công của đích Drive/R2 hiện tại | Lỗi tải lên hoặc video chờ quá 5 phút; phát hiện cả trường hợp chưa vào hàng đợi |

Cảnh không có chuyển động không phải lỗi. “Đang nhận hình” không có nghĩa đã ghi hoặc sao lưu. Dấu thời gian ở bốn bước có ý nghĩa khác nhau; chỉ bước nhận diện/tạo video/sao lưu thể hiện lần tương ứng gần nhất. Khi không đọc được API, giao diện báo không đọc được trạng thái, không giữ màu xanh cũ.

Bộ ghi dừng FFmpeg nếu tệp đệm không tiến triển trong 15 giây. Sau khi dừng, bộ ghi thử mở lại sau 1, 2, 4 rồi tối đa 8 giây giữa các lần thử. Nếu dấu thời gian của một đoạn đã đóng nhảy quá xa so với lúc ghi tệp, bộ ghi dùng thời gian ghi tệp làm mốc ước tính và mở lại luồng của camera đó.

Bộ gom chốt clip sau 20 giây kể từ đoạn đã chọn cuối cùng. Nếu có đoạn đệm liền kề cùng phiên ghi đang chờ đủ 10 giây để xét sự kiện, bộ gom đợi kết quả. Với sự kiện kéo dài, clip được cắt ở ranh giới đoạn đệm trước khi vượt 178 giây.

Khi kho báo lỗi mạng, hệ thống thăm dò chính đích bị lỗi cách nhau 3 giây và đánh thức các tác vụ đang chờ ngay khi thăm dò thành công. Khi dịch vụ giới hạn API hoặc từ chối xác thực, hệ thống vẫn dùng thời gian chờ tăng dần. Video tiếp tục nằm trên máy chủ cho tới khi đích xác nhận.

Một tiến trình Drive ưu tiên clip trong 15 phút gần nhất, tiến trình còn lại tiếp tục từ clip cũ nhất. Nếu đích vẫn xác nhận clip trong lúc xử lý các clip tồn, trạng thái hiển thị tiến độ sao lưu. Lỗi tải lên hoặc đích lâu không xác nhận vẫn hiện cảnh báo.

## ONVIF: kiểm tra kết nối và kiểm chứng chuyển động là hai việc khác nhau

Tự kiểm tra riêng từng camera khi engine chạy; nút **Kiểm tra lại ONVIF** tạo lại phiên kiểm tra. Chỉ dùng Camera Account đã lưu trên máy chủ; nếu chưa có mục ONVIF riêng thì lấy từ luồng chính của chính camera đó. Camera có thể cấp cổng PullPoint khác cổng 2020; chỉ chấp nhận cùng IP camera, không chuyển thông tin đăng nhập tới IP/hostname khác. Mật khẩu, SOAP gốc và địa chỉ đăng ký không đưa ra trình duyệt/GitHub.

- Đang lắng nghe: GetCapabilities, CreatePullPointSubscription và PullMessages đã hoạt động.
- Đã nhận chuyển động thực tế: nhận thông báo motion đang bật có PropertyOperation=Changed. Bản tin Initialized không được coi là thử nghiệm chuyển động thành công.
- Không công bố dịch vụ: không thấy Events trong khả năng camera công bố; không suy diễn thành mọi firmware đều không hỗ trợ.
- Không hỗ trợ: camera trả lỗi ActionNotSupported/NotImplemented.
- Lỗi xác thực, kết nối và SOAP được phân biệt; không ghi nhãn “không hỗ trợ” khi camera chỉ mất mạng.

ONVIF hiện chỉ là chẩn đoán, chưa tự kích hoạt ghi hình. Bộ ghi chuyển động/tiếng khóc hiện tại vẫn hoạt động độc lập. Nguồn chuẩn: https://www.onvif.org/onvif/specs/core/ONVIF-Core-Specification.pdf (Pull-point event handling).

## Thử thực tế — cần người tại vị trí camera

Thực hiện lần lượt Ngoài cửa, Phòng bếp, Phòng khách, Phòng ngủ. Ghi giờ Việt Nam bắt đầu/kết thúc và kiểm tra thẻ nhớ Tapo cùng khoảng thời gian để đối chiếu. Đừng xóa bản ghi gốc trong quá trình thử.

1. **Ánh sáng ban ngày:** đi ngang, đi về phía camera, ở vùng xa và góc ảnh.
2. **Hồng ngoại:** thực hiện lại sau khi camera chuyển hồng ngoại thật. Không chỉ đổi màu ảnh trên trình duyệt. Thử cả quần áo gần màu nền.
3. **Đi chậm:** bước chậm 10–20 giây ở xa, dừng 15 giây, đi tiếp. Xác nhận có sự kiện và video; cảnh đứng yên lâu không được ghi liên tục do nhiễu/đồng hồ.
4. **Mất/kết nối mạng:** chỉ ngắt riêng camera thử. Đợi quá 45 giây để kiểm tra cảnh báo, kết nối lại, đợi hồi phục rồi tạo chuyển động mới. Xác nhận bốn bước phục hồi. Không ngắt máy chủ/router của toàn nhà chỉ để thử một camera.
5. **Kiểm tra đầu cuối:** đợi hoàn tất đoạn, mở Xem lại đúng ngày/camera/nguồn, phát video từ Drive/R2 và thử tua. ONVIF gửi sự kiện không tự chứng minh video đã sao lưu.

| Camera | Ban ngày | Hồng ngoại | Đi chậm | Mất mạng/nối lại | ONVIF motion thực tế |
|---|---|---|---|---|---|
| Ngoài cửa | Chưa thử | Chưa thử | Chưa thử | Chưa thử | Chờ bản tin Changed |
| Phòng bếp | Chưa thử | Chưa thử | Chưa thử | Chưa thử | Chờ bản tin Changed |
| Phòng khách | Chưa thử | Chưa thử | Chưa thử | Chưa thử | Chờ bản tin Changed |
| Phòng ngủ | Chưa thử | Chưa thử | Chưa thử | Chưa thử | Chờ bản tin Changed |

Bảng là mẫu ghi kết quả, không phải báo cáo các lần thử đã hoàn thành. Kiểm thử tự động kiểm tra điều kiện cảnh báo, lỗi giả lập, phân quyền, giao thức và chuyển động mẫu; không thay thế thử ánh sáng/người đi/mất mạng trên camera thật.

## Đối chiếu trên hệ thống hiện tại ngày 30/11/2026

| Camera | Công bố chủ đề motion | Đăng ký / PullMessages | Chuyển động có người trong bài thử |
|---|---|---|---|
| Ngoài cửa | Có | Đăng ký và nhận phản hồi thành công | Chưa kiểm chứng tại chỗ |
| Phòng bếp | Có | Đăng ký và nhận phản hồi thành công | Chưa kiểm chứng tại chỗ |
| Phòng khách | Có | Đăng ký và nhận phản hồi thành công | Chưa kiểm chứng tại chỗ |
| Phòng ngủ | Có | Đăng ký được nhưng camera ngắt kết nối khi PullMessages | Chưa kiểm chứng tại chỗ |

Phòng ngủ trả thành công GetCapabilities, GetEventProperties, CreatePullPointSubscription và Unsubscribe; bước PullMessages ngắt kết nối. Đã thử kết nối HTTP riêng, giới hạn 10 thông báo/10 giây và SetSynchronizationPoint; vẫn chưa nhận được phản hồi PullMessages. Đây là kết quả kiểm tra, chưa kết luận nguyên nhân firmware/phần cứng. Nhận diện bằng hình, ghi và sao lưu của CameraHome vẫn độc lập với ONVIF.
