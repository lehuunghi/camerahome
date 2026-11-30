# Cài đặt và sử dụng CameraHome

Bản hiện tại chạy độc lập bằng **Rust web + engine Python/FFmpeg + go2rtc**: 3 container, không cần Frigate. Rclone được cài tự động bên trong image để truyền dữ liệu, không phải dịch vụ thứ tư và không cần cài trên máy xem camera.

## 1. Chuẩn bị

- Mini PC hoặc VPS Ubuntu 22.04/24.04 hay Debian 12, Docker tương thích Linux amd64. Có quyền root/sudo và systemd.
- Khuyến nghị cho 4 camera: CPU 4 lõi, RAM 4 GB trở lên, ổ còn ít nhất 10 GB. CPU thực tế tùy codec, FPS, chuyển mã live và nhận diện âm thanh. Bộ ghi dừng nhận thêm khi ổ còn dưới 2 GiB, giữ video chưa sao lưu.
- Máy chủ phải truy cập được IP LAN camera qua mạng trực tiếp hoặc VPN đã thiết lập. Cài trên VPS không tự tạo đường vào LAN nhà bạn.
- Camera Tapo hỗ trợ RTSP, bật **Camera Account** trong app Tapo. Tài khoản này khác tài khoản TP-Link cloud.
- Một tên miền trỏ tới máy chủ hoặc proxy đã định tuyến đúng; aaPanel cài Nginx và có HTTPS hợp lệ cho tên miền.
- Mạng tải được image Docker, gói Python/Rust và model YAMNet từ nguồn chính thức. Nếu tải model thất bại, cài đặt dừng để kiểm tra; không báo hoàn tất phần tiếng khóc khi chưa có model.

## 2. Cài một lần

Trong **aaPanel → Terminal**, chạy bằng root (đổi domain nếu cài máy khác):

```bash
curl -fsSL https://raw.githubusercontent.com/lehuunghi/camerahome/main/bootstrap.sh -o /tmp/camerahome-install.sh && bash /tmp/camerahome-install.sh --domain camera.nghi.org --subnet 192.168.88
```

Nếu dùng tài khoản thường, thêm `sudo` trước `bash /tmp/camerahome-install.sh`.

Bộ cài tự chuẩn bị Docker/Compose nếu chưa có, các thư mục dữ liệu, tài khoản admin, khóa proxy, cấu hình camera rỗng, model tiếng khóc, 3 image/container và dịch vụ dò LAN/dọn bản ghi. Nhập mật khẩu admin trên Terminal khi được hỏi; mật khẩu không hiện và không được đưa lên GitHub.

Mặc định cài mới **lưu cục bộ 7 ngày**, Drive/R2 tắt cho đến khi bạn kết nối và bật trên website. Cài lại không ghi đè mật khẩu, video, camera, OAuth, khóa R2 hoặc chính sách hiện có. Script vẫn áp dụng domain/subnet được truyền vào, vì vậy dùng `update.sh` cho việc nâng phiên bản thường ngày.

Cổng ứng dụng chỉ nghe `127.0.0.1:8180`; engine/go2rtc không công khai cổng. Muốn đổi cổng nội bộ dùng `--port 8181`. Script không tự chỉnh site Nginx hoặc cấp SSL của aaPanel.

## 3. Gắn tên miền aaPanel — chỉ làm một lần

1. Tạo website tên miền, ví dụ `camera.nghi.org`, trong aaPanel. Bật chứng chỉ SSL hợp lệ và buộc HTTPS.
2. Mở file **`/opt/camerahome-data/aapanel-proxy.conf`** trên máy chủ.
3. Trong cấu hình Nginx của site, đặt các khối `location` từ file đó **bên trong `server {}` đang phục vụ HTTPS**. Thay khối `location /` cũ nếu đã có; không thêm hai khối giống nhau và không bật thêm một reverse proxy khác trùng đường dẫn. Giữ các khối chứng chỉ/ACME do aaPanel quản lý.
4. Kiểm tra cấu hình Nginx bằng nút kiểm tra/lưu của aaPanel rồi reload Nginx.
5. Mở `https://camera.nghi.org/login`, đăng nhập `admin` bằng mật khẩu vừa đặt.

