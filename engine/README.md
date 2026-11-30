# CameraHome native engine

Runs independently of Frigate: go2rtc restream, FFmpeg H.264/H.265 stream-copy, substream motion analysis, TFLite YAMNet baby-cry classification, and SQLite-backed independent R2/Drive copy queues. Rust remains the authenticated web and management API.

No public ports on go2rtc or engine. Only CameraHome binds 127.0.0.1:8180. The existing private camera network route is required. Do not publish RTSP credentials, go2rtc's internal API, R2 keys or Drive tokens.

## Capture

The primary stream is buffered into roughly 5-second TS segments; only segments overlapping motion or baby-cry events plus 3-second pre-roll and 5-second post-roll become archives. Static buffers are removed. The buffer keeps the original HD video codec and converts only audio to AAC, because Tapo G.711 audio is not reliably preserved in MPEG-TS. Closed event clips are remuxed to MP4 without a second audio/video encoding. Split points follow camera keyframes, with event batches capped at about 178 seconds. No AV1 CPU encoding. Disk free-space guard pauses new capture below 2 GiB; pending event footage is not silently erased.

Baby cry requires two consecutive YAMNet scores >=0.35 and uses the AudioSet baby-cry class, not generic sound volume. Motion uses a 320x180, 3fps substream, background subtraction, noise removal and consecutive-frame confirmation. These thresholds need validation in each room; this is not a safety-critical baby monitor. UI modes remain motion / crying / either. The legacy YAML structure is retained only as a migration format, not as a Frigate runtime dependency.

## Backup

Files are indexed only after atomic MP4 finalization. Each destination has its own durable state, retry time, target identity and verification. R2 receives each finalized clip immediately (queue polling <=3 seconds). When local storage is off, a verified R2 upload immediately releases its local file without waiting for Drive. Two Drive workers wait for R2 confirmation and use remote-to-remote rclone streaming through the engine, without a full-file download to local storage. Size and available MD5 checks remain required; Drive API limits still apply. If R2 is not enabled, Drive can upload the local original directly. R2-to-Drive is not a server-side copy. Upload checks size and MD5 if available; local and recovered originals are verified with SHA256. Never use S3 multipart ETags as MD5.

Retention never removes an unconfirmed local original. Local off stages are hidden from local playback and removed immediately after R2 confirms; the retention sweep also removes previously confirmed R2 originals. If only Drive is enabled, its confirmation is required. R2 retains the original until the enabled Drive backup succeeds, including across local deletion and restarts. R2 expiry waits for the active Drive copy. Offline/full/expired credentials preserve pending clips. Switches take effect during uploads within roughly a second. Admin sees safe queue counts and model health. Legacy cloud catalogs remain readable.

## Install and update

Use the repository-root `install.sh` for a fresh Ubuntu/Debian deployment and `update.sh` for an installed host. The installer prepares private state, admin authentication, models, both application images, go2rtc and host systemd tasks. Configure the generated aaPanel proxy/HTTPS once, then connect Drive/R2 and add cameras on the website. See [Vietnamese installation and usage guide](../docs/CAI-DAT-VA-SU-DUNG.md).

`deploy/native-install.sh` is retained only for historical migration work on the original Frigate host; it is not a fresh installer. Host paths under `/opt/frigate/` are compatibility paths, not a Frigate runtime dependency.

Upgrade backups under app-data contain private configuration, credentials and the SQLite index. Never publish them. Video data is not copied into an upgrade backup. Retained pre-upgrade image tags and the saved source commit permit a manual rollback; do not restore an old database over active recording without stopping the engine and reviewing newer copies.

Tests inside the native image need mounts for `/tests`, `/web` and `/deploy`; see the root README for the complete command. Rust tests run during web-image build.

## Independent retention settings

Administration → Thời gian giữ video has separate server and R2 duration controls in hours or days. Durations are stored as seconds in cloud-policy.json; absent fields preserve the legacy day settings. Zero disables expiry. Saving retention never changes backup switches or credentials. Server duration applies only with local storage enabled; local-off continues immediate verified-R2 cleanup. R2 expiry still protects copies awaiting enabled Drive backup.

Motion now requires localized frame-to-frame change for three consecutive samples in addition to foreground area; a stationary foreground object does not extend recording. Configurations are cached by file modification time. FFmpeg filter/encoder threads and OpenCV threads are bounded.

When R2 backup is off, finalized clips upload directly from local staging to Drive. With local storage off, staging is removed immediately after remote size/checksum verification. Failed or unconfirmed copies stay local for retry. With R2 on, it remains the primary confirmed copy and Drive streams from R2.
