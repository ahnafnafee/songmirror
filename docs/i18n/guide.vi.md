<div align="center"><a name="readme-top"></a>

<img src="../../.github/assets/mark.png" alt="" height="72">

# SongMirror

**Giữ danh sách phát luôn đồng bộ.**<br>
Tự lưu trữ để đồng bộ theo lịch, sao chép danh sách phát một lần hoặc lưu bản sao nhạc cục bộ cho Jellyfin. Miễn phí và mã nguồn mở.

[![Chạy bằng Docker][docker-start-badge]](#quick-start)
[![GHCR][registry-badge]][registry-link]

[Cài đặt có hướng dẫn](#guided-install) · [Dịch vụ được hỗ trợ](#supported-services) · [Tính năng](#features) · [Ảnh chụp màn hình](#screenshots) · [Trang web][website-link]

<!-- LANGUAGE NAVIGATION -->
<p align="center"><a href="../../README.md" lang="en">English</a> · <a href="README.ar.md" lang="ar" dir="rtl">العربية</a> · <a href="README.tr.md" lang="tr">Türkçe</a> · <a href="README.es.md" lang="es">Español</a> · <a href="README.zh.md" lang="zh">简体中文</a> · <a href="README.fr.md" lang="fr">Français</a> · <a href="README.pt.md" lang="pt">Português</a> · <a href="README.de.md" lang="de">Deutsch</a> · <a href="README.ja.md" lang="ja">日本語</a> · <a href="README.hi.md" lang="hi">हिन्दी</a> · <a href="README.bn.md" lang="bn">বাংলা</a> · <a href="README.id.md" lang="id">Bahasa Indonesia</a> · <a href="README.ko.md" lang="ko">한국어</a> · <a href="README.it.md" lang="it">Italiano</a> · <a href="README.vi.md" lang="vi">Tiếng Việt</a></p>
<!-- /LANGUAGE NAVIGATION -->

<a href="#screenshots"><img src="../../.github/assets/songmirror-preview.webp" alt="SongMirror — Tổng quan · Danh sách phát" width="100%"></a>

[![CI][ci-shield]][ci-link]
[![MIT][license-shield]](../../LICENSE)
[![Gắn sao trên GitHub][stars-shield]][stars-link]

</div>

<details>
<summary><kbd>Mục lục</kbd></summary>

- [🚀 Bắt đầu nhanh](#quick-start)
  - [Cài đặt có hướng dẫn](#guided-install)
  - [Ngôn ngữ ứng dụng](#app-language)
- [Dịch vụ được hỗ trợ](#supported-services)
- [✨ Tính năng](#features)
- [📸 Ảnh chụp màn hình](#screenshots)
- [🐳 Luôn chạy: Docker](#always-running-docker)
- [⚙️ Cách thức hoạt động](#how-it-works)
  - [Kết hợp](#matching)
  - [Đồng bộ hóa hợp nhất nhiều nguồn](#multi-source-merge-sync)
  - [Nhóm có thẩm quyền](#authoritative-groups)
  - [Đồng bộ hai chiều (N-way)](#bidirectional-n-way-sync)
- [📦 Sao lưu siêu dữ liệu danh sách phát](#playlist-metadata-backups)
- [💿 Nhân bản tải xuống cục bộ (Jellyfin)](#local-download-mirror-jellyfin)
- [🔌 Kết nối từng dịch vụ](#connecting-each-service)
  - [Gia hạn thông tin xác thực](#credential-renewal)
  - [Spotify](#spotify)
  - [TIDAL](#tidal)
  - [Qobuz](#qobuz)
  - [Deezer](#deezer)
  - [Amazon Music](#amazon-music)
  - [Apple Music](#apple-music)
  - [YouTube Music](#youtube-music)
  - [SoundCloud](#soundcloud)
  - [Last.fm](#lastfm)
- [🖥️ không có giao diện đồ họa CLI](#headless-cli)
- [🛡️ Biện pháp đảm bảo an toàn](#safety-rails)
- [🗃️ Bộ nhớ đệm và lưu trữ bài hát](#caching-song-archive)
  - [Giải quyết ánh xạ](#resolve-mappings)
- [🧱 Bố cục dự án](#project-layout)
- [🩺 Khắc phục sự cố](#troubleshooting)
- [📄 Giấy phép](#license)


</details>

<a id="quick-start"></a>

## 🚀 Bắt đầu nhanh

Cách nhanh nhất để chạy nó là Docker — Compose kéo hình ảnh đã xuất bản, phục vụ giao diện người dùng web và chạy đồng bộ hóa của bạn theo lịch trình.

Để cài đặt liên tục với khởi động lại tự động:

**Linux / macOS**

```bash
script=$(curl -fsSL https://raw.githubusercontent.com/ahnafnafee/songmirror/main/scripts/install.sh) && sh -c "$script" sh latest
```

**Windows PowerShell**

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/ahnafnafee/songmirror/main/scripts/install.ps1))) latest
```

Để cài một phiên bản cụ thể, thay `latest` bằng số phiên bản, chẳng hạn `0.2.9`. Trước khi chạy các lệnh Docker Compose tiếp theo, hãy vào thư mục cài đặt bằng `cd songmirror`.

Mở **http://localhost:8888**. Trong **Tài khoản**, kết nối các dịch vụ bạn dùng. Chọn **Chuyển danh sách** để sao chép một lần, hoặc **Đồng bộ** để cập nhật theo lịch. Mỗi trang tính năng có nút **Bắt đầu hướng dẫn** để làm nổi bật từng điều khiển theo từng bước.

Hoặc thử trực tiếp hình ảnh GHCR công khai mà không cần sao chép kho lưu trữ:

```bash
docker run --rm -d --name songmirror -p 127.0.0.1:8888:8080 ghcr.io/ahnafnafee/songmirror:latest
```

Sau đó mở `http://localhost:8888` và kết nối các dịch vụ của bạn trong trình duyệt. Quá trình thiết lập Compose không cần `.env` để bắt đầu. Các thiết lập dịch vụ nhạc bạn nhập trong ứng dụng web được lưu trong `./data`.

Tùy chọn `docker run` trực tiếp chỉ dùng một lần: `docker stop songmirror` xóa vùng chứa và cấu hình của nó. Sử dụng Compose để cài đặt lâu bền với thông tin xác thực, bộ nhớ đệm và nội dung tải xuống liên tục hoặc xem [hướng dẫn hình ảnh container](../docker-image.md) để biết thẻ và ghim thông báo.

Thích chạy nó mà không có Docker?

```bash
git clone https://github.com/ahnafnafee/songmirror.git
cd songmirror
uv sync
uv run uvicorn songmirror.web:app --host 0.0.0.0 --port 8080   # then open http://127.0.0.1:8080
```

> Yêu cầu [`uv`](https://docs.astral.sh/uv/) (Python 3.13+). Đối với máy nhân bản tải xuống cục bộ, cũng có `uv tool install spotdl` và có `ffmpeg` trên PATH.

Để yêu cầu tên người dùng và mật khẩu, mở **Cài đặt → Chung → ĐĂNG NHẬP CỦA CHỦ SỞ HỮU** rồi chọn **Thiết lập đăng nhập**. Dùng mã thiết lập một lần trong nhật ký khởi động máy chủ.

<a id="guided-install"></a>

### Cài đặt có hướng dẫn

| | |
| --- | --- |
| [Render](https://render.com/deploy?repo=https://github.com/ahnafnafee/songmirror) | Dịch vụ lưu trữ được quản lý với ổ đĩa bền vững. Đặt tên người dùng và mật khẩu chủ sở hữu trong trình cài đặt. Render tính phí máy chủ và lưu trữ. |
| [CapRover](https://songmirror.ahnafnafee.dev/deploy/caprover.yml) | Trong One-Click Apps → Template, dán mẫu, đặt thông tin đăng nhập chủ sở hữu và bật HTTPS sau khi triển khai. |
| [Portainer](https://songmirror.ahnafnafee.dev/deploy/portainer.yml) | Trên Docker Standalone, thêm một stack, tải tệp lên và đặt thông tin đăng nhập chủ sở hữu cùng địa chỉ máy chủ trong biến môi trường. |

<a id="app-language"></a>

### Ngôn ngữ ứng dụng

SongMirror hỗ trợ tiếng Anh, tiếng Ả Rập, tiếng Thổ Nhĩ Kỳ, tiếng Tây Ban Nha, tiếng Trung giản thể, tiếng Pháp, tiếng Bồ Đào Nha, tiếng Đức, tiếng Nhật, tiếng Hindi, tiếng Bengali, tiếng Indonesia, tiếng Hàn, tiếng Ý và tiếng Việt. Khi mở lần đầu, ứng dụng kiểm tra các tùy chọn ngôn ngữ của trình duyệt theo thứ tự, kể cả biến thể theo khu vực, rồi dùng ngôn ngữ đầu tiên được hỗ trợ. Nếu không có ngôn ngữ phù hợp, ứng dụng dùng tiếng Anh. Đổi ngôn ngữ tại **Cài đặt → Chung → Ngôn ngữ**. Lựa chọn được lưu trong trình duyệt này và vẫn giữ nguyên sau khi tải lại trang. Chọn **Tự động (trình duyệt)** để tiếp tục theo tùy chọn của trình duyệt. Giao diện tiếng Ả Rập hiển thị từ phải sang trái. Tên danh sách phát, nghệ sĩ và dịch vụ, thông tin xác thực cùng nhật ký chẩn đoán giữ nguyên giá trị gốc.

> [!NOTE]
> Ứng dụng web + không có giao diện đồ họa CLI, một công cụ. Nhấp qua giao diện người dùng trình duyệt để kết nối các dịch vụ, xây dựng đồng bộ hóa và chuyển danh sách phát — hoặc chạy nó `.env` + kiểu cron. Cả hai đều điều khiển cùng một lõi đồng bộ.

<a id="supported-services"></a>

## Dịch vụ được hỗ trợ

Mở **Tài khoản → Thêm tài khoản** và tìm dịch vụ. Chọn dịch vụ để mở phần thiết lập, đặt tên cho hồ sơ tài khoản rồi làm theo hướng dẫn kết nối.

| Dịch vụ | Hỗ trợ đồng bộ và chuyển |
| --- | --- |
| [Spotify](https://open.spotify.com/) | Danh sách phát và bài hát yêu thích |
| [TIDAL](https://tidal.com/) | Danh sách phát và bài hát yêu thích |
| [Qobuz](https://play.qobuz.com/) | Danh sách phát và bài hát yêu thích |
| [Deezer](https://www.deezer.com/) | Danh sách phát và bài hát yêu thích |
| [Amazon Music](https://music.amazon.com/) | Danh sách phát và bài hát yêu thích |
| [Apple Music](https://music.apple.com/) | Danh sách phát và bài hát yêu thích |
| [YouTube Music](https://music.youtube.com/) | Danh sách phát và bài hát yêu thích |
| [SoundCloud](https://soundcloud.com/) | Danh sách phát |
| [Last.fm](https://www.last.fm/) | Bài hát yêu thích, bài hát nghe nhiều nhất và lịch sử nghe. Cấp quyền để sửa bài hát yêu thích. |
| [ListenBrainz](https://listenbrainz.org/) | Danh sách phát và bản thu yêu thích. Mã thông báo người dùng cho phép chỉnh sửa. |
| [Navidrome](https://www.navidrome.org/) / [Subsonic](https://www.subsonic.org/) | Danh sách phát và bài hát yêu thích |
| [Jellyfin](https://jellyfin.org/) | Danh sách phát trên máy chủ. Nhập ID người dùng để đồng bộ hoặc chuyển. |
| [Anghami](https://play.anghami.com/), [Audiomack](https://audiomack.com/), [Gaana](https://gaana.com/), [JioSaavn](https://www.jiosaavn.com/) | Tài khoản đã đăng nhập có thể đọc và tạo danh sách phát riêng tư, cũng như thêm hoặc xóa bài hát trong danh sách phát do bạn sở hữu. |
| [Emby](https://emby.media/), [Plex](https://www.plex.tv/media-server-downloads/), [Mopidy](https://mopidy.com/), [Lyrion Music Server](https://lyrion.org/) | Đọc và chỉnh sửa danh sách phát với nhạc mà máy chủ đã lập chỉ mục. Danh sách phát thông minh của Plex chỉ dùng làm nguồn. Mopidy cần trình quản lý danh sách phát có quyền ghi, còn Lyrion cần thư mục danh sách phát đã được thiết lập. |
| [QQ Music](https://y.qq.com/), [LINE MUSIC](https://music.line.me/), [Pandora](https://www.pandora.com/), [Naver Vibe](https://vibe.naver.com/) và [NetEase Cloud Music](https://music.163.com/) | Dùng liên kết danh sách phát công khai hoặc thư viện của tài khoản đã đăng nhập làm nguồn. Liên kết công khai dùng được trong mục Chuyển và khi đồng bộ gộp nhiều nguồn. |

LiveOne, MOOV và Yandex Music đang chờ xác minh. Xem [hướng dẫn bộ kết nối danh sách phát](../music-service-adapters.md) để biết cách thiết lập và kết quả kiểm thử.

<a id="features"></a>

## ✨ Tính năng

SongMirror giữ cho danh sách phát của bạn giống hệt nhau ở mọi nơi mà không cần thêm lại thủ công, sao chép từng cái một hoặc dịch vụ đám mây trả phí giữ thư viện của bạn. Nó đa nền tảng, tự lưu trữ và nguồn mở.

- 🔁 **Phản chiếu chân thực, không chỉ bổ sung** - bổ sung và xóa. Chọn một nguồn sự thật (Spotify theo mặc định) và những nguồn khác tuân theo nó.
- ⇆ **Nhóm có thẩm quyền** - tin tưởng hai hoặc nhiều dịch vụ (ví dụ: Spotify + Apple Music) trong khi mọi dịch vụ được chọn khác vẫn chỉ là bản sao của đích.
- ⇄ **Đồng bộ hóa N-way hai chiều** — việc thêm hoặc xóa trên bất kỳ dịch vụ được kết nối nào sẽ truyền đến tất cả các dịch vụ khác, không có tiếng vang, đằng sau các tấm bảo vệ loại bỏ.
- ⇉ **Đồng bộ hóa hợp nhất nhiều nguồn** - lên lịch liên kết các danh sách phát thư viện và URL danh sách phát công khai đã được loại bỏ trùng lặp vào một đích mà không cần lưu hoặc theo dõi danh sách công khai.
- ♥ **Các bản nhạc được yêu thích và yêu thích** - đồng bộ hóa bộ sưu tập yêu thích tích hợp của mỗi dịch vụ trên tất cả bảy nhà cung cấp âm nhạc, vào danh sách yêu thích của riêng điểm đến hoặc danh sách phát được đặt tên mới.
- 🎯 **đối sánh chính xác theo ISRC** — danh tính bản ghi chính xác nếu có, với dự phòng tiêu đề/nghệ sĩ/thời lượng tương thích gần đúng Unicode (sự khác biệt về phần ghi công của nghệ sĩ nổi bật, hậu tố "- 2015 Remaster", tập lệnh không phải tiếng Latinh, nội dung tải lên chỉ dành cho video — tất cả đều được xử lý). Nút bật/tắt tùy chọn cho từng bản đồng bộ hóa **Khớp với bài hát gốc khi thiếu phiên bản chính xác này** (tắt theo mặc định, hoặc `--match-originals` / `MATCH_ORIGINALS=1` trong CLI) sẽ chuyển sang dùng bài hát gốc nguyên bản của cùng nghệ sĩ trong đồng bộ một chiều và hợp nhất, và trong đồng bộ nhóm chỉ với các bản sao (dịch vụ chỉ nhận) khi bản do người hâm mộ tải lên, bản chỉnh tốc độ chậm/nhanh hoặc bản cover bị thiếu ở đích.
- 🎛️ **Nhiều lần đồng bộ hóa được đặt tên** - thiết lập bao nhiêu lần đồng bộ hóa độc lập tùy thích, mỗi lần đồng bộ hóa có các dịch vụ, danh sách phát, lịch biểu và giới hạn an toàn riêng.
- ↪️ **Chuyển một lần** — sao chép giữa các dịch vụ hoặc hai tài khoản cùng dịch vụ, bao gồm toàn bộ danh sách video YouTube. Danh sách YouTube Music xuất hiện trước, tiếp theo là danh sách video; chọn danh sách bạn sở hữu làm đích. Tạm dừng, tiếp tục hoặc dừng sao chép và xem lại bài chưa khớp. Khi quay lại, danh sách đã lưu hiện ngay trong khi được cập nhật nền.
- **Lịch sử kiểm tra chuyển danh sách** — xem các lần hoàn thành, thất bại, đã dừng và bị gián đoạn với số lượng đã xác nhận và diễn biến trạng thái. Lọc theo danh sách, trạng thái, tài khoản, dịch vụ hoặc ngày. Lịch sử lưu trong ổ dữ liệu ứng dụng và vẫn còn khi thay bộ chứa. [Lịch sử và khôi phục](../transfer-history.md).
- **Hướng dẫn trên mỗi trang tính năng** — chỉ dẫn nhanh và hướng dẫn tùy chọn làm nổi bật các điều khiển. Ẩn tất cả tại **Cài đặt → Chung → Hiển thị hướng dẫn tính năng**. Giao diện, ngôn ngữ, hướng dẫn, bố cục và thứ tự danh sách được nhớ trong trình duyệt này; cài đặt tài khoản và lịch sử nằm trong thư mục dữ liệu bền vững.
- 🕒 **Nối các bản nhạc hoặc giữ nguyên thứ tự bản nhạc** — theo mặc định, các bản sao sẽ ở cuối đích đến, nhanh chóng và bổ sung. Bật Bảo tồn Thứ tự đã thêm gần đây để viết lại các bản nhạc sau bản nhạc mới cũ nhất để thứ tự ngày thêm khớp với nguồn.
- 🔗 **Chuyển từ một liên kết** — dán URL danh sách phát công khai từ bất kỳ dịch vụ được kết nối nào và sao chép trực tiếp. Không cần phải lưu hoặc theo dõi nó trước.
- 🌐 **Danh sách phát đã theo dõi** — đồng bộ hóa và chuyển danh sách phát bạn theo dõi nhưng không sở hữu, không chỉ những danh sách bạn đã tạo.
- 📦 **Sao lưu siêu dữ liệu theo lịch trình** — lưu trữ toàn bộ thư viện danh sách phát của tài khoản theo lịch riêng theo dữ liệu ứng dụng liên tục, với JSON/XML, giới hạn lưu giữ và lịch sử thành công/thất bại rõ ràng. tải xuống một lần và sẵn sàng nhập Soundiiz JSON vẫn có sẵn.
- 📻 **Last.fm**: đưa Loved Tracks, Top Tracks (sáu khoảng thời gian) và Recent Scrobbles của bạn tới bất kỳ dịch vụ đã kết nối, và sau khi cấp quyền cho tài khoản, mang các bài hát yêu thích từ dịch vụ khác trở lại **vào** Last.fm. Việc đồng bộ danh sách phát tới dịch vụ này không được hỗ trợ nên không bao giờ là đích đến của danh sách phát. Cũng hỗ trợ bản thu yêu thích và danh sách phát trên ListenBrainz, danh sách phát và mục yêu thích trên Navidrome/Subsonic, cùng danh sách phát Jellyfin; xem [thiết lập](../listenbrainz-subsonic.md) và [Jellyfin](../jellyfin-compatibility.md).
- 💿 **Bản sao tải xuống cục bộ** - giữ âm thanh ngoại tuyến, một thư mục cho mỗi danh sách phát theo bố cục `AlbumArtist/Album` của Jellyfin, có bìa và `.m3u8` được cập nhật tự động. Trỏ nó tới một thư viện nhạc có sẵn thì các bài khớp sẽ được sao chép **ở chất lượng gốc** (FLAC vẫn là FLAC), còn phần tải về chỉ bù cho những chỗ còn thiếu.
- 🛡️ **Các biện pháp bảo vệ an toàn** — mô phỏng theo mặc định, giới hạn thêm/xóa mỗi lần vượt qua, bảo vệ chống mất mạng, bảo vệ ảnh chụp nhanh trống, hủy bỏ mà không ghi khi mã thông báo hết hạn.
- 🗃️ **Kho lưu trữ bài hát ngày càng phát triển** - mọi bản nhạc từng xem đều được ghi lại trong cơ sở dữ liệu SQLite cục bộ (tên, nghệ sĩ, album, ISRC, siêu dữ liệu thô, nhìn thấy lần đầu/lần cuối).
- 🧭 **Lịch sử đối sánh có thể chỉnh sửa** - duyệt, sửa và xóa mọi bản nhạc trùng khớp được lưu trong bộ nhớ đệm cho mỗi dịch vụ khỏi trang Bản đồ, bao gồm các kết quả khớp bài hát **Gốc** tùy chọn và các kết quả "không khớp" mà nếu không sẽ mãi mãi không thể sánh được.
- 🐳 **Chạy ở mọi nơi** — một `docker compose up -d` cho ứng dụng trình duyệt hoặc CLI đơn giản + cron / Task Scheduler.

> [!IMPORTANT]
> Giữ cổng web trong mạng đáng tin cậy. Bật [đăng nhập dành cho chủ sở hữu](../profile-auth.md) để bảo vệ danh sách phát, tài khoản đã kết nối và cài đặt đồng bộ.

<a id="screenshots"></a>

## Ảnh chụp màn hình

<table>
  <tr>
    <td width="50%" valign="top"><strong>Tổng quan</strong><br><a href="../../.github/assets/dashboard.png"><img src="../../.github/assets/dashboard.png" alt="Tổng quan" width="680"></a></td>
    <td width="50%" valign="top"><strong>Tài khoản</strong><br><a href="../../.github/assets/accounts.png"><img src="../../.github/assets/accounts.png" alt="Tài khoản" width="680"></a></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>Đồng bộ</strong><br><a href="../../.github/assets/sync-wizard.png"><img src="../../.github/assets/sync-wizard.png" alt="Đồng bộ" width="680"></a></td>
    <td width="50%" valign="top"><strong>Danh sách phát</strong><br><a href="../../.github/assets/playlists.png"><img src="../../.github/assets/playlists.png" alt="Danh sách phát" width="680"></a></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>Chuyển danh sách</strong><br><a href="../../.github/assets/transfers.png"><img src="../../.github/assets/transfers.png" alt="Chuyển danh sách" width="680"></a></td>
    <td width="50%" valign="top"><strong>Lịch sử chuyển</strong><br><a href="../../.github/assets/transfer-history.png"><img src="../../.github/assets/transfer-history.png" alt="Lịch sử chuyển" width="680"></a></td>
  </tr>
</table>

<details>
<summary>Xem bản minh họa</summary>

<a href="../../.github/assets/songmirror-demo.mp4"><img src="../../.github/assets/songmirror-demo.gif" alt="Xem bản minh họa" width="100%"></a>

[Xem ở độ phân giải 1080p](../../.github/assets/songmirror-demo.mp4)

</details>

<a id="always-running-docker"></a>

## 🐳 Luôn chạy: Docker

Vùng chứa Docker là cách triển khai được đề xuất: nó phục vụ giao diện người dùng web, chạy đồng bộ hóa của bạn theo lịch trình của chúng và khởi động lại với máy chủ. Compose kéo `ghcr.io/ahnafnafee/songmirror:latest`, chạy dưới dạng `songmirror` và duy trì tất cả xác thực + bộ đệm trong `./data`.

```bash
mkdir -p data downloads
docker compose up -d             # pull the published image + start in the background
# open http://localhost:8888 and connect your services + create syncs in the browser
docker compose logs -f           # watch it work
```

Để cập nhật bản cài đặt dùng `latest`, hãy chạy `docker compose up -d --pull always`. Xem [hướng dẫn hình ảnh container](../docker-image.md) để biết thẻ, ghim thông báo, kéo trực tiếp, xác minh, cập nhật và khôi phục.

Không cần `.env` để bắt đầu - mọi thứ đều được định cấu hình trong trình duyệt và được lưu trong `./data`. OAuth, mã thông báo đối tác và thiết lập khóa API đều có trên trang Tài khoản; mỗi trình hướng dẫn giải thích các điều kiện tiên quyết dành riêng cho từng dịch vụ và URI gọi lại chính xác. Sau đó xây dựng đồng bộ hóa của bạn trên trang Đồng bộ hóa.

Việc mở SongMirror từ một máy tính khác hoạt động ở `http://<server>:8888`. Kết nối Spotify mặc định sử dụng phiên web `sp_dc` đã dán, do đó, kết nối này không cần ứng dụng dành cho nhà phát triển hoặc URL gọi lại. Nếu bạn cố tình sử dụng ứng dụng cũ dành cho nhà phát triển OAuth dự phòng phía sau Docker hoặc proxy ngược, hãy đặt URL cơ sở hiển thị trên trình duyệt trong `.env`: Compose hiện mặc định chỉ lắng nghe trên localhost; để truy cập từ mạng LAN đáng tin cậy, đặt `SONGMIRROR_BIND_ADDRESS=0.0.0.0` trong `.env`.

```dotenv
SPOTIFY_AUTH_MODE=oauth
SPOTIFY_CLIENT_ID=your-client-id
SPOTIFY_CLIENT_SECRET=your-client-secret
SONGMIRROR_PUBLIC_URL=https://music.example.com
```

SongMirror sau đó sẽ quảng cáo `https://music.example.com/oauth/spotify/callback`; đăng ký URI chính xác đó trong bảng điều khiển ứng dụng Spotify và tạo lại vùng chứa bằng `docker compose up -d --force-recreate`. Đường dẫn cơ sở proxy ngược cũng được hỗ trợ (ví dụ: `https://example.com/songmirror`). [Spotify yêu cầu HTTPS](https://developer.spotify.com/documentation/web-api/concepts/redirect_uri) cho mỗi chuyển hướng không vòng lặp; đơn giản HTTP chỉ được chấp nhận với các địa chỉ vòng lặp theo nghĩa đen như `127.0.0.1`, không phải là LAN IP hoặc `localhost`.

| | |
| --- | --- |
| Hình ảnh | `ghcr.io/ahnafnafee/songmirror:latest` hỗ trợ AMD64 và ARM64. Mỗi bản dựng cũng được xuất bản với thẻ `sha-...` dành riêng cho cam kết; Các thẻ Git như `v1.2.3` xuất bản thêm `1.2.3`, `1.2` và `1`. Sử dụng [hướng dẫn hình ảnh container](../docker-image.md) để ghim một bản tóm tắt bất biến. |
| Cảng | Giao diện người dùng được xuất bản trên máy chủ 8888 (ánh xạ `8888:8080` trong `docker-compose.yml`; thay đổi phía máy chủ nếu nó xung đột). Giữ cổng HTTP này ở chế độ riêng tư. Dùng proxy ngược HTTPS để truy cập từ xa. |
| Kiên trì | `./data` chứa thông tin xác thực, mã thông báo, bộ nhớ đệm, kho lưu trữ bài hát và ảnh chụp nhanh danh sách phát theo lịch trong `playlist_backups/`. Sao lưu nó để duy trì thiết lập và lưu trữ của bạn trong quá trình xây dựng lại. |
| Tải xuống | Đặt `DOWNLOAD_DIR` (trong `.env` hoặc shell của bạn) vào thư mục nhạc chủ của bạn (ví dụ: `F:\Torrent\Music`); soạn liên kết gắn kết nó với `/music`. Từ Docker, đặt `JELLYFIN_URL` thành `http://host.docker.internal:8096`. |
| Phiên hết hạn | Các phiên có thể gia hạn sẽ phục hồi ở lần vượt qua theo lịch trình hoặc thủ công tiếp theo. TIDAL phiên trình phát trên web được gia hạn từ mã thông báo làm mới đã ghi lại; Mã thông báo Qobuz và Apple Music vẫn phải được dán lại khi bị từ chối. Không cần khởi động lại. |

<a id="how-it-works"></a>

## ⚙️ Cách thức hoạt động

Mỗi thẻ, cho mỗi tên danh sách phát đã chọn tồn tại trên nguồn:

1. Chụp nhanh danh sách phát nguồn (các bản nhạc, ISRC, ngày được thêm vào).
2. Đồng thời điều chỉnh danh sách phát có cùng tên trên mọi mục tiêu đã chọn, được kết nối thông qua danh sách phát được tài khoản ủy quyền của dịch vụ đó API.
3. Các bản nhạc bị thiếu được giải quyết (các liên kết được lưu trong bộ nhớ đệm → ISRC → tìm kiếm được tính điểm) và được thêm vào bản cũ nhất trước; các dấu vết đi từ nguồn sẽ bị xóa sau những người bảo vệ.
4. Tùy chọn, [spotDL](https://github.com/spotDL/spotify-downloader) đồng bộ hóa thư mục âm thanh cục bộ cho mỗi danh sách phát.

Nguồn đáng tin cậy mặc định là Spotify, nhưng chế độ một chiều không phụ thuộc vào nhà cung cấp — bất kỳ danh sách ngang hàng nào được kết nối đều có thể là nguồn thay thế.

<a id="matching"></a>

### Kết hợp

Cùng một hệ thống phân cấp mà các công cụ dịch vụ chéo sử dụng ([TuneLink](https://tommcfarlin.com/case-study-tunelink-matching-music-ai/), MusicBrainz): mã định danh chính xác → tìm kiếm → điểm mờ.

1. Liên kết được lưu trong bộ nhớ đệm — khi bản nhạc nguồn khớp với id danh mục/id video của mục tiêu, liên kết đó sẽ được lưu trữ và sử dụng lại (miễn nhiễm với hiện tượng trôi tiêu đề).
2. ISRC — bản ghi nhận dạng chính xác nơi dịch vụ hiển thị nó.
3. Tìm kiếm được tính điểm — [RapidFuzz](https://rapidfuzz.com/) `token_set_ratio` + Jaro-Winkler, trên cả tiêu đề và nghệ sĩ thô và La tinh hóa ([anyascii](https://github.com/anyascii/anyascii)), được cố định theo thời lượng. Điều này xử lý, không cần mã hóa cứng:
   - Tín dụng của nhiều nghệ sĩ - một dịch vụ liệt kê mọi tính năng, một dịch vụ khác liệt kê tính năng chính (`Arijit Singh, Ved Sharma, …` ↔ `Arijit Singh`).
   - Trang trí tiêu đề — `(feat. …)`, `- 2015 Remaster`, `(From "…")`, thêm hậu tố "Video nhạc chính thức".
   - Phiên âm — Cyrillic / Bengali / Hy Lạp / Ả Rập (`Камин` ↔ `Kamin`, `নেশার বোঝা` ↔ `Neshar Bojha`).
   - Các bản nhạc chỉ có video — YouTube tìm kiếm quay lại bộ lọc `videos` dành cho các bản nhạc indie/OST chỉ tồn tại trên YT dưới dạng tải lên.

Cố định thời lượng sẽ mở khóa trận đấu tiêu đề lỏng lẻo hơn, do đó, một phiên bản khác (`Runaway - Piano Version`) hoặc bản cover không đúng nghệ sĩ sẽ không được chấp nhận khi độ dài của nó không đồng ý. Các bản nhạc không có kết quả trùng khớp chắc chắn sẽ được báo cáo và bỏ qua.

### Khoảng phát hành (ngày)

Để trống để chọn mọi bài hát. Chỉ thêm các bài mới có đủ ngày phát hành. Vẫn giữ bài khi hết hạn.

CLI `--release-days 14` — SongMirror tính hôm nay và 13 ngày trước đó. Ngày không đầy đủ hoặc trong tương lai sẽ được ghi nhật ký và bỏ qua. Việc xóa và tải về máy không đổi.

<a id="multi-source-merge-sync"></a>

### Đồng bộ hóa hợp nhất nhiều nguồn

Công việc Hợp nhất nguồn kết hợp một hoặc nhiều danh sách phát rõ ràng vào một đích đã chọn. Mỗi nguồn có thể đến từ thư viện của tài khoản được kết nối hoặc URL của nhà cung cấp công cộng được dán; cái sau được phân giải thành nhà cung cấp và id danh sách phát một lần, do đó danh sách phát không cần phải lưu hoặc theo dõi và các lần chạy theo lịch trình không phát lại một URL tùy ý.

- Một liên minh thành viên - tất cả các thành phần đều được đọc trước khi điểm đến được đối chiếu. ISRC được chia sẻ là một bản ghi; không có ISRC, bằng chứng về tiêu đề, nghệ sĩ, phiên bản và thời lượng chính xác/bảo thủ sẽ loại bỏ sự trùng lặp.
- Thứ tự xác định - ưu tiên mô tả nguồn trước, sau đó là thứ tự được trả về bởi mỗi danh sách phát nguồn. Lần xuất hiện đầu tiên sở hữu vị trí đích và hiển thị siêu dữ liệu; các bản sao sau này chỉ làm phong phú thêm siêu dữ liệu nhận dạng còn thiếu.
- Xóa an toàn theo liên minh - một bản nhạc đích chỉ có thể bị xóa khi một đường chuyền hoàn chỉnh không tìm thấy nó trong mọi nguồn cấu thành. Nguồn bị lỗi, bị cắt bớt, không đúng định dạng, không khả dụng hoặc không thể xác định được sẽ vô hiệu hóa mọi thao tác xóa đối với thẻ đó, trong khi các bổ sung an toàn từ các nguồn có thể đọc được có thể tiếp tục. Ngay cả khi đó, bài hát vẫn được giữ nếu một nguồn mà nó đến từ đó không còn cung cấp nó, vì bị gỡ khỏi danh mục không phải là bị xóa.
- Theo mặc định, chỉ nối thêm — tắt Xóa bản nhạc khỏi mọi nguồn để giữ lại tất cả các bản nhạc chỉ đích. Việc bật nó sẽ chuyển sang giới hạn loại bỏ mỗi lần vượt qua thông thường sau khi bộ bảo vệ đọc hoàn chỉnh đi qua.

Hợp nhất các công việc hiện nhắm mục tiêu vào một danh sách phát của nhà cung cấp; bản sao tải xuống cục bộ/Jellyfin riêng biệt không có sẵn cho công việc tổng hợp.

<a id="authoritative-groups"></a>

### Nhóm có thẩm quyền

Sử dụng nhóm có thẩm quyền khi bạn chủ động quản lý cùng một danh sách phát hợp lý trên hai hoặc nhiều dịch vụ nhưng muốn mọi dịch vụ được chọn khác tuân theo chúng. Thiết lập điển hình là Spotify + Apple Music làm cơ quan có thẩm quyền, với TIDAL, Qobuz, Deezer, Amazon Music và YouTube Music làm gương phản chiếu.

- Tư cách thành viên chỉ đến từ các cơ quan có thẩm quyền - một bản nhạc được thêm vào Spotify hoặc Apple Music sẽ được truyền đến cơ quan có thẩm quyền khác và mọi gương. Một đường đua chỉ được thêm vào trên gương là đường trôi dạt; nó không bao giờ được nhập trở lại vào chính quyền.
- Một cơ quan ra lệnh - chọn cơ quan nào cung cấp tên danh sách phát và thứ tự bổ sung. Các cơ quan chức năng khác vẫn góp phần thay đổi thành viên.
- Việc xóa đã được xác nhận được lan truyền từ một trong hai cơ quan - sự vắng mặt phải xuất hiện trong hai lần đọc hoàn chỉnh liên tiếp trước khi có thể xóa bất kỳ nội dung nào. Sự bổ sung đồng thời của bên có thẩm quyền sẽ thắng việc loại bỏ.
- Gương không bao giờ nhận được phiếu bầu - việc xóa một đường khỏi gương sẽ sửa chữa tấm gương đó; nó không xóa bản nhạc khỏi Spotify hoặc Apple Music.
- Vượt qua lần đầu an toàn - mỗi bộ quyền hạn đều có đường cơ sở riêng. Lần vượt qua thành công đầu tiên của nó có thể thêm các bản nhạc bị thiếu, nhưng giữ lại tất cả các phần bị xóa cho đến lần vượt qua sau đó chứng tỏ đường cơ sở ổn định.
- Đóng thất bại - nếu bất kỳ cơ quan nào bị ngắt kết nối, không thể đọc được hoặc không thể mở/tạo danh sách phát của nó thì danh sách phát hợp lý đó sẽ bị bỏ qua thay vì âm thầm quay trở lại ít cơ quan hơn.

Việc xóa phải được bật rõ ràng và vẫn chịu giới hạn số lượng. Bật **Đồng bộ việc xóa bài hát** cho tác vụ, hoặc đặt `MAX_REMOVALS` khi chạy không có giao diện đồ họa, nếu muốn xóa các bài hát thừa ở bản sao để khớp với tập bài hát của các nguồn chuẩn.

<a id="bidirectional-n-way-sync"></a>

### Đồng bộ hai chiều (N-way)

Theo mặc định, một nhà cung cấp là nguồn thông tin chính xác và các chỉnh sửa sẽ diễn ra theo một chiều. Trong chế độ N-way, mỗi nhà cung cấp được chọn đều là một nhà cung cấp ngang hàng: thêm hoặc xóa một bản nhạc trên bất kỳ nhà cung cấp nào và thay đổi sẽ lan truyền tới những nhà cung cấp khác.

Với các danh sách phát có tên khác nhau, hãy lưu một cặp **Hai chiều (N-way)** trong **Danh sách phát → Cặp đôi** và đưa cả hai tài khoản vào một tác vụ đồng bộ hai chiều. Khi lọc tác vụ theo tên danh sách phát, hãy nhập tên của cặp hoặc tên của một danh sách phát trong cặp. SongMirror lưu ID của danh sách phát sau khi tạo nên việc đổi tên không làm mất liên kết. Cặp một chiều chỉ chạy trong tác vụ một chiều có cùng nguồn.

Không thể đồng bộ hóa hai chiều một cách không trạng thái, vì vậy tư cách thành viên chuẩn của mỗi danh sách phát hợp lý sẽ được chụp nhanh sau mỗi lần vượt qua rõ ràng. Mỗi lần vượt qua sẽ làm khác biệt giữa mỗi nhà cung cấp với ảnh chụp nhanh đó, kết hợp các thay đổi và điều chỉnh mọi người với kết quả:

- Không có tiếng vang — phần bổ sung được lan truyền sẽ trở thành một phần của ảnh chụp nhanh nên nó không bao giờ bị trả lại.
- Lợi ích bổ sung khi xung đột - mất một bài hát còn tệ hơn việc giữ thêm một bài hát.
- Trình bảo vệ thu gọn dữ liệu đọc — nếu nhà cung cấp đột nhiên đọc ít bản nhạc hơn nhiều so với đường cơ sở (một trục trặc nhất thời API), nó sẽ bị bỏ qua đường chuyền đó nên một lần đọc sai không thể xếp tầng xóa hàng loạt.
- Các biện pháp bảo vệ tương tự như một chiều — giới hạn mỗi lượt `MAX_ADDS` / `MAX_REMOVALS` và bảo vệ chống mất mát ròng được giữ ở mọi mặt ghi.
- **Phải chủ động bật tính năng xóa**: `MAX_REMOVALS` mặc định là 0. Bài hát bị xóa trên một dịch vụ vẫn được giữ ở các dịch vụ khác và thay đổi chỉ được ghi vào nhật ký. Đặt giới hạn hoặc bật **Đồng bộ việc xóa** trong giao diện để áp dụng việc xóa sang dịch vụ khác. Việc xóa chỉ được áp dụng sau khi hai lần đọc đầy đủ liên tiếp xác nhận.
- **Bị gỡ khỏi danh mục không phải là bị xóa**: trước khi áp dụng việc xóa, SongMirror kiểm tra xem dịch vụ còn cung cấp bài hát không. Bài hát biến mất vì danh mục của dịch vụ đã gỡ nó (ví dụ do bản quyền) vẫn được giữ ở các dịch vụ khác, và SongMirror không bao giờ cố thêm lại nó vào dịch vụ đó.
- **Một đồng bộ, không phải hai đồng bộ ngược chiều**: hai đồng bộ một chiều sao chép vào nhau sẽ đưa mọi bài hát đã xóa trở lại. Trình hướng dẫn đồng bộ cảnh báo về cặp như vậy và đề xuất dùng một đồng bộ hai chiều thay thế.

> Luôn luôn mô phỏng đầu tiên. Chạy mà không cần `--execute` (hoặc sử dụng Xem trước trong giao diện người dùng) và đọc kế hoạch - nó in mọi nội dung thêm/xóa được đề xuất trên mọi nhà cung cấp trước khi mọi nội dung được viết.

<a id="liked-and-favorite-tracks"></a>

### Các bài hát được yêu thích và yêu thích

Ở bước Danh sách phát của đồng bộ hóa, hãy chọn bộ sưu tập đã thích tích hợp sẵn của dịch vụ nguồn. SongMirror sau đó hỏi nó sẽ đi đâu trên mỗi điểm đến đã chọn: trực tiếp vào bộ sưu tập yêu thích/yêu thích của chính dịch vụ đó hoặc vào danh sách phát mới có tên gợi ý mà bạn có thể chỉnh sửa. Một lựa chọn mới chỉ được thích; bật Đồng thời đồng bộ hóa mọi danh sách phát thông thường hoặc chọn từng danh sách phát để bao gồm cả hai.

Tính năng này hoạt động trên Spotify Bài hát đã thích, TIDAL/Qobuz/Deezer Bài hát yêu thích, Amazon Music Lượt thích của tôi, Apple Music Bài hát yêu thích và YouTube Music Nhạc đã thích. Áp dụng cùng một đường dẫn hòa giải một chiều, nhóm có thẩm quyền và N-way và giới hạn an toàn. Giống như danh sách phát thông thường, việc xóa mặc định vẫn bị tắt cho đến khi bật **Đồng bộ việc xóa bài hát**.

Quyền cấp phép trình phát web đã đăng nhập của TIDAL xử lý cả danh sách phát thông thường và Bản nhạc yêu thích gốc khi nó mang `r_usr` và `w_usr`. Việc nắm bắt được phản hồi mã thông báo đăng nhập hoàn chỉnh sẽ mang lại SongMirror mã thông báo làm mới cũng như Bearer tồn tại trong thời gian ngắn, do đó phiên có thể tự động gia hạn.

Một số tiện ích tích hợp này sử dụng giao diện web bên thứ nhất của nhà cung cấp và có thể thay đổi mà không cần thông báo trước; [đánh giá tính khả thi](../design/2026-09-01-liked-tracks-sync-feasibility.md) ghi lại API và các ràng buộc phân phối cho mỗi nhà cung cấp.

<a id="playlist-metadata-backups"></a>

## 📦 Sao lưu siêu dữ liệu danh sách phát

Sao lưu không yêu cầu nhà cung cấp thứ hai hoặc công việc đồng bộ hóa:

- Trên Cài đặt → Sao lưu danh sách phát, sử dụng Thêm bản sao lưu ở trên cùng để thêm tài khoản được kết nối. Chọn JSON hoặc XML, sau đó chọn tần suất như hàng ngày hoặc hàng tuần. Khoảng thời gian tùy chỉnh sử dụng một số và một đơn vị. Giữ các bản sao lưu cung cấp các cài đặt trước lưu giữ, số lượng tùy chỉnh hoặc Tất cả các bản sao lưu.
- Các bản sao lưu mặc định là `data/playlist_backups/<account-profile-id>/` (hoặc `/data/playlist_backups/<account-profile-id>/` trong Docker). Nhấp vào Thư mục sao lưu cho bộ chọn thư mục tích hợp hoặc chọn Nhập đường dẫn theo cách thủ công. Thư mục tùy chỉnh vẫn có thư mục con riêng cho mỗi tài khoản. Sử dụng thư mục sao lưu mặc định khôi phục mặc định. Việc thay đổi vị trí ảnh hưởng đến các bản sao lưu trong tương lai; các tập tin cũ vẫn ở nguyên vị trí của chúng. Lưu giữ và Tải xuống mới nhất áp dụng cho vị trí đã chọn. Việc xóa lịch biểu không bao giờ xóa các tập tin đã lưu.
- Cài đặt → Tải xuống & Jellyfin → Thư mục tải xuống sử dụng cùng một bộ chọn tích hợp và mục nhập thủ công. Chọn một thư mục có thể truy cập vào thư viện Jellyfin của bạn. Quá trình tải xuống tuân theo lịch trình đồng bộ hóa được chọn tham gia trên tab Đồng bộ hóa. Bộ chọn hiển thị các đường dẫn máy chủ đã định cấu hình (ví dụ: `F:\Torrent\Music`) trong khi vẫn giữ lại ánh xạ Docker (`/music`) bên trong. Các mount tải xuống hiện tại không thay đổi. Các thư mục máy chủ bổ sung trước tiên phải được chia sẻ dưới dạng liên kết gắn kết Docker; việc chọn một thư mục chưa được gắn kết sẽ hiển thị lỗi và giữ nguyên cài đặt hiện tại.

- Thẻ Cài đặt tương tự hiển thị lần chạy tiếp theo, số lượng ảnh chụp nhanh được lưu trữ, số lượng và tệp thành công gần đây nhất cũng như lần thất bại gần đây nhất. Sao lưu ngay bây giờ xếp hàng chạy theo yêu cầu an toàn; Tải xuống mới nhất truy xuất ảnh chụp nhanh mới nhất.
- Trên trang Danh sách phát, sử dụng Xuất trên thẻ dịch vụ để tải xuống mọi danh sách phát từ dịch vụ đó trong một tệp JSON hoặc XML có phiên bản.
- Mở danh sách phát để chỉ xuất danh sách phát đó. Tùy chọn Soundiiz của nó tuân theo [Soundiiz được ghi lại JSON nhập hình dạng](https://soundiiz.com/data/fileExamples/playlistExport.json), do đó, danh sách bản nhạc đã tải xuống có thể được tải lên thông qua luồng Nhập danh sách phát → Từ tệp của Soundiiz.
- SongMirror JSON/XML giữ nguyên thứ tự và tên danh sách phát cộng với ID bản nhạc/sự xuất hiện của nhà cung cấp, ISRC có sẵn, nghệ sĩ, album, vị trí bản nhạc album, thời lượng, ngày thêm, liên kết tác phẩm nghệ thuật và điểm đánh dấu mục nhập không có sẵn. Bóng ma danh mục không có ID vẫn còn trong bản sao lưu thay vì biến mất. Tệp không chứa cookie, mã thông báo, tiêu đề yêu cầu, bản xem trước hoặc URL tệp phát trực tuyến.

Xuất thủ công được trình duyệt tải xuống thiết bị chạy giao diện người dùng. Xuất theo lịch trình sử dụng khối lượng dữ liệu ứng dụng hiện có, do đó không cần đường dẫn máy chủ thứ hai hoặc khung chứa. Bản sao lưu đọc hàng đợi sau quá trình đồng bộ hóa và chuyển giao thay vì truy cập đồng thời các ứng dụng khách của nhà cung cấp. Trường `schema_version` cho phép các bản phát hành trong tương lai phát triển định dạng lossless mà không làm cho các ảnh chụp nhanh cũ trở nên mơ hồ.

<a id="built-in-folder-picker"></a>

### Bộ chọn thư mục tích hợp

Nhấp vào trường thư mục hoặc Duyệt qua… để mở bộ chọn tích hợp. Sử dụng Vị trí, đường dẫn có thể nhấp, Quay lại, Chuyển tiếp và Lên trong một thư mục để điều hướng. Bấm vào một thư mục để chọn nó; bấm đúp, nhấn Enter hoặc sử dụng mũi tên của nó để mở nó. Tìm kiếm lọc thư mục hiện tại. Nhập đường dẫn thư mục chấp nhận địa chỉ đầy đủ. Chọn thư mục cập nhật bản nháp; lưu cài đặt hoặc lên lịch để áp dụng nó. Việc hủy giữ nguyên bản nháp. Không cần có trình trợ giúp máy tính để bàn hoặc quy trình bổ sung.

Thư mục mới tạo một thư mục con có tên ở vị trí hiện đang mở, sau đó mở nó ra. Các mục hiện có không bao giờ bị ghi đè. Việc hủy mục nhập tên không tạo ra gì; việc hủy bộ chọn sau khi tạo sẽ để lại thư mục mới trên đĩa. Vị trí tải xuống hoặc sao lưu đã lưu của bạn chỉ thay đổi sau khi chọn và lưu. Trong Docker, bộ chọn giải thích những đường dẫn nào được chia sẻ và hiển thị cả đường dẫn vùng chứa cũng như đường dẫn máy tính được định cấu hình của nó khi có sẵn.

<a id="local-download-mirror-jellyfin"></a>

## 💿 Nhân bản tải xuống cục bộ (Jellyfin)

Dùng [spotDL](https://github.com/spotDL/spotify-downloader) để lưu bản âm thanh của từng danh sách phát đã đồng bộ vào một thư mục riêng để nghe ngoại tuyến. Để xem cả bài hát và danh sách phát trong Jellyfin, hãy chọn thư mục tải xuống làm đường dẫn cho thư viện nhạc Jellyfin.

```text
<DOWNLOAD_DIR>/
  <Playlist>/
    <Playlist>.m3u8          # auto-(re)generated; Jellyfin imports it as a playlist
    cover.jpg                # the source playlist cover, highest resolution
    <AlbumArtist>/
      <Album>/
        Artists - Title.mp3  # tagged + cover art embedded
```

Kích hoạt nó bằng cách cài đặt `DOWNLOAD_DIR` và cài đặt spotDL + ffmpeg:

```bash
uv tool install spotdl       # isolated CLI; or: pipx install spotdl
# ffmpeg required: winget install ffmpeg   (or: spotdl --download-ffmpeg)
```

- **Cập nhật từng phần** — Sau lần tải toàn bộ đầu tiên, hệ thống tải các bài mới thêm và thử lại các lượt tải bị lỗi. Nếu bị gián đoạn, quá trình sẽ tiếp tục trong thư mục đã dành riêng. Trước khi xóa tệp, API chính thức của nguồn phải xác nhận rằng phiên bản danh sách phát không đổi và hệ thống đã đọc đủ các bài hát. Các dịch vụ khác và cách đọc chỉ dùng cookie hiện chưa thể xác nhận điều này. Nếu đã xác minh mà vẫn không xóa được, hệ thống giữ lại tệp và liên kết tương ứng để thử lại. Có thể bỏ tệp khỏi M3U8 khi chắc chắn bài hát không còn ở nguồn và không bài nào trong danh sách hiện tại dùng tệp đó. Các thư mục cũ chưa xác định rõ thuộc danh sách nào vẫn được giữ riêng. Tùy chọn LOCAL_MIRROR_VERBOSE đã bị loại bỏ. Nhật ký hiển thị tiến độ và lỗi mà không ghi lại đầu ra thô của trình tải.
- **Thứ tự trong `.m3u8`** — Theo mặc định, Spotify xếp các bài vừa thêm lên đầu. Đặt `LOCAL_MIRROR_ORDER=oldest` để đảo thứ tự. Các danh sách khác giữ nguyên thứ tự và các lần lặp của bài hát ở nguồn. Các danh sách này chỉ gồm những bài hiện có ở nguồn. Âm thanh của bài đã rời danh sách vẫn được giữ trên đĩa. Chạy `uv run main.py --refresh-local` để tạo lại tệp M3U8 và ảnh bìa riêng. Âm thanh, thẻ và ảnh bìa nhúng hiện có được giữ nguyên. Khi tạo lại, hệ thống chỉ cập nhật thời điểm sửa đổi của tệp Spotify do bản sao cục bộ quản lý nếu có thể xác minh tệp đang mở và lưu thông tin sở hữu đã cập nhật. SongMirror chỉ thay đổi thời gian của tệp thông qua tệp đang mở đã được xác minh, kể cả trên Windows gốc, và không bao giờ đi theo một đường dẫn. Nếu một nền tảng không thể ghi ngày cho tệp đang mở, quá trình tạo lại sẽ ghi một lưu ý vào nhật ký và giữ nguyên thời gian hiện có. Âm thanh mới, dù tải về hay sao chép từ thư viện, nếu không thể áp dụng và xác minh ngày nguồn thì sẽ không được xuất bản và vẫn chờ để thử lại.
- Danh sách phát bao gồm Jellyfin — Jellyfin bỏ qua tệp bìa bên cạnh m3u, vì vậy hãy đặt `JELLYFIN_URL` + `JELLYFIN_API_KEY` và mỗi lượt tải lên bìa danh sách phát thực thông qua Jellyfin API.
- **Đồng bộ danh sách phát Jellyfin**: các danh sách phát Jellyfin được nhập từ các tệp `.m3u8` này là chỉ đọc đối với việc đồng bộ, nên một lần đồng bộ nhắm tới cùng tên sẽ bỏ qua danh sách phát đó. Để đồng bộ các danh sách phát khác trực tiếp vào Jellyfin, xem [Jellyfin](../jellyfin-compatibility.md).
- **Chọn nguồn** — Hệ thống đọc danh sách phát từ dịch vụ đã chọn để đồng bộ. Danh sách phát Spotify được tải qua URL danh mục. Với các nguồn khác, kể cả Last.fm, hệ thống tìm theo nghệ sĩ và tên bài hát. Khi biết cả hai thời lượng, tệp lệch quá 15 giây so với thời lượng yêu cầu sẽ không được dùng. Tệp hiện có vẫn được giữ trên đĩa và bài hát tiếp tục chờ thử lại.
- **Thư viện của bạn trước (FLAC thật)**: trỏ `LOCAL_LIBRARY_DIR` tới một cây nhạc có sẵn, mỗi bài tìm thấy ở đó sẽ được **sao chép vào thư mục danh sách phát ở định dạng gốc**, nên FLAC vẫn là FLAC. Chỉ những bài không có bản khớp cục bộ mới chuyển sang spotDL. Việc đối khớp dùng thẻ ISRC trước, rồi tới tên bài và nghệ sĩ, theo đúng quy tắc của bộ máy đồng bộ. SongMirror sao chép âm thanh từ thư viện của bạn vào một vùng chuẩn bị riêng. Hệ thống bổ sung thẻ và ảnh bìa nhúng còn thiếu, đồng thời áp dụng thời điểm thêm bài từ Spotify trước khi xuất bản bản sao. Hệ thống không liên kết trực tiếp tới và không sửa đổi các tệp gốc trong thư viện của bạn. Để trống nghĩa là tắt.
- Chất lượng âm thanh - nguồn là YouTube, vì vậy nếu không có cookie YT Music Premium thì mức trần là ~128–160 kbps. `LOCAL_MIRROR_FORMAT=opus` giữ luồng gốc của YouTube mà không cần mã hóa lại mp3; cookie Premium (`LOCAL_MIRROR_COOKIE_FILE`) mở khóa 256 kbps AAC. Chọn `flac` chỉ thay đổi vùng chứa đầu ra; nguồn âm thanh nén mất dữ liệu không thể trở thành âm thanh không mất dữ liệu. Muốn âm thanh không mất dữ liệu thật sự, hãy dùng `LOCAL_LIBRARY_DIR`.

**Nâng cấp và quay lại phiên bản cũ.** Dừng tiến trình đang ghi và sao lưu thư mục gốc tải xuống cùng với DOWNLOAD_STATE_FILE tương ứng. Sau khi nâng cấp, hãy chạy một lượt bình thường để xác minh các thư mục được quản lý và các bản xuất. Chỉ tạo lại thì không tạo bản xuất mới cho các thư mục cũ chưa được gắn kết. Giữ nguyên đường dẫn hiển thị khi di chuyển bộ lưu trữ, hoặc bắt đầu với thư mục gốc và tệp trạng thái riêng, đồng thời để dữ liệu media và trạng thái cũ ở cùng nhau. Việc một tệp đã có trên đĩa khớp với bài hát không có nghĩa là được phép xóa nó. Để quay lại phiên bản cũ, hãy khôi phục bản sao lưu đi kèm từ trước khi nâng cấp về đúng đường dẫn ban đầu, hoặc chạy phiên bản cũ với một thư mục gốc trống và tệp trạng thái riêng.

**Tệp được giữ lại để an toàn.** Nếu một tệp không còn khớp với bản ghi sở hữu đã lưu, SongMirror giữ lại cả âm thanh lẫn lệnh xóa đang chờ. Nhật ký cục bộ báo cáo các lần xóa bị bỏ qua do không xác minh được quyền sở hữu. Hãy kiểm tra các tệp đã bị di chuyển hoặc thay thế, hoặc bộ lưu trữ làm thay đổi thời gian của tệp. Khả năng tương thích SMB/CIFS của bản sao cục bộ không được kiểm định. Trên một thư mục chia sẻ QNAP đã thử nghiệm, thời gian của tệp thay đổi sau khi ghi thành công dù dữ liệu âm thanh và danh tính tệp vẫn giữ nguyên. Điều này có thể làm mất dấu thời gian lịch sử từ Spotify của tệp và để lại âm thanh lỗi thời trên đĩa.

**Xuất bản cục bộ.** SongMirror ghi âm thanh mới vào một tên tệp tạm không được nhận diện là media, rồi xuất bản tệp hoàn chỉnh mà không thay thế đường dẫn hiện có. Các đường dẫn POSIX đã được kiểm định cần hỗ trợ liên kết cứng trên hệ thống tệp đích. Trên Windows gốc, hệ thống đổi tên mà không ghi đè trong cùng một volume. Nếu thao tác này không khả dụng, tệp và trạng thái hiện có được giữ nguyên và việc tải về hoặc sao chép từ thư viện vẫn có thể được thử lại. Các hệ thống tệp trước đây chấp nhận sao chép trực tiếp giờ đây có thể cần một ổ đĩa cục bộ được hỗ trợ. Hãy dùng một thư mục gốc tải xuống mới với tệp trạng thái riêng nếu ổ đĩa hiện tại không thể xuất bản an toàn. Giữ dữ liệu media và trạng thái cũ cùng nhau để có thể quay lại phiên bản cũ.

Một lần sao chép bị gián đoạn có thể để lại tệp tạm không được nhận diện là media. Một tệp hoàn chỉnh được xuất bản ngay trước khi gián đoạn có thể được xác minh và dùng lại khi thử lại mà không được cấp quyền xóa. Các tệp cũ được đánh dấu chưa hoàn chỉnh vẫn bị loại khỏi bản xuất và có thể được giữ lại bên cạnh âm thanh đã khôi phục.

SongMirror không tự động trích xuất FLAC từ danh mục phát trực tuyến. Mọi nguồn âm thanh mới phải đáp ứng trước các yêu cầu trong `docs/monochrome-flac-assessment.md`: một điểm cuối tải về hoặc xuất dữ liệu do nhà cung cấp công bố và có phiên bản, sự cấp quyền theo người dùng, quyền sao chép lâu dài rõ ràng, quy định được ghi rõ về vùng, thời hạn và việc dùng ngoại tuyến, cùng với việc không vượt qua DRM hay kiểm soát truy cập. Chỉ dùng bản sao cục bộ cho nội dung thuộc về bạn hoặc bạn được phép sao chép.

<a id="connecting-each-service"></a>

## 🔌 Kết nối từng dịch vụ

Trong ứng dụng web, trang Tài khoản sẽ hướng dẫn bạn từng dịch vụ và hiển thị các giá trị chính xác cần dán. Không có gì được ủy quyền thông qua bên thứ ba.

<a id="credential-renewal"></a>

### Gia hạn thông tin xác thực

SongMirror làm mới thông tin xác thực đúng lúc chứ không phải bằng bộ hẹn giờ làm mới mã thông báo riêng biệt. Mỗi lượt đồng bộ hóa thủ công hoặc theo lịch trình sẽ xác thực các trình kết nối mà nó sử dụng và gia hạn mã thông báo truy cập được hỗ trợ trước yêu cầu đầu tiên (hoặc một lần sau khi từ chối xác thực). Việc mã thông báo truy cập tồn tại trong thời gian ngắn hết hạn giữa các lần chuyển là điều bình thường. Mã thông báo làm mới lâu dài hoặc cookie gia hạn mới là điều quan trọng. Trang Tài khoản xác thực trạng thái khi tải hoặc lấy lại tiêu điểm, nhưng đó không phải là bảo trì phiên nền; đã bật lịch trình đồng bộ hóa.

| Dịch vụ | Hành vi đổi mới |
| --- | --- |
| Spotify | Kết nối mặc định tạo ra mã thông báo truy cập của trình phát web từ cookie `sp_dc` đã lưu theo yêu cầu và thử lại bằng mã thông báo mới sau `401`; phiên đăng nhập cơ bản vẫn có thể bị thu hồi. Ứng dụng dành cho nhà phát triển kế thừa OAuth vẫn được hỗ trợ cho các bản cài đặt hiện có. |
| TIDAL | Mã thông báo truy cập trình phát web đã nhập sẽ tự động gia hạn thông qua `auth.tidal.com` bằng cách sử dụng mã thông báo làm mới từ phản hồi đăng nhập. SongMirror giữ lại mã thông báo làm mới hiện có khi một phản hồi bỏ qua nó và duy trì mã thông báo đã xoay khi TIDAL trả về một mã thông báo. Đăng xuất hoặc thu hồi vẫn yêu cầu một bản chụp mới. |
| Qobuz | `X-User-Auth-Token` đã dán được sử dụng cho đến khi Qobuz từ chối nó, sau đó phải được chụp lại. |
| Deezer | Ống tồn tại trong thời gian ngắn JWT tự động gia hạn từ `refresh-token` đã lưu trước khi sử dụng và một lần sau `401/403`; trạng thái đổi mới luân phiên vẫn được duy trì. |
| Amazon Music | Mã thông báo truy cập web sẽ gia hạn thông qua `/pandaToken` bằng cách sử dụng tác nhân người dùng, người giới thiệu và cookie trong danh sách cho phép của trình duyệt đã thu thập. Bối cảnh thiết bị khởi động luồng `POST config.json?skipToken=false` hiện tại khi cần và các cookie đã xoay vẫn được duy trì. Đăng xuất, thay đổi bảo mật hoặc thu hồi phía máy chủ vẫn yêu cầu bản chụp mới. |
| Apple Music | Không thể gia hạn Bearer và Media-User-Token đã dán trước SongMirror và phải được chụp lại sau khi bị từ chối. |
| YouTube Music | Data API OAuth tự động làm mới trong vòng 60 giây sau khi hết hạn. Chế độ trình duyệt thử xoay cookie của Google bất cứ khi nào mục tiêu đồng bộ hóa được tạo; phiên trình duyệt đã hết hạn phải được xuất lại. |
| Last.fm | Dán yêu cầu mới khi phiên trình duyệt hết hạn. Ở chế độ API, kết nối lại nếu quyền bị thu hồi. |
| Jellyfin | Khóa API không có chu kỳ làm mới mã thông báo truy cập; chỉ thay thế nó nếu nó bị thu hồi hoặc xóa. |

<a id="spotify"></a>

### Spotify

1. Đăng nhập tại <https://open.spotify.com>.
2. Mở trình duyệt DevTools (`F12`) → Ứng dụng (Chrome/Edge) hoặc Bộ nhớ (Firefox) → Cookies → `https://open.spotify.com`.
3. Sao chép giá trị của cookie `sp_dc` và dán vào Tài khoản → Spotify.

Phiên web đăng nhập duy nhất đó xử lý việc duyệt thư viện, đọc và ghi danh sách phát cũng như tìm kiếm danh mục. Nó không yêu cầu ứng dụng dành cho nhà phát triển Spotify, khóa API hoặc tài khoản Premium. Coi `sp_dc` như mật khẩu: SongMirror lưu trữ nó trong thư mục dữ liệu riêng tư, nhưng việc tích hợp sử dụng các hoạt động của trình phát web nội bộ của Spotify và có thể cần bảo trì nếu Spotify thay đổi chúng. Thông tin xác thực hiện có của ứng dụng dành cho nhà phát triển OAuth vẫn là thông tin dự phòng tương thích.

<a id="tidal"></a>

### TIDAL

1. Mở [Trình phát web của TIDAL](https://listen.tidal.com), mở DevTools → Mạng và bật Lưu giữ nhật ký.
2. Đăng xuất và đăng nhập lại, sau đó lọc danh sách Mạng để tìm `oauth2/token`.
3. Chọn yêu cầu `auth.tidal.com/v1/oauth2/token` thành công. Trong Tải trọng (Chrome/Edge) hoặc Yêu cầu (Firefox), sao chép giá trị biểu mẫu `client_id` vào trường ID khách hàng trình phát web của SongMirror.
4. Mở tab Phản hồi của yêu cầu và sao chép JSON hoàn chỉnh của nó vào phản hồi mã thông báo của trình phát web. Nó phải bao gồm cả `access_token` và `refresh_token`.
5. Kết nối. SongMirror ngay lập tức thực hiện cấp phép làm mới và từ chối báo cáo thành công nếu ID khách hàng đó không thể gia hạn.

ID khách hàng OAuth là siêu dữ liệu yêu cầu và không phải là xác nhận quyền sở hữu số `cid` bên trong mã thông báo truy cập của TIDAL. SongMirror chỉ trích xuất mã thông báo truy cập, mã thông báo làm mới, ID khách hàng, phạm vi, thời hạn sử dụng và quốc gia danh mục; dữ liệu phản hồi không liên quan sẽ bị loại bỏ. Nó gia hạn ngay trước khi hết hạn và một lần sau khi từ chối xác thực thông qua `https://auth.tidal.com/v1/oauth2/token`, duy trì vòng quay mã thông báo làm mới. Dán tiêu đề yêu cầu OpenAPI cũ hơn vẫn tương thích, nhưng vì nó không chứa mã thông báo làm mới nên vẫn cần được dán lại sau khi hết hạn. Chỉ siêu dữ liệu danh mục và danh sách phát của người dùng đã đăng nhập mới được sử dụng—nội dung phát lại nằm ngoài sự tích hợp này.

<a id="qobuz"></a>

### Qobuz

Đăng nhập tại <https://play.qobuz.com>, mở DevTools → Mạng và lọc `api.json/0.2`. Chọn bất kỳ yêu cầu nào chứa `X-App-Id` và `X-User-Auth-Token`—bao gồm yêu cầu `album/story` đã được xác thực—sau đó sao chép tiêu đề yêu cầu của yêu cầu đó hoặc sao chép dưới dạng cURL và dán vào trình hướng dẫn. SongMirror chỉ tồn tại hai giá trị đó, gửi chúng bằng luồng dựa trên tiêu đề giống như trình phát web và loại bỏ cookie cũng như siêu dữ liệu trình duyệt không liên quan. Không yêu cầu phê duyệt doanh nghiệp API hoặc id người dùng; thông tin đăng nhập của đối tác hiện tại vẫn là phương án dự phòng môi trường tương thích.

Bộ điều hợp chỉ sử dụng điểm cuối tìm kiếm danh mục và danh sách phát—nó không yêu cầu URL luồng hoặc tệp.

<a id="deezer"></a>

### Deezer

Đăng nhập tại <https://www.deezer.com>, mở DevTools → Mạng và tải lại trang. Lọc tìm `auth.deezer.com/login/renew`, sao chép tiêu đề của yêu cầu đó (hoặc sao chép dưới dạng cURL) và dán vào trường gia hạn. Thay vào đó, Firefox có thể sao chép cookie yêu cầu dưới dạng khối được phân cách bằng dấu chấm phẩy; hình dạng đó cũng được chấp nhận. SongMirror chỉ giữ lại cookie `refresh-token` chuyên dụng và sử dụng nó để tự động gia hạn Pipe JWT tồn tại trong thời gian ngắn của Deezer. Bạn cũng có thể dán yêu cầu `pipe.deezer.com/api` hiện tại làm khởi động ngay lập tức, nhưng điều này không bắt buộc khi định cấu hình gia hạn. Việc bổ sung và xóa danh sách phát đều sử dụng phiên Pipe có thể tái tạo; không cần cookie `arl`. Mã thông báo OAuth dành cho nhà phát triển hiện tại vẫn là phương án dự phòng môi trường tương thích.

<a id="amazon-music"></a>

### Amazon Music

Không cần có sự phê duyệt của nhà phát triển đối với trình kết nối mặc định. Nó sử dụng các tuyến đường gia hạn mã thông báo và GraphQL đã được xác thực tương tự như trình phát web Amazon Music:

1. Đăng nhập trên trang Amazon Music của khu vực bạn và mở DevTools → Mạng.
2. Tải lại trang, lọc `config.json` và chọn yêu cầu đăng nhập. (`pandaToken` cũng hoạt động khi nó xuất hiện nhưng không bắt buộc.)
3. Chọn Sao chép tiêu đề yêu cầu hoặc Sao chép dưới dạng cURL, sau đó dán vào trường gia hạn. Giữ các tiêu đề `User-Agent`, `Referer` và `Cookie` hoàn chỉnh để SongMirror có thể phát lại cùng một ngữ cảnh trình duyệt.
4. Tùy chọn sao chép Phản hồi `config.json` đã đăng nhập vào trường bootstrap; SongMirror thường có thể tìm nạp bối cảnh thiết bị đó bằng phiên gia hạn. Để trống trường khởi tạo tùy chọn nếu phản hồi có thông tin thiết bị nhưng thiếu `accessToken`.

SongMirror lấy cùng một giá trị ủy quyền `AmznMusic` cục bộ và làm mới nó thông qua `/pandaToken` trước khi hết hạn hoặc một lần sau khi từ chối xác thực. Trong quá trình kết nối, nó sử dụng yêu cầu cấu hình kiểu trình duyệt hiện tại khi cần ngữ cảnh của thiết bị, yêu cầu `/pandaToken` tạo mã thông báo truy cập và từ chối kết nối nếu Amazon thu hồi cookie gia hạn Âm nhạc. Nó chỉ lưu trữ tác nhân người dùng trình duyệt, ngôn ngữ, tham chiếu Âm nhạc, danh sách cho phép có tên của cookie phiên/xác thực Amazon và ngữ cảnh giới hạn của thiết bị Music-client; phân tích, thử nghiệm, bảng điều khiển AWS, CSRF và dữ liệu trình duyệt không liên quan khác sẽ bị loại bỏ. Những cookie được giữ lại đó vẫn nhạy cảm, vì vậy hãy giữ SongMirror ở chế độ riêng tư trên LAN của bạn. Đăng xuất, thay đổi mật khẩu/bảo mật hoặc thu hồi từ phía Amazon vẫn có thể yêu cầu một lần chụp mới.

Các trang khu vực được hỗ trợ: `amazon.com`, `amazon.co.uk`, `amazon.de`, `amazon.fr`, `amazon.it`, `amazon.es`, `amazon.co.jp`, `amazon.ca`, `amazon.com.au`, `amazon.com.br`, `amazon.com.mx`, `amazon.in`, `amazon.ae`, `amazon.sa`, `amazon.eg`. Ngôn ngữ giao diện của SongMirror không quyết định thị trường của tài khoản bạn.

Đây là giao diện web-client của bên thứ nhất không được hỗ trợ và Amazon có thể thay đổi giao diện này mà không cần thông báo trước. Tài liệu [Amazon Music Web API](https://developer.amazon.com/docs/music/API_web_overview.html) vẫn là bản beta kín; thông tin đăng nhập của đối tác được phê duyệt vẫn là dự phòng tùy chọn khi được định cấu hình thông qua các biến môi trường.

<a id="apple-music"></a>

### Apple Music

Không cần tài khoản Nhà phát triển Apple - hai tiêu đề từ `music.apple.com` là đủ. Mở <https://music.apple.com>, đăng nhập, mở DevTools → Mạng, phát bài hát, lọc `amp-api.music.apple.com` và từ bản sao tiêu đề của bất kỳ yêu cầu nào:

- `authorization: Bearer eyJ...` → Bearer mã thông báo (phần `eyJ...`, không có `Bearer `)
- `media-user-token: ...` → Mã thông báo người dùng (giá trị đầy đủ)

Trình hướng dẫn kết nối cho phép bạn dán các tiêu đề thô và phân tích các giá trị cho bạn. Token tháng trước; dán lại chúng trên trang Tài khoản khi chúng hết hạn.

ID Apple không có đăng ký Apple Music đang hoạt động vẫn có thể kết nối ở chế độ chỉ Danh mục. Ở chế độ đó, hãy dán liên kết danh sách phát Apple Music công khai trên Chuyển để sao chép liên kết đó sang một dịch vụ được kết nối khác. Duyệt thư viện Apple, đồng bộ hóa theo lịch và sử dụng Apple Music làm đích chuyển vẫn yêu cầu đặc quyền trả phí CloudLibrary; SongMirror hiển thị các thao tác đó là không khả dụng thay vì coi thông tin xác thực danh mục hợp lệ là đã hết hạn.

<a id="youtube-music"></a>

### YouTube Music

Nói chuyện với [YouTube Data API v3](https://developers.google.com/youtube/v3) chính thức, có mã thông báo làm mới OAuth bền và vẫn tồn tại sau khi khởi động lại.

1. Trong [Google Bảng điều khiển đám mây](https://console.cloud.google.com), tạo dự án, bật YouTube Data API v3 và tạo ứng dụng khách OAuth thuộc loại TV và thiết bị Đầu vào hạn chế.
2. Chế độ **Thử nghiệm** dùng được khi phát triển: thêm tài khoản Google của bạn làm người dùng thử trên màn hình chấp thuận OAuth, rồi kết nối lại khi mã làm mới hết hạn sau bảy ngày. Chế độ **Chính thức** là tùy chọn để chạy tự động lâu hơn; xem [quy định của Google về thời hạn mã](https://developers.google.com/identity/protocols/oauth2#expiration).
3. Trong ứng dụng, dán ID khách hàng + bí mật và hoàn thành mã thiết bị trên màn hình.

> Hạn ngạch: Data API cho phép 10.000 đơn vị/ngày (một lần tìm kiếm tốn 100, thêm/xóa 50). Bảo trì trạng thái ổn định là rẻ; lượng tồn đọng lớn lần đầu có thể đạt đến giới hạn và tiếp tục vào ngày hôm sau.

Để chuyển danh sách riêng tư giữa các tài khoản Google, hãy kết nối cả hai; với danh sách công khai, chỉ cần kết nối tài khoản đích và dán liên kết. Chế độ trình duyệt bao gồm danh sách video YouTube thông thường và đọc mọi trang. Dùng **Chế độ không hạn ngạch** cho bản sao dài; kết nối Data API vẫn có hạn mức hằng ngày. Nếu YouTube yêu cầu kênh, hoàn tất thiết lập bằng tài khoản đích rồi thử lại. Xem [hướng dẫn chuyển tài khoản](../youtube-account-transfers.md).

<a id="soundcloud"></a>

### SoundCloud

Kết nối dịch vụ tại **Tài khoản → SoundCloud**. Dùng **Chế độ không hạn ngạch** với phiên trình duyệt đã đăng nhập hoặc dùng OAuth với ứng dụng được cấu hình trên máy chủ. Bạn có thể duyệt, sao chép và đồng bộ các danh sách phát của mình. [Hướng dẫn kết nối](../provider-application-credentials.md)

Tại `soundcloud.com/you/sets`, sao chép yêu cầu `/me/library/all` và yêu cầu tải trang `you/sets` từ bảng Mạng dưới dạng cURL (bash). Trình duyệt có thể ghi loại yêu cầu tải trang là Doc hoặc Document. Yêu cầu tải trang cho phép SongMirror thử gia hạn phiên. Nếu SoundCloud yêu cầu xác minh, hãy hoàn tất trong trình duyệt rồi kết nối lại. Nếu SoundCloud là bản sao trong nhóm nguồn chính, các đích khác có thể tiếp tục đồng bộ.

<a id="lastfm"></a>

### Last.fm

Việc đồng bộ danh sách phát tới Last.fm không được hỗ trợ nên không bao giờ là đích đến của danh sách phát. Nó góp **lịch sử nghe** dưới dạng các bộ sưu tập chỉ đọc, và **Loved Tracks** của nó là một bộ sưu tập bài hát yêu thích giống như ở mọi nhà cung cấp khác, và trở nên ghi được khi bạn cấp quyền cho tài khoản.

Để truy cập không cần khóa, mở **Tài khoản → Last.fm → Chế độ không hạn ngạch** rồi dán yêu cầu trang chủ từ trình duyệt đã đăng nhập. Ảnh Docker có sẵn Chromium. Dán yêu cầu mới khi phiên hết hạn.

Khi dùng API, hãy dùng thông tin xác thực ứng dụng dùng chung của máy chủ hoặc khóa riêng.

1. Tạo tài khoản API tại <https://www.last.fm/api/account/create>. Ghi lại cả **khóa API** và **khóa bí mật chia sẻ**.
2. Trong Tài khoản → Last.fm, dán cả hai rồi hoàn tất trang cấp quyền của Last.fm.

Có hai mức thông tin đăng nhập, và mức thứ hai mới mở khả năng ghi:

| Bạn cung cấp | Bạn nhận được |
| --- | --- |
| khóa API + tên người dùng | quyền đọc công khai trang cá nhân đó |
| + khóa bí mật chia sẻ + cấp quyền | quyền đọc **riêng tư**, cùng với việc thêm và bỏ bài hát yêu thích |

Việc cấp quyền là một vòng đi qua trình duyệt duy nhất: SongMirror đưa bạn tới Last.fm, bạn chấp thuận ứng dụng, và mã trả về được đổi thành **khóa phiên có thời hạn vô hạn**. Khác với mọi thông tin đăng nhập dán ở bảng trên, khóa này không bao giờ cần lấy lại. Bạn có thể thu hồi nó trong phần cài đặt tài khoản Last.fm.

Những gì có sẵn:

| Bộ sưu tập | Nội dung |
| --- | --- |
| **Loved Tracks** | bộ sưu tập bài hát yêu thích. Luôn đọc được; **ghi được** sau khi cấp quyền, nên các bài yêu thích trên Spotify, TIDAL hay Apple có thể đồng bộ *vào* Last.fm |
| **Top Tracks (7 ngày … toàn bộ thời gian)** | sáu bộ sưu tập chỉ đọc được xếp hạng, mỗi khoảng thời gian của Last.fm một bộ |
| **Recent Scrobbles** | dòng lịch sử phát, trừ bài đang phát |

Ba giới hạn nên biết trước khi dựa vào nó:

- **Không có ISRC.** Các điểm cuối `user.*` chỉ trả về tên nghệ sĩ và tên bài, nên bài của Last.fm được khớp theo tên chứ không theo danh tính danh mục. Hãy chuẩn bị cho vài trường hợp sai bản mà một nhà cung cấp có ISRC sẽ tránh được. Trước khi đánh dấu yêu thích, SongMirror hỏi `track.getInfo` để lấy cách viết chuẩn của Last.fm, nhờ đó một tên bài gần giống không tạo thêm mục thứ hai.
- **Các bộ sưu tập xếp hạng không có ngày.** Top Tracks không mang dấu thời gian cho từng bài, nên những bài đó đồng bộ mà không có ngày và không thể quyết định thứ tự theo ngày thêm.
- **Các tuyến danh sách phát không áp dụng.** Việc đồng bộ bài hát yêu thích *vào* Last.fm buộc phải dùng tuyến gốc. Không có danh sách phát nào để tuyến tạo danh sách phát theo tên ghi vào.

Nếu không có khóa bí mật chia sẻ, trang cá nhân bạn trỏ tới phải công khai Loved Tracks và Top Tracks của nó.

<a id="headless-cli"></a>

## 🖥️ không có giao diện đồ họa CLI

Thích `.env` + cron / Task Scheduler? Công cụ tương tự chạy mà không có giao diện đồ họa.

```bash
uv sync
cp .env.example .env            # fill in credentials
uv run main.py                  # dry run — prints every add/remove it *would* do
uv run main.py --execute        # apply for real
```

Cờ hữu ích:

```bash
uv run main.py --execute --playlists "Aurora,Chill"   # only these pairs
uv run main.py --execute --loop --interval 15m        # run forever
uv run main.py --execute --max-removals 100           # one-off larger cleanup
uv run main.py --execute --sync-mode group --sync-source spotify \
  --authorities spotify,apple --providers spotify,apple,tidal,ytmusic
```

Các biến env chính (xem `.env.example`): thông tin xác thực cho bất kỳ nhà cung cấp nào bạn sử dụng, `PLAYLISTS`, `SYNC_INTERVAL`, `MAX_ADDS` / `MAX_REMOVALS`, `DOWNLOAD_DIR`, `SYNC_MODE`, `SYNC_SOURCE`, `SYNC_AUTHORITIES` và `PROVIDERS`.

<a id="safety-rails"></a>

## 🛡️ Biện pháp đảm bảo an toàn

Việc xóa có tính chất phá hoại nên chúng được bảo vệ:

- mô phỏng là mặc định — không có gì thay đổi nếu không có `--execute` (hoặc hành động đồng bộ hóa thực của giao diện người dùng).
- Nếu nguồn trả về 0 bản nhạc cho danh sách phát mà mục tiêu hiển thị là không trống thì việc xóa sẽ bị bỏ qua (lỗi API tạm thời không thể làm trống danh sách phát).
- **Tính năng xóa mặc định bị tắt** — `MAX_REMOVALS=0` giữ lại mọi thao tác xóa; chúng chỉ được ghi vào nhật ký và không bao giờ được thực hiện. Vì vậy, việc gỡ bài hát do bản quyền trên một nền tảng không gây ra chuỗi xóa trên các nền tảng khác. Bật **Đồng bộ việc xóa bài hát** cho từng lần đồng bộ được cấu hình hoặc đặt `MAX_REMOVALS`. Kể cả khi đã bật, nếu số thao tác xóa đang chờ trong một lượt chạy vượt quá giới hạn, tất cả đều được bỏ qua và ghi vào nhật ký.
- **Bị gỡ khỏi danh mục không bao giờ làm xóa**: khi bật xóa, một bài hát rời khỏi danh sách phát chỉ bị xóa khỏi các dịch vụ khác khi danh mục mà nó rời đi vẫn còn cung cấp nó. Bài hát mà danh mục đó không cung cấp, như bài bị gỡ vì bản quyền, vẫn được giữ trên các dịch vụ khác. Trong đồng bộ một chiều, điều này cũng giữ lại bài hát chỉ được thêm vào bản sao khi nguồn không cung cấp nó. Mỗi câu trả lời được lưu lại, nên một lần xóa đang bị giữ chỉ được kiểm tra một lần thay vì ở mọi lượt.
- `MAX_ADDS` giới hạn mọi thao tác ghi tạo dấu thời gian trong thẻ đồng bộ hóa, bao gồm cả sửa chữa theo trình tự thời gian. Nếu một trận đấu được khôi phục cũ hơn cần phát lại hậu tố lớn hơn giới hạn cho phép, SongMirror sẽ trì hoãn nó sang lượt tiếp theo thay vì làm cho nó xuất hiện mới nhất hoặc gây ra sự bùng nổ nhà cung cấp khổng lồ. Chuyển một lần không có lượt tiếp theo nên không bao giờ bị trì hoãn: nó sao chép mọi bản nhạc được yêu cầu, nối thêm theo thứ tự nguồn trừ khi bạn bật "Duy trì đơn hàng đã thêm gần đây" cho lần chuyển đó, việc này sẽ chi tiêu bất kỳ chi phí sửa chữa nào.
- Apple Music và Deezer thêm bài hát tìm lại được vào cuối danh sách phát. Cả hai dịch vụ đều không cho chèn bài vào vị trí cụ thể. Xóa một bài sẽ xóa mọi bản sao của bài đó, và danh sách có thể chưa hiển thị ngay các thay đổi. Thêm bản sao rồi xóa mục gốc để khôi phục thứ tự có thể làm mất bài hát hoặc để lại bản trùng của các bài mới hơn nếu thao tác xóa thất bại. Biểu mẫu chuyển nhạc vô hiệu hóa tùy chọn giữ thứ tự cho hai dịch vụ này và giải thích lý do.
- Bảo vệ chống mất mát ròng - một bản nhạc phía mục tiêu giống như bản nhạc nguồn không khớp với dịch vụ đó sẽ được giữ lại chứ không bị xóa.
- Bất kỳ lỗi xác thực nhà cung cấp nào đều hủy bỏ thẻ của nhà cung cấp đó ngay lập tức — không xóa một phần mã thông báo đã hết hạn.
- Công việc hợp nhất phải hoàn thành mọi nguồn cấu thành được đọc trước khi xóa khỏi đích của nó; bất kỳ ảnh chụp nhanh nguồn một phần/không thành công nào sẽ chuyển sang hành vi chỉ bổ sung.

<a id="caching-song-archive"></a>

## 🗃️ Bộ nhớ đệm và lưu trữ bài hát

Mọi thứ có thể phân giải đều được lưu vào bộ nhớ đệm nên các lần chuyển ở trạng thái ổn định gần như ngay lập tức: bộ nhớ đệm phân giải trên mỗi dịch vụ (ISRC + tìm kiếm, bao gồm cả lỗi), bộ nhớ đệm danh sách theo dõi có khóa `snapshot_id`, liên kết nhận dạng chính xác trong SQLite và bỏ qua ảnh chụp nhanh cho mỗi cặp (`unchanged since last clean sync`).

Mỗi thẻ cũng lưu trữ siêu dữ liệu của mọi bản nhạc mà nó nhìn thấy vào `song_cache.db` — một tệp SQLite ngày càng phát triển. Các bản nhạc đã xóa vẫn được lưu trữ với tên, nghệ sĩ, album, thời lượng, ISRC, ảnh chụp nhanh thô JSON và dấu thời gian nhìn thấy lần đầu/lần cuối:

```bash
sqlite3 song_cache.db "SELECT name, artist, album, first_seen FROM songs ORDER BY first_seen DESC LIMIT 20"
```

<a id="resolve-mappings"></a>

### Giải quyết ánh xạ

Mỗi dịch vụ giữ bộ đệm phân giải riêng, ánh xạ khóa `title|artist` được chuẩn hóa tới id danh mục mà nó khớp với
dịch vụ đó. Một kết quả trùng khớp được sử dụng lại mãi mãi và kết quả "không khớp" cũng vậy, đó là nguyên nhân khiến đường đua không thành công
để khớp một lần và không thể so sánh được ở mỗi lần vượt qua sau đó.

Trang Ánh xạ trong giao diện người dùng web hiển thị trực tiếp các bộ đệm đó cho mỗi dịch vụ:

- tìm kiếm toàn bộ bộ đệm theo tiêu đề, nghệ sĩ hoặc id đã giải quyết
- lọc các mục nhập **được đặt thủ công** (kết quả khớp bạn đã chọn trong trình chỉnh sửa xung đột chuyển), các kết quả khớp **Bài hát gốc** (được đánh dấu bằng huy hiệu **Gốc** khi một bản đồng bộ hóa bật tùy chọn này đã chuyển sang dùng bản gốc nguyên bản) hoặc các mục nhập **không khớp**
- sửa id sai bằng cách dán liên kết của bản nhạc phù hợp (thao tác này chuyển một kết quả khớp **Gốc** thành ánh xạ đặt thủ công thông thường) hoặc xóa ánh xạ để lần tiếp theo tìm kiếm lại — xóa một dòng **Gốc** sẽ từ chối vĩnh viễn phương án dự phòng đó cho tài khoản này (sau đó bài hát hiển thị là **không khớp**; hãy xóa các mục không khớp để tìm lại đúng phiên bản đó)
- xóa mọi mục nhập "không khớp" cho một dịch vụ bằng một hành động, do đó, một loạt tra cứu không thành công sẽ được thử lại (thao tác này cũng xóa các lượt tìm bài hát gốc thất bại chưa bị từ chối trong khi vẫn giữ lại các bản gốc đã chấp nhận và các mục đã từ chối)

Khi tìm được một bài hát trước đó chưa khớp, Spotify, YouTube Music, TIDAL, Amazon Music, Apple Music, Qobuz và Navidrome/Subsonic sẽ thêm bài đó vào cuối danh sách phát. Bài hát sẽ xuất hiện trong số các bài mới thêm. Nếu thêm lại các bài mới hơn rồi không xóa được các mục gốc, danh sách sẽ có các bản trùng. Vì vậy, biểu mẫu chuyển nhạc vô hiệu hóa tùy chọn **Bảo toàn đơn hàng đã thêm gần đây** khi chuyển đến các dịch vụ này. Nếu dịch vụ đích hỗ trợ khôi phục thứ tự, SongMirror có thể thêm lại các bài mới hơn theo thứ tự trong danh sách nguồn. Với bộ sưu tập bài hát đã thích hoặc yêu thích của từng dịch vụ, chỉ danh sách các bài có trong bộ sưu tập được đồng bộ.

Các chỉnh sửa bị từ chối kèm theo thông báo rõ ràng trong khi quá trình đồng bộ hóa đang chạy vì thẻ giữ bộ đệm trong bộ nhớ cho nó.
toàn bộ thời gian và sẽ ghi đè lên chúng khi hoàn thành.

<a id="project-layout"></a>

## 🧱 Bố cục dự án

Mục nhập CLI: `uv run main.py` (miếng chêm mỏng) hoặc `python -m songmirror`. Mục web: `songmirror.web:app`.

```text
songmirror/
  engine/       # provider-agnostic sync core (no web deps): runner, matching, targets/, spotify, downloads, archive
  services/     # stateful services over the engine: accounts/ connectors, syncs, sync_service, transfers, playlists, settings
  web/          # FastAPI app: thin HTTP/SSE over services/ (routers/)
frontend/       # React + Vite SPA (built and served by the API in production)
```

Thêm một dịch vụ khác: lớp con `MirrorTarget`, triển khai ~8 phương thức, thêm trình tạo của nó vào `engine/targets`' `_REGISTRY` và lớp của nó vào `_CLASSES`, đồng thời thêm một `Connector` phù hợp trong `services/accounts`. Tất cả sự đối chiếu — khác biệt, thứ tự, biện pháp bảo vệ an toàn, ghi nhật ký, bỏ qua ảnh chụp nhanh — đều được kế thừa.

<a id="troubleshooting"></a>

## 🩺 Khắc phục sự cố

- `Missing required environment variable` — điền vào `.env` (CLI) hoặc kết nối dịch vụ trong giao diện người dùng.
- TIDAL báo cáo `Expired` — đăng xuất và đăng nhập lại tại `listen.tidal.com`, sau đó dán cả `client_id` từ tải trọng yêu cầu `oauth2/token` và Phản hồi hoàn chỉnh của nó JSON vào Tài khoản. Yêu cầu OpenAPI được sao chép chỉ tồn tại trong thời gian ngắn Bearer và không thể gia hạn.
- TIDAL báo cáo HTTP 429 - đây là giới hạn tốc độ tạm thời, không phải đăng nhập đã hết hạn. SongMirror tôn trọng việc trì hoãn thử lại của nhà cung cấp và lưu vào bộ nhớ đệm các lần kiểm tra tình trạng tài khoản thay vì liên tục thăm dò API.
- Qobuz hoặc báo cáo của Apple `Expired` / `401` / `403` — những phiên đã dán này không có bí mật có thể tái tạo; nắm bắt yêu cầu hoặc mã thông báo đăng nhập mới trong Tài khoản.
- Đồng bộ bài hát yêu thích của Apple báo `404` trên `/v1/me/favorites`: Apple đã từ chối endpoint ghi mục yêu thích cho tài khoản hoặc token này dù phiên vẫn hợp lệ. SongMirror coi Favorite Songs của Apple là chỉ đọc trong lượt đó: lượt thích trên Apple vẫn được đồng bộ sang các dịch vụ khác, Apple không nhận thêm hay xóa nào, và lượt đồng bộ báo lý do. Để ghi lượt thích vào Apple, hãy chỉnh sửa đồng bộ và gửi bài hát yêu thích của Apple Music tới một playlist mới thay vì Favorite Songs ở bước **Playlist**. Lấy lại `APPLE_BEARER_TOKEN` / `APPLE_USER_TOKEN` từ music.apple.com cũng có thể giúp ích.
- TIDAL cho biết mã thông báo thiếu quyền truy cập theo dõi lượt thích - nắm bắt phản hồi mã thông báo của trình phát web đã đăng nhập mới mang theo `r_usr` và `w_usr`.
- Gia hạn Deezer không thành công — nắm bắt yêu cầu `auth.deezer.com/login/renew` mới (hoặc cookie `refresh-token` của nó). Chỉ riêng Pipe Bearer hiện tại chỉ là một bootstrap tạm thời.
- Gia hạn Amazon Music không thành công — nắm bắt yêu cầu `POST /config.json?skipToken=false` đăng nhập mới với các tiêu đề `User-Agent`, `Referer` và `Cookie` hoàn chỉnh. Câu trả lời JSON là tùy chọn.
- YouTube Music chế độ trình duyệt hết hạn - xuất tiêu đề yêu cầu trình duyệt mới. Để thiết lập không cần giám sát lâu bền nhất, hãy sử dụng Data API OAuth với màn hình chấp thuận đang trong quá trình sản xuất.
- Spotify báo cáo Đã hết hạn — đăng nhập lại tại `open.spotify.com` và dán cookie `sp_dc` mới vào Tài khoản.
- Danh sách phát không được đồng bộ hóa — hãy xác nhận danh sách phát đó nằm trong phạm vi danh sách phát của đồng bộ hóa và tồn tại trên nguồn (mục tiêu được tạo tự động trên thẻ thực).

<a id="license"></a>

## 📄 Giấy phép

Bản quyền © 2026 [Ahnaf An Nafee](https://github.com/ahnafnafee).<br/>
Dự án này đã được cấp phép [MIT](../../LICENSE).

[Gắn sao trên GitHub][stars-link] · [Về đầu trang](#readme-top)

<!-- LINK GROUP -->

[docker-start-badge]: https://img.shields.io/badge/Docker-CE4512?logo=docker&logoColor=white&style=for-the-badge
[registry-badge]: https://img.shields.io/badge/GHCR-27221F?logo=github&logoColor=white&style=for-the-badge
[registry-link]: https://github.com/ahnafnafee/songmirror/pkgs/container/songmirror
[ci-shield]: https://img.shields.io/github/actions/workflow/status/ahnafnafee/songmirror/ci.yml?branch=main&label=CI&style=flat-square
[ci-link]: https://github.com/ahnafnafee/songmirror/actions/workflows/ci.yml
[license-shield]: https://img.shields.io/badge/license-MIT-CE4512?style=flat-square
[stars-shield]: https://img.shields.io/github/stars/ahnafnafee/songmirror?style=flat-square
[stars-link]: https://github.com/ahnafnafee/songmirror/stargazers
[website-link]: https://songmirror.ahnafnafee.dev/