Mẫu bao gồm WebSocket, timeout và header bắt buộc. Header bí mật nằm riêng trong `/opt/camerahome-auth/proxy-headers.conf`; không dán nội dung bí mật vào chat hay GitHub. `/drive/callback` tắt access log để không lưu mã OAuth. Không mở cổng 8180/1984/8554/5000 ra Internet. Nếu có proxy phía trước, proxy đó cũng phải hỗ trợ WebSocket và chuyển đúng tên miền/HTTPS.

**Không thể tự điền OAuth Google hay khóa R2 bằng lệnh cài:** bạn cấp quyền và nhập các thông tin riêng một lần trên website. Script không cần mật khẩu Google của bạn.

## 4. Thêm camera và đặt tên

Quản trị → **Camera** → Thêm camera:

- Mã camera ổn định, ví dụ `ngu`, `bep`, `khach`, `Cuu`.
- Tên hiển thị, ví dụ **Phòng ngủ**. Có thể sửa sau bằng nút Lưu tên camera.
- IP, tên và mật khẩu Camera Account. Chọn chuyển động / tiếng khóc / kết hợp.
- MAC hoặc tự học MAC khi máy chủ cùng LAN trực tiếp. Qua router/VPN, ưu tiên đặt DHCP reservation tại router; MAC không đi xuyên mạng định tuyến.

Tên hiển thị không đổi mã camera, quyền tài khoản hay video cũ. Thư mục dùng tên tại thời điểm ghi; video mới dùng tên mới sau khi đổi. Một số ký tự không hợp lệ trong đường dẫn được thay bằng dấu gạch dưới.

## 5. Bật sao lưu

Quản trị → **Sao lưu** gom công tắc tổng, lưu máy chủ, Drive/R2 và thông tin kết nối.

### Google Drive: OAuth riêng

1. Trong Google Cloud, bật Google Drive API. Tạo OAuth Client loại **Web application**.
2. Đăng ký redirect URI đúng **`https://TEN-MIEN/drive/callback`**, ví dụ `https://camera.nghi.org/drive/callback`.
3. Nếu ứng dụng OAuth đang thử nghiệm, thêm tài khoản Google vào Test users. Chế độ thử nghiệm có thể làm quyền cấp hết hạn; khi dùng lâu dài cần cấu hình trạng thái phù hợp với tài khoản/tổ chức.
4. Trên website, nhập OAuth Client ID/Secret, chọn thư mục rồi bấm kết nối và cấp quyền trên Google.
5. Bật sao lưu Drive và lưu công tắc.

Không cần tải rclone hoặc chạy `rclone authorize` trên máy tính. Quyền `drive.file` chỉ truy cập file/thư mục ứng dụng được cấp quyền hoặc tự tạo; không mặc định thấy toàn bộ 100 TB của tài khoản.

### Cloudflare R2

Tạo bucket và API token có quyền đọc/ghi/xóa đối tượng trong bucket. Nhập Account ID, bucket, prefix, Access Key ID và Secret Access Key tại Quản trị → Sao lưu; kiểm tra/lưu rồi bật R2. Không cần public bucket. Giữ nguyên prefix khi cập nhật để danh sách bản ghi trỏ đúng nơi.

### Quy trình tự động

| Công tắc | Xử lý video đã hoàn tất |
|---|---|
| R2 + Drive, tắt lưu máy chủ | Máy chủ → xác minh R2 → xóa file tạm → truyền R2 sang Drive qua RAM/mạng máy chủ |
| Chỉ Drive, tắt R2 và lưu máy chủ | Máy chủ → xác minh Drive → xóa file tạm |
| Bật lưu máy chủ | Giữ thêm bản cục bộ theo thời gian đã đặt |
| Không bật đám mây, vẫn lưu máy chủ | Ghi cục bộ |
| Tắt công tắc tổng | Dừng ghi sự kiện và tải lên, giữ các lựa chọn khác |
| Tắt cả ba nơi lưu | Không tiếp tục ghi nếu không có đích lưu |

