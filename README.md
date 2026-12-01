# CameraHome

Hub tự lưu trữ cho camera Tapo: **Rust web/API + engine FFmpeg phát hiện sự kiện + go2rtc**. Quản lý tập trung trên website, không cần Frigate.

## Cài một lần trên Ubuntu/Debian + aaPanel

Chạy trong Terminal bằng root:

```bash
curl -fsSL https://raw.githubusercontent.com/lehuunghi/camerahome/main/bootstrap.sh -o /tmp/camerahome-install.sh && bash /tmp/camerahome-install.sh --domain camera.nghi.org --subnet 192.168.88
```

Đổi domain/subnet cho máy mới. Bộ cài chuẩn bị Docker/Compose, 3 dịch vụ, model tiếng khóc, tài khoản admin và dịch vụ nền. Sau đó gắn HTTPS/reverse proxy trong aaPanel bằng mẫu được sinh tại `/opt/camerahome-data/aapanel-proxy.conf`; cấp OAuth Drive/khóa R2 trên website. Cài đặt không thể tự cấp quyền Google hay tự tạo đường VPN vào LAN camera.

**[Hướng dẫn đầy đủ: cài đặt, aaPanel, kết nối cloud, sử dụng, cập nhật và khôi phục](docs/CAI-DAT-VA-SU-DUNG.md)**

## Tính năng

- Live có tiếng, HD/tiết kiệm, zoom, PTZ nếu camera hỗ trợ, tự nối lại.
- Ghi chuyển động, tiếng khóc hoặc kết hợp; giữ video HD gốc, AAC; clip tối đa khoảng 3 phút.
- Camera có tên hiển thị sửa được, mã ổn định và dò IP qua MAC khi cùng LAN.
- Xem lại liền mạch qua đoạn có sự kiện, thanh thời gian co giãn, tua nhanh/chậm, tải video.
- Điều khiển toàn màn hình phủ trên video, tự ẩn; hỗ trợ hiển thị ngang trên điện thoại.
- 5 tab Quản trị: Camera / Sao lưu / Lưu trữ & xem lại / Tài khoản / Cài đặt chung.
- Quyền theo camera và chức năng, đăng nhập bền, đăng xuất, mật khẩu tối thiểu 6 ký tự.
- Google Drive OAuth riêng; R2 riêng tư; xem lại theo nguồn và truyền byte range.
- Thời gian lưu riêng; xóa theo ngày/khoảng ngày và nguồn với kiểm tra/xác nhận.

## Quy trình lưu

| Chế độ | Luồng |
|---|---|
| R2 + Drive, tắt lưu máy chủ | Máy chủ → xác minh R2 → xóa file tạm → R2 sang Drive qua RAM/mạng máy chủ |
| Chỉ Drive, tắt lưu máy chủ | Máy chủ → xác minh Drive → xóa file tạm |
| Bật lưu máy chủ | Giữ thêm bản cục bộ theo thời hạn đã đặt |

Rclone nằm trong image để truyền dữ liệu, không phải container riêng. Drive playback dùng API/OAuth trực tiếp. File chưa xác nhận được giữ và tự thử lại.

Cấu trúc ngay dưới thư mục Drive/prefix R2 đã cấu hình:

`2026-11-28/Phòng ngủ/21.35.00--ngu.mp4`

Dùng ngày/giờ Việt Nam; không có `recordings` hay tầng thư mục giờ UTC. Mã cuối tên file giữ đúng quyền truy cập khi đổi tên camera.

## Cập nhật máy đã cài

```bash
cd /opt/camerahome
sudo bash update.sh
```

Script lưu bản sao cấu hình/chỉ mục riêng và image trước cập nhật; build/test rồi kiểm tra dịch vụ. Không reset/xóa thay đổi source cục bộ, không xóa video, không đưa credential lên GitHub.

## Mã nguồn và dữ liệu

- `src/`: web Rust, phân quyền, camera, OAuth, Drive streaming, cloud và đường dẫn lưu.
- `web/`: giao diện, font Be Vietnam Pro tự phục vụ và giấy phép.
- `engine/`: FFmpeg, motion/cry, hàng đợi SQLite, retention, xóa theo nguồn và tên đường dẫn.
- `deploy/`: Compose, bộ chuẩn bị, model downloader, healthcheck và systemd.
- `scripts/discover-lan.py`: IP/MAC trên LAN host; `scripts/purge-recordings.py`: tác vụ xóa cục bộ đã được admin xác nhận.
- `tests/`: kiểm thử backend, media, phân quyền/đường dẫn, timeline và fullscreen.

Các đường `/opt/frigate/...` được giữ để tương thích host cũ; **không có dịch vụ Frigate trong bản triển khai hiện tại**. Dữ liệu nằm ngoài checkout: `/opt/camerahome-data`, `/opt/camerahome-auth`, `/opt/frigate/config`, `/opt/frigate/storage/camerahome-clips`, `/opt/camerahome-spool`, `/opt/camerahome-models`.

Video, RTSP thật, token OAuth, khóa R2, tài khoản/hash và session không thuộc repository. Không tải các thư mục dữ liệu này lên GitHub công khai.

## Theo dõi từng bước và kiểm chứng camera

Mỗi camera hiển thị nhận hình, nhận diện, tạo video và sao lưu riêng; cảnh báo khi một bước bị đứng. ONVIF được kiểm tra riêng, chỉ xác nhận motion sau bản tin Changed thực tế và chưa dùng làm nguồn kích hoạt ghi. [Hướng dẫn kiểm thử bốn camera](docs/KIEM-THU-CAMERA.md).

## Kiểm thử

```bash
python3 -m unittest discover -s tests -v
node --test tests/test_replay.cjs tests/test_fullscreen.cjs
cargo test --release
```

Kiểm thử media cần dependency của engine. Chạy đủ bộ Python trong Docker:

```bash
docker compose -p camerahome -f deploy/native.compose.yaml run --rm --no-deps \
  -v /opt/camerahome/tests:/tests:ro -v /opt/camerahome/web:/web:ro \
  -v /opt/camerahome/deploy:/deploy:ro \
  engine python -m unittest discover -s /tests -v
```

`deploy/native-install.sh` và script ghép Frigate cũ chỉ là công cụ lịch sử; không dùng chúng cho cài mới. Chi tiết bộ ghi hiện tại: [engine/README.md](engine/README.md).

### Đăng nhập DIEPTHAO ID

Hỗ trợ OpenID Connect và PKCE qua `id.diepthao.net`, cấu hình tại **Quản trị → Tài khoản**. Xem [hướng dẫn tích hợp](docs/DIEPTHAO-ID.md).
