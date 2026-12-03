<div align="center"><a name="readme-top"></a>

<img src="../../.github/assets/mark.png" alt="" height="72">

# SongMirror

**Jaga playlist Anda tetap sinkron.**<br>
Jalankan sinkronisasi terjadwal di server sendiri, salin playlist sekali saja, atau simpan salinan musik lokal untuk Jellyfin. Gratis dan bersumber terbuka.

[![Jalankan dengan Docker][docker-start-badge]](#quick-start)
[![GHCR][registry-badge]][registry-link]
[![Dukung di Ko-fi][kofi-badge]][kofi-link]

[Instalasi terpandu](#guided-install) · [Layanan yang didukung](#supported-services) · [Fitur](#features) · [Tangkapan layar](guide.id.md#screenshots) · [Berkontribusi](#contributing) · [Dukung SongMirror](#support) · [Situs web][website-link]

<!-- LANGUAGE NAVIGATION -->
<p align="center"><a href="../../README.md" lang="en">English</a> · <a href="README.ar.md" lang="ar" dir="rtl">العربية</a> · <a href="README.tr.md" lang="tr">Türkçe</a> · <a href="README.es.md" lang="es">Español</a> · <a href="README.zh.md" lang="zh">简体中文</a> · <a href="README.fr.md" lang="fr">Français</a> · <a href="README.pt.md" lang="pt">Português</a> · <a href="README.de.md" lang="de">Deutsch</a> · <a href="README.ja.md" lang="ja">日本語</a> · <a href="README.hi.md" lang="hi">हिन्दी</a> · <a href="README.bn.md" lang="bn">বাংলা</a> · <a href="README.id.md" lang="id">Bahasa Indonesia</a> · <a href="README.ko.md" lang="ko">한국어</a> · <a href="README.it.md" lang="it">Italiano</a> · <a href="README.vi.md" lang="vi">Tiếng Việt</a></p>
<!-- /LANGUAGE NAVIGATION -->

<a href="guide.id.md#screenshots"><img src="../../.github/assets/songmirror-preview.webp" alt="SongMirror — Dasbor · Daftar putar" width="100%"></a>

[![CI][ci-shield]][ci-link]
[![MIT][license-shield]](../../LICENSE)
[![Beri bintang di GitHub][stars-shield]][stars-link]

</div>

<a id="quick-start"></a>

## 🚀 Mulai Cepat

**Linux / macOS**

```bash
script=$(curl -fsSL https://raw.githubusercontent.com/ahnafnafee/songmirror/06d03f72dd2524e980ca1bb4e3818f96c9f85146/scripts/install.sh) && sh -c "$script" sh latest
```

**Windows PowerShell**

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/ahnafnafee/songmirror/06d03f72dd2524e980ca1bb4e3818f96c9f85146/scripts/install.ps1))) latest
```

Untuk memasang rilis tertentu, ganti `latest` dengan nomor versinya, misalnya `0.2.9`. Sebelum menjalankan perintah Docker Compose berikutnya, masuk ke direktori instalasi dengan `cd songmirror`.

Buka **http://localhost:8888**. Di **Akun**, hubungkan layanan Anda. Pilih **Transfer** untuk satu kali penyalinan, atau **Sinkronisasi** untuk memperbarui daftar sesuai jadwal.

<a id="guided-install"></a>

### Instalasi terpandu

[Render](https://render.com/) · [CapRover](https://caprover.com/) · [Portainer](https://www.portainer.io/) · [Panduan pengguna](guide.id.md#guided-install)

<a id="app-language"></a>

### Bahasa aplikasi

Ubah bahasa di **Pengaturan → Umum → Bahasa**. Pilih **Otomatis (browser)** untuk mengikuti bahasa peramban.

<a id="supported-services"></a>

## Layanan yang didukung

Buka **Akun → Tambah akun** dan cari layanan.

| Layanan | Dukungan sinkronisasi dan transfer |
| --- | --- |
| [Spotify](https://open.spotify.com/), [TIDAL](https://tidal.com/), [Qobuz](https://play.qobuz.com/), [Deezer](https://www.deezer.com/), [Amazon Music](https://music.amazon.com/), [Apple Music](https://music.apple.com/), [YouTube Music](https://music.youtube.com/), [Navidrome](https://www.navidrome.org/), [Subsonic](https://www.subsonic.org/) | Playlist dan lagu favorit |
| [SoundCloud](https://soundcloud.com/), [Anghami](https://play.anghami.com/), [Audiomack](https://audiomack.com/), [Gaana](https://gaana.com/), [JioSaavn](https://www.jiosaavn.com/) | Playlist |
| [Jellyfin](https://jellyfin.org/), [Emby](https://emby.media/), [Plex](https://www.plex.tv/media-server-downloads/), [Mopidy](https://mopidy.com/), [Lyrion Music Server](https://lyrion.org/) | Playlist server |
| [Last.fm](https://www.last.fm/) | Lagu favorit, lagu teratas, serta riwayat pemutaran. Beri izin untuk mengubah lagu favorit. |
| [ListenBrainz](https://listenbrainz.org/) | Playlist dan rekaman favorit. Token pengguna mengaktifkan penulisan. |
| [QQ Music](https://y.qq.com/), [LINE MUSIC](https://music.line.me/), [Pandora](https://www.pandora.com/), [Naver Vibe](https://vibe.naver.com/), [NetEase Cloud Music](https://music.163.com/) | Gunakan tautan playlist publik atau pustaka akun yang sudah masuk sebagai sumber. |

[Menghubungkan setiap layanan](guide.id.md#connecting-each-service) · [panduan adaptor playlist](../music-service-adapters.md)

<a id="features"></a>

## ✨ Fitur

- [Sinkronisasi satu arah, dua arah, dan dari beberapa sumber](guide.id.md#how-it-works)
- [Transfer playlist satu kali](guide.id.md#features) · [Riwayat dan pemulihan](../transfer-history.md)
- [Cadangan metadata daftar putar](guide.id.md#playlist-metadata-backups) · [Transfer album tersimpan](../saved-albums.md) · [Cermin unduhan lokal (Jellyfin)](guide.id.md#local-download-mirror-jellyfin)

[Panduan pengguna](guide.id.md)

<a id="contributing"></a>

## Berkontribusi

Saat melaporkan masalah sinkronisasi, sebutkan layanan musik yang digunakan dan hasil yang Anda harapkan. Anda juga dapat menyumbangkan perbaikan kode, terjemahan, dan perbaikan dokumentasi.

[Lihat isu terbuka](https://github.com/ahnafnafee/songmirror/issues) · [Tambahkan layanan musik](../adding-a-provider.md)

<a id="top-contributors"></a>

### Kontributor teratas

[![Kontributor teratas](https://contrib.rocks/image?repo=ahnafnafee/songmirror&max=8&columns=8)](https://github.com/ahnafnafee/songmirror/graphs/contributors)

[Lihat semua kontributor di GitHub](https://github.com/ahnafnafee/songmirror/graphs/contributors)

<a id="support"></a>

## Dukung SongMirror

Dukungan Anda membantu membiayai pemeliharaan dan pengujian di berbagai layanan musik.

[![Dukung di Ko-fi][kofi-badge]][kofi-link]
[![Jadi sponsor di GitHub][sponsor-badge]][sponsor-link]

[Beri bintang di GitHub][stars-link] · [Kembali ke atas](#readme-top)

<!-- LINK GROUP -->

[docker-start-badge]: https://img.shields.io/badge/Docker-CE4512?logo=docker&logoColor=white&style=for-the-badge
[registry-badge]: https://img.shields.io/badge/GHCR-27221F?logo=github&logoColor=white&style=for-the-badge
[registry-link]: https://github.com/ahnafnafee/songmirror/pkgs/container/songmirror
[kofi-badge]: https://img.shields.io/badge/Ko--fi-8F3B25?logo=ko-fi&logoColor=white&style=for-the-badge
[kofi-link]: https://ko-fi.com/ahnafnafee
[sponsor-badge]: https://img.shields.io/badge/GitHub_Sponsors-27221F?logo=githubsponsors&logoColor=white&style=for-the-badge
[sponsor-link]: https://github.com/sponsors/ahnafnafee
[ci-shield]: https://img.shields.io/github/actions/workflow/status/ahnafnafee/songmirror/ci.yml?branch=main&label=CI&style=flat-square
[ci-link]: https://github.com/ahnafnafee/songmirror/actions/workflows/ci.yml
[license-shield]: https://img.shields.io/badge/license-MIT-CE4512?style=flat-square
[stars-shield]: https://img.shields.io/github/stars/ahnafnafee/songmirror?style=flat-square
[stars-link]: https://github.com/ahnafnafee/songmirror/stargazers
[website-link]: https://songmirror.ahnafnafee.dev/