File chưa sao lưu thành công được giữ để thử lại. Chọn nguồn **Máy chủ** sẽ không thấy file tạm khi đã tắt lưu máy chủ; xem bản đã xác nhận ở Drive/R2.

Cấu trúc ở ngay thư mục Drive/prefix R2 đã chọn:

```text
2026-11-28/Phòng ngủ/21.35.00--ngu.mp4
```

Không có thư mục `recordings`, không có tầng giờ `13`, `14`. Ngày và giờ là Việt Nam. Mã cuối tên file giúp phân quyền chính xác khi đổi tên hoặc có camera trùng tên. Video giữ luồng HD gốc và audio AAC, không nén AV1 lại bằng CPU; cắt tối đa khoảng 3 phút theo keyframe, sự kiện ngắn thì clip ngắn.

## 6. Xem trực tiếp và xem lại

- **Trực tiếp:** chọn camera, bật tiếng, chọn chất lượng; zoom/kéo ảnh, toàn màn hình. PTZ chỉ dùng được khi camera hỗ trợ ONVIF/PTZ.
- **Xem lại:** chọn ngày/camera. Nguồn xem lại chọn tại Quản trị → Lưu trữ & xem lại.
- Kéo thanh tua để chọn mốc giờ, phóng/thu thanh thời gian từ cả ngày tới từng phút; kéo trái/phải hoặc dùng hai ngón. Khoảng không có video được bỏ qua khi chuyển đoạn.
- Tua nhanh/chậm và tải clip bằng icon. Drive đọc trực tiếp bằng file ID/OAuth và hỗ trợ byte range; R2 đọc riêng tư qua máy chủ.
- Toàn màn hình có thanh điều khiển phủ trên hình, không làm nhỏ video. Tự ẩn sau 4 giây; chạm hình để hiện. Điện thoại dùng khóa hướng ngang nếu hỗ trợ, hoặc hiển thị ngang dự phòng.

## 7. Quản trị dữ liệu và tài khoản

- **Lưu trữ & xem lại:** đặt thời gian giữ cục bộ/R2 theo giờ hoặc ngày; Drive theo ngày. Giá trị 0 ở các tùy chọn hạn lưu là không tự hết hạn. Khi tắt lưu máy chủ, thời gian lưu cục bộ không trì hoãn việc xóa file tạm đã xác nhận.
- **Xóa theo ngày:** chọn một ngày/khoảng ngày và nguồn, kiểm tra số video, nhập `XOA` để xóa vĩnh viễn. Ngày tính theo Việt Nam. Nguồn không chọn được giữ; xóa bản gốc có thể hủy lượt tải lên đang phụ thuộc vào nó. Bản đã xóa không được tự tải lên lại.
- **Xóa toàn bộ máy chủ:** nút riêng chỉ xóa cục bộ, giữ cloud, yêu cầu `XOA TAT CA`. Không dùng nút này nếu chỉ định xóa vài ngày.
- **Tài khoản:** thêm/sửa/khóa, quyền camera và quyền live/xem lại/PTZ/cài đặt. Mật khẩu tối thiểu 6 ký tự. Admin có toàn quyền.
- **Cài đặt chung:** đổi tên website. Đăng xuất ở menu của ứng dụng.

## 8. Cập nhật

Không chạy lại bộ cài trên máy đang dùng chỉ để cập nhật mã nguồn. Chạy:

```bash
cd /opt/camerahome
sudo bash update.sh
```

Máy cũ chưa có `update.sh` có thể lấy bộ cập nhật mới mà không checkout đè trước khi sao lưu:

```bash
curl -fsSL https://raw.githubusercontent.com/lehuunghi/camerahome/main/update.sh -o /tmp/camerahome-update.sh && sudo bash /tmp/camerahome-update.sh
```

Script tự lấy domain/subnet/cổng từ container đang chạy nếu file `.env` cũ chưa có các trường này. Script từ chối ghi đè source có thay đổi cục bộ, sao lưu cấu hình/credential/chỉ mục (không sao chép toàn bộ video), giữ image cũ bằng tag `before-...`, tải main, build và chạy kiểm thử trước khi thay container, sau đó kiểm tra dịch vụ. Không xóa video hoặc đổi công tắc sao lưu. Sao lưu ngoài máy chủ riêng vẫn cần thiết nếu muốn khôi phục khi mất ổ/VPS.

Nếu build/test lỗi, dừng ở lỗi đó; container cũ chưa bị thay. Nếu lỗi xảy ra ở bước khởi động/healthcheck, xem log và có thể quay lại:

```bash
# Thay STAMP bằng mốc được ghi ở /opt/camerahome-data/upgrade-backups/
cd /opt/camerahome
sudo git checkout --detach "$(cat /opt/camerahome-data/upgrade-backups/STAMP/commit)"
sudo docker tag camerahome-camerahome:before-STAMP camerahome-camerahome:latest
sudo docker tag camerahome-engine:before-STAMP camerahome-engine:latest
sudo docker compose -p camerahome -f deploy/native.compose.yaml up -d --no-build
```

Không tự ghi đè chỉ mục/video đang ghi bằng bản sao cũ. Khôi phục database chỉ khi đã dừng engine và hiểu các video/bản sao được tạo sau mốc backup. Với thay đổi schema không tương thích, cần xem hướng dẫn của phiên bản trước khi rollback.

## 9. Kiểm tra/lỗi thường gặp

```bash
cd /opt/camerahome
docker compose -p camerahome -f deploy/native.compose.yaml ps
docker compose -p camerahome -f deploy/native.compose.yaml logs --tail=100
sudo python3 deploy/healthcheck.py
systemctl status camerahome-lan.timer camerahome-purge.path
```

- **502 khi mở domain:** kiểm tra 3 container và upstream `127.0.0.1:8180` (hoặc cổng đã chọn), Nginx syntax, WebSocket.
- **401/Cần đăng nhập:** kiểm tra include proxy-headers, cookie HTTPS, tên miền đúng PUBLIC_ORIGIN. Không dùng Nginx Basic Auth thay cho phiên CameraHome.
- **Camera mất hình:** kiểm tra đường LAN/VPN, Camera Account, RTSP cổng 554; MAC chỉ có tác dụng khi thấy được thiết bị trên LAN lớp 2.
- **Không có video:** kiểm tra chế độ sự kiện và chuyển động thực, công tắc tổng, đích lưu, dung lượng trống. Một clip chỉ xuất hiện sau khi kết thúc/đóng đoạn, không phải đang ghi là thấy ngay trên cloud.
- **Drive chậm/403/429:** kiểm tra OAuth, dung lượng, quota, trạng thái hàng đợi. Hệ thống tự chờ và thử lại; dung lượng 100 TB không đồng nghĩa quota API không giới hạn.
- **R2 không thấy file:** kiểm tra công tắc, bucket/prefix/key và trạng thái sao lưu. File chưa xác nhận không bị tự xóa khỏi máy chủ.
- **Tiếng khóc chưa sẵn sàng:** kiểm tra model `/opt/camerahome-models`, tải lại bằng `sudo python3 deploy/download-model.py` khi không có file/model hỏng đã được kiểm tra. Không coi nhận diện này là thiết bị cảnh báo an toàn cho trẻ.

Tài liệu chính thức: [Docker Engine Ubuntu](https://docs.docker.com/engine/install/ubuntu/), [Compose plugin](https://docs.docker.com/compose/install/linux/), [Google Drive API](https://developers.google.com/workspace/drive/api/guides/manage-downloads), [go2rtc](https://github.com/AlexxIT/go2rtc).
