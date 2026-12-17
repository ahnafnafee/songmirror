<div align="center"><a name="readme-top"></a>

<img src="../../.github/assets/mark.png" alt="" height="72">

# SongMirror

**플레이리스트를 언제나 동기화하세요.**<br>
직접 운영하는 서버에서 예약 동기화를 실행하거나, 플레이리스트를 한 번 복사하거나, Jellyfin용 로컬 음악 사본을 유지할 수 있습니다. 무료 오픈 소스입니다.

[![Docker로 실행][docker-start-badge]](#quick-start)
[![GHCR][registry-badge]][registry-link]
[![Ko-fi에서 후원하기][kofi-badge]][kofi-link]

[설치 마법사](#guided-install) · [지원 서비스](#supported-services) · [특징](#features) · [스크린샷](#screenshots) · [SongMirror 후원하기](#support) · [웹사이트][website-link]

<!-- LANGUAGE NAVIGATION -->
<p align="center"><a href="../../README.md" lang="en">English</a> · <a href="README.ar.md" lang="ar" dir="rtl">العربية</a> · <a href="README.tr.md" lang="tr">Türkçe</a> · <a href="README.es.md" lang="es">Español</a> · <a href="README.zh.md" lang="zh">简体中文</a> · <a href="README.fr.md" lang="fr">Français</a> · <a href="README.pt.md" lang="pt">Português</a> · <a href="README.de.md" lang="de">Deutsch</a> · <a href="README.ja.md" lang="ja">日本語</a> · <a href="README.hi.md" lang="hi">हिन्दी</a> · <a href="README.bn.md" lang="bn">বাংলা</a> · <a href="README.id.md" lang="id">Bahasa Indonesia</a> · <a href="README.ko.md" lang="ko">한국어</a> · <a href="README.it.md" lang="it">Italiano</a> · <a href="README.vi.md" lang="vi">Tiếng Việt</a></p>
<!-- /LANGUAGE NAVIGATION -->

<a href="#screenshots"><img src="../../.github/assets/songmirror-preview.webp" alt="SongMirror — 대시보드 · 재생목록" width="100%"></a>

[![CI][ci-shield]][ci-link]
[![MIT][license-shield]](../../LICENSE)
[![GitHub에서 별표 누르기][stars-shield]][stars-link]

</div>

<details>
<summary><kbd>목차</kbd></summary>

- [🚀 빠른 시작](#quick-start)
  - [설치 마법사](#guided-install)
  - [앱 언어](#app-language)
- [지원 서비스](#supported-services)
- [✨ 특징](#features)
- [📸 스크린샷](#screenshots)
- [🐳 항상 실행 중: Docker](#always-running-docker)
- [⚙️ 작동 원리](#how-it-works)
  - [매칭](#matching)
  - [다중 소스 병합 동기화](#multi-source-merge-sync)
  - [권위 있는 그룹](#authoritative-groups)
  - [양방향(N방향) 동기화](#bidirectional-n-way-sync)
- [📦 재생목록 메타데이터 백업](#playlist-metadata-backups)
- [💿 로컬 다운로드 미러(Jellyfin)](#local-download-mirror-jellyfin)
- [🔌 각 서비스 연결](#connecting-each-service)
  - [자격증명 갱신](#credential-renewal)
  - [Spotify](#spotify)
  - [TIDAL](#tidal)
  - [Qobuz](#qobuz)
  - [Deezer](#deezer)
  - [Amazon Music](#amazon-music)
  - [Apple Music](#apple-music)
  - [YouTube Music](#youtube-music)
  - [SoundCloud](#soundcloud)
  - [Last.fm](#lastfm)
- [🖥️ 그래픽 인터페이스 CLI 없이](#headless-cli)
- [🛡️ 안전 보호 장치](#safety-rails)
- [🗃️ 캐싱 및 노래 보관](#caching-song-archive)
  - [매핑 해결](#resolve-mappings)
- [🧱 프로젝트 레이아웃](#project-layout)
- [🩺 문제 해결](#troubleshooting)
- [📄 라이센스](#license)

- [SongMirror 후원하기](#support)

</details>

<a id="quick-start"></a>

## 🚀 빠른 시작

가장 빠른 실행 방법은 Docker입니다. Compose는 게시된 이미지를 가져오고 웹 UI를 제공하며 일정에 따라 동기화를 실행합니다.

자동 재시작을 통한 영구 설치의 경우:

**Linux / macOS**

```bash
script=$(curl -fsSL https://raw.githubusercontent.com/ahnafnafee/songmirror/main/scripts/install.sh) && sh -c "$script" sh latest
```

**Windows PowerShell**

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/ahnafnafee/songmirror/main/scripts/install.ps1))) latest
```

특정 버전을 설치하려면 `latest`를 `0.2.9`와 같은 버전 번호로 바꾸세요. 이후 Docker Compose 명령을 실행하기 전에 `cd songmirror`로 설치 디렉터리에 들어가세요.

**http://localhost:8888** 을 열고 **계정**에서 사용하는 서비스를 연결하세요. 한 번 복사하려면 **전송**, 일정에 따라 업데이트하려면 **동기화**를 선택하세요. 각 기능 페이지의 **둘러보기 시작** 버튼으로 조작할 부분을 단계별로 확인할 수 있습니다.

또는 저장소를 복제하지 않고 직접 공개 GHCR 이미지를 사용해 보세요.

```bash
docker run --rm -d --name songmirror -p 127.0.0.1:8888:8080 ghcr.io/ahnafnafee/songmirror:latest
```

그런 다음 `http://localhost:8888`를 열고 브라우저에서 서비스를 연결하세요. Compose 설정을 시작하려면 `.env`가 필요하지 않습니다. 웹 앱에서 입력한 음악 서비스 설정은 `./data`에 저장됩니다.

직접 `docker run` 옵션은 일회용입니다. `docker stop songmirror`는 컨테이너와 해당 구성을 제거합니다. 영구 자격 증명, 캐시 및 다운로드가 포함된 내구성 있는 설치를 위해 Compose를 사용하거나 태그 및 다이제스트 고정을 위해 [컨테이너 이미지 가이드](../docker-image.md)를 참조하세요.

Docker 없이 실행하는 것을 선호하시나요?

```bash
git clone https://github.com/ahnafnafee/songmirror.git
cd songmirror
uv sync
uv run uvicorn songmirror.web:app --host 0.0.0.0 --port 8080   # then open http://127.0.0.1:8080
```

> [`uv`](https://docs.astral.sh/uv/)(Python 3.13+)가 필요합니다. 로컬 다운로드 미러의 경우 `uv tool install spotdl`도 있고 PATH에는 `ffmpeg`가 있습니다.

사용자 이름과 비밀번호를 요구하려면 **설정 → 일반 → 소유자 로그인**에서 **로그인 설정**을 선택하세요. 서버 시작 로그에 있는 일회용 설정 코드를 사용하세요.

<a id="guided-install"></a>

### 설치 마법사

| | |
| --- | --- |
| [Render](https://render.com/deploy?repo=https://github.com/ahnafnafee/songmirror) | 영구 디스크가 포함된 관리형 호스팅입니다. 설치 도구에서 소유자 이름과 비밀번호를 설정하세요. Render는 서버와 저장소 요금을 청구합니다. |
| [CapRover](https://songmirror.ahnafnafee.dev/deploy/caprover.yml) | One-Click Apps → Template에 템플릿을 붙여넣고 소유자 자격 증명을 설정한 뒤 배포 후 HTTPS를 켜세요. |
| [Portainer](https://songmirror.ahnafnafee.dev/deploy/portainer.yml) | Docker Standalone에서 스택을 추가하고 파일을 업로드한 뒤 환경 변수에 소유자 자격 증명과 호스트 주소를 설정하세요. |

<a id="app-language"></a>

### 앱 언어

SongMirror는 영어, 아랍어, 터키어, 스페인어, 중국어 간체, 프랑스어, 포르투갈어, 독일어, 일본어, 힌디어, 벵골어, 인도네시아어, 한국어, 이탈리아어, 베트남어를 지원합니다. 처음 실행할 때 지역별 변형을 포함한 브라우저 언어 기본 설정을 순서대로 확인하고, 처음으로 지원되는 언어를 사용합니다. 지원되는 언어가 없으면 영어를 사용합니다. **설정 → 일반 → 언어**에서 언어를 바꿀 수 있습니다. 선택은 이 브라우저에 저장되며 페이지를 새로고침해도 유지됩니다. **자동 (브라우저)**을 선택하면 다시 브라우저 기본 설정을 따릅니다. 아랍어 화면은 오른쪽에서 왼쪽으로 표시됩니다. 재생 목록, 아티스트와 서비스의 이름, 인증 정보 및 진단 로그는 원래 값을 유지합니다.

> [!NOTE]
> 그래픽 인터페이스 CLI가 없는 웹 앱 + 엔진 1개. 브라우저 UI를 클릭하여 서비스를 연결하고, 동기화를 구축하고, 재생 목록을 전송하거나 `.env` + 크론 스타일로 실행하세요. 둘 다 동일한 동기화 코어를 구동합니다.

<a id="supported-services"></a>

## 지원 서비스

**계정 → 계정 추가**를 열고 서비스를 검색하세요. 서비스를 선택해 설정을 열고 계정 프로필 이름을 지정한 다음 연결 안내를 따르세요.

| 서비스 | 동기화 및 전송 지원 |
| --- | --- |
| [Spotify](https://open.spotify.com/) | 플레이리스트 및 즐겨찾기 |
| [TIDAL](https://tidal.com/) | 플레이리스트 및 즐겨찾기 |
| [Qobuz](https://play.qobuz.com/) | 플레이리스트 및 즐겨찾기 |
| [Deezer](https://www.deezer.com/) | 플레이리스트 및 즐겨찾기 |
| [Amazon Music](https://music.amazon.com/) | 플레이리스트 및 즐겨찾기 |
| [Apple Music](https://music.apple.com/) | 플레이리스트 및 즐겨찾기 |
| [YouTube Music](https://music.youtube.com/) | 플레이리스트 및 즐겨찾기 |
| [SoundCloud](https://soundcloud.com/) | 플레이리스트 |
| [Last.fm](https://www.last.fm/) | 좋아하는 곡, 자주 듣는 곡, 재생 기록. 좋아하는 곡을 변경하려면 계정 인증이 필요합니다. |
| [ListenBrainz](https://listenbrainz.org/) | 플레이리스트 및 좋아하는 녹음. 사용자 토큰이 있으면 수정할 수 있습니다. |
| [Navidrome](https://www.navidrome.org/) / [Subsonic](https://www.subsonic.org/) | 플레이리스트 및 즐겨찾기 |
| [Jellyfin](https://jellyfin.org/) | 서버 플레이리스트. 동기화 또는 전송하려면 사용자 ID를 입력하세요. |
| [Anghami](https://play.anghami.com/), [Audiomack](https://audiomack.com/), [Gaana](https://gaana.com/), [JioSaavn](https://www.jiosaavn.com/) | 로그인한 계정에서 비공개 재생목록을 읽고 만들 수 있습니다. 내가 소유한 재생목록의 곡을 추가하거나 삭제할 수도 있습니다. |
| [Emby](https://emby.media/), [Plex](https://www.plex.tv/media-server-downloads/), [Mopidy](https://mopidy.com/), [Lyrion Music Server](https://lyrion.org/) | 서버가 이미 색인한 음악을 사용해 재생목록을 읽고 편집합니다. Plex 스마트 재생목록은 소스로만 사용할 수 있습니다. Mopidy에는 쓰기 가능한 재생목록 백엔드가, Lyrion에는 설정한 재생목록 폴더가 필요합니다. |
| [QQ Music](https://y.qq.com/), [LINE MUSIC](https://music.line.me/), [Pandora](https://www.pandora.com/), [Naver Vibe](https://vibe.naver.com/) 및 [NetEase Cloud Music](https://music.163.com/) | 공개 재생목록 링크나 로그인한 계정의 보관함을 소스로 사용하세요. 공개 링크는 전송과 여러 소스를 합치는 동기화에서 사용할 수 있습니다. |

LiveOne, MOOV, Yandex Music은 검증이 진행 중입니다. 설정과 테스트 결과는 [재생목록 어댑터 가이드](../music-service-adapters.md)를 참고하세요.

<a id="features"></a>

## ✨ 특징

SongMirror 수동으로 다시 추가하거나 하나씩 복사하거나 라이브러리를 유지하는 유료 클라우드 서비스 없이 재생 목록을 어디서나 동일하게 유지합니다. 크로스 플랫폼, 자체 호스팅 및 오픈 소스입니다.

- 🔁 **추가 전용이 아닌 진정한 미러링** - 추가 및 제거. 진실의 출처(기본적으로 Spotify)를 선택하면 다른 사람들도 이를 따릅니다.
- ⇆ **신뢰할 수 있는 그룹** — 두 개 이상의 서비스(예: Spotify + Apple Music)를 신뢰하고 선택한 다른 모든 서비스는 대상 전용 미러로 유지됩니다.
- ⇄ **양방향 N-way 동기화** — 연결된 서비스의 추가 또는 제거는 제거 가드 뒤에서 에코 없이 다른 모든 서비스에 전파됩니다.
- ⇉ **다중 소스 병합 동기화** — 공개 목록을 저장하거나 따르지 않고 라이브러리 재생 목록과 공개 재생 목록 URL의 중복 제거된 통합을 하나의 대상으로 예약합니다.
- ♥ **좋아요 및 즐겨찾는 트랙** — 7개 음악 제공업체 전체에서 각 서비스에 내장된 좋아요 컬렉션을 대상의 즐겨찾기 또는 새로운 이름의 재생목록에 동기화합니다.
- 🎯 **ISRC에 의한 정확한 일치** — 가능한 경우 정확한 녹화 ID, 대략적인 Unicode 호환 제목/아티스트/길이 대체(추천 아티스트 크레딧의 차이, "- 2015 리마스터" 접미사, 비라틴어 스크립트, 비디오 전용 업로드 — 모두 처리됨). 동기화별 선택 토글 **이 정확한 버전이 없을 때 원곡으로 매칭**(기본값은 꺼짐, CLI에서는 `--match-originals` / `MATCH_ORIGINALS=1`)을 켜면 팬 업로드, 슬로우/스피드업 편집, 커버가 대상에 없을 때 단방향·병합 동기화와, 그룹 동기화에서는 미러(받기만 하는 서비스)에 한해 같은 아티스트의 일반 원곡으로 대체합니다.
- 🎛️ **여러 개의 이름이 지정된 동기화** — 각각 고유한 서비스, 재생 목록, 일정 및 안전 제한이 있는 독립적인 동기화를 원하는 만큼 많이 설정하세요.
- ↪️ **일회성 전송** — 전체 YouTube 동영상 재생목록을 포함하여 서비스 간 또는 같은 서비스의 두 계정 간에 복사합니다. YouTube Music 재생목록이 먼저, 동영상 목록이 다음에 표시됩니다. 대상은 본인이 소유한 목록을 선택하세요. 일시 중지, 재개, 중지와 미일치 곡 검토를 지원합니다. 다시 방문하면 저장된 목록을 즉시 보여 주고 백그라운드에서 갱신합니다.
- **전송 감사 기록** — 완료, 실패, 중지, 중단된 시도를 확인된 수량과 상태 변경 기록으로 검토합니다. 재생목록, 상태, 계정, 서비스 또는 날짜로 필터링하세요. 기록은 앱 데이터 볼륨에 저장되어 컨테이너를 교체해도 유지됩니다. [기록 및 복구](../transfer-history.md).
- **모든 기능 페이지의 가이드** — 빠른 설명과 선택형 둘러보기가 각 조작 부분을 강조합니다. **설정 → 일반 → 기능 가이드 표시**에서 모두 숨길 수 있습니다. 테마, 언어, 가이드 표시, 목록 레이아웃과 정렬은 이 브라우저에 저장되며, 계정 설정과 전송 기록은 영구 앱 데이터 디렉터리에 보관됩니다.
- 🕒 트랙을 추가하거나 트랙 순서를 유지합니다. 기본적으로 대상의 끝에 복사가 빠르고 추가됩니다. 최근 추가된 항목 유지 순서를 켜서 가장 오래된 새 트랙 이후에 트랙을 다시 작성하여 날짜 추가 순서가 소스와 일치하도록 합니다.
- 🔗 **링크에서 전송** - 연결된 서비스의 공개 재생목록 URL을 붙여넣고 바로 복사하세요. 먼저 저장하거나 따라갈 필요가 없습니다.
- 🌐 **팔로우한 재생목록** — 내가 만든 재생목록뿐만 아니라 팔로우하지만 소유하지 않은 재생목록도 동기화하고 전송할 수 있습니다.
- 📦 **예약된 메타데이터 백업** — JSON/XML, 보존 제한 및 가시적인 성공/실패 내역을 포함하여 영구 앱 데이터에서 자체 일정에 따라 계정의 전체 재생 목록 라이브러리를 보관합니다. 일회성 다운로드 및 가져오기 가능 Soundiiz JSON도 계속 사용할 수 있습니다.
- 📻 **Last.fm**: Loved Tracks, Top Tracks(여섯 기간), Recent Scrobbles를 연결된 어떤 서비스로든 내보내고, 계정을 승인하면 다른 서비스의 좋아하는 트랙을 **Last.fm 쪽으로** 되돌립니다. 재생목록 동기화를 지원하지 않으므로 재생목록 대상이 되는 일은 없습니다. ListenBrainz의 좋아하는 녹음과 재생목록, Navidrome/Subsonic의 플레이리스트 및 즐겨찾기, Jellyfin 재생목록도 지원합니다. [설정 안내](../listenbrainz-subsonic.md)와 [Jellyfin](../jellyfin-compatibility.md)을 참고하세요.
- 💿 **로컬 다운로드 미러** — Jellyfin의 `AlbumArtist/Album` 레이아웃에 재생 목록당 하나의 폴더, 표지 및 자동 업데이트 `.m3u8`가 포함된 오프라인 오디오를 유지합니다. 기존 음악 라이브러리를 지정하면 일치하는 트랙이 **원래 품질 그대로** 복사되고(FLAC은 FLAC으로 유지), 내려받기는 빈자리만 채웁니다.
- 🛡️ **안전 보호** — 기본적으로 시뮬레이션, 패스별 추가/제거 한도, 순 손실 보호, 빈 스냅샷 보호, 토큰 만료 시 쓰기 없이 중단.
- 🗃️ **점점 늘어나는 노래 아카이브** — 이제까지 본 모든 트랙은 로컬 SQLite 데이터베이스(이름, 아티스트, 앨범, ISRC, 원시 메타데이터, 처음/마지막으로 본)에 기록됩니다.
- 🧭 **편집 가능한 일치 기록** — 선택적으로 활성화한 **원곡** 곡 일치 항목과 그대로 두면 영원히 일치하지 않는 "일치 없음" 결과를 포함하여 매핑 페이지에서 서비스별로 캐시된 모든 트랙 일치를 검색, 수정 및 삭제합니다.
- 🐳 어디서나 실행됩니다. 브라우저 앱용 `docker compose up -d` 또는 일반 CLI + cron / Task Scheduler 중 하나입니다.

> [!IMPORTANT]
> 웹 포트는 신뢰할 수 있는 네트워크에서 사용하세요. 재생 목록, 연결된 계정 및 동기화 설정을 보호하려면 [소유자 로그인](../profile-auth.md)을 활성화하세요.

<a id="screenshots"></a>

## 스크린샷

<table>
  <tr>
    <td width="50%" valign="top"><strong>대시보드</strong><br><a href="../../.github/assets/dashboard.png"><img src="../../.github/assets/dashboard.png" alt="대시보드" width="680"></a></td>
    <td width="50%" valign="top"><strong>계정</strong><br><a href="../../.github/assets/accounts.png"><img src="../../.github/assets/accounts.png" alt="계정" width="680"></a></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>동기화</strong><br><a href="../../.github/assets/sync-wizard.png"><img src="../../.github/assets/sync-wizard.png" alt="동기화" width="680"></a></td>
    <td width="50%" valign="top"><strong>재생목록</strong><br><a href="../../.github/assets/playlists.png"><img src="../../.github/assets/playlists.png" alt="재생목록" width="680"></a></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>전송</strong><br><a href="../../.github/assets/transfers.png"><img src="../../.github/assets/transfers.png" alt="전송" width="680"></a></td>
    <td width="50%" valign="top"><strong>전송 기록</strong><br><a href="../../.github/assets/transfer-history.png"><img src="../../.github/assets/transfer-history.png" alt="전송 기록" width="680"></a></td>
  </tr>
</table>

<details>
<summary>데모 보기</summary>

<a href="../../.github/assets/songmirror-demo.mp4"><img src="../../.github/assets/songmirror-demo.gif" alt="데모 보기" width="100%"></a>

[1080p로 보기](../../.github/assets/songmirror-demo.mp4)

</details>

<a id="always-running-docker"></a>

## 🐳 항상 실행 중: Docker

Docker 컨테이너는 권장되는 배포입니다. 웹 UI를 제공하고 일정에 따라 동기화를 실행하며 호스트에서 다시 시작됩니다. Compose는 `ghcr.io/ahnafnafee/songmirror:latest`를 가져와 `songmirror`로 실행하고 `./data`에 모든 인증 + 캐시를 유지합니다.

```bash
mkdir -p data downloads
docker compose up -d             # pull the published image + start in the background
# open http://localhost:8888 and connect your services + create syncs in the browser
docker compose logs -f           # watch it work
```

`latest`를 사용하는 설치를 업데이트하려면 `docker compose up -d --pull always`를 실행하세요. 태그, 다이제스트 고정, 직접 가져오기, 확인, 업데이트 및 롤백에 대해서는 [컨테이너 이미지 가이드](../docker-image.md)를 참조하세요.

시작하려면 `.env`이 필요하지 않습니다. 모든 것이 브라우저에서 구성되고 `./data`에 저장됩니다. OAuth, 파트너 토큰 및 API-키 설정은 모두 계정 페이지에 있습니다. 각 마법사는 서비스별 전제 조건과 정확한 콜백 URI를 설명합니다. 그런 다음 동기화 페이지에서 동기화를 구축하세요.

다른 컴퓨터에서 SongMirror을 열면 `http://<server>:8888`에서 작동합니다. 기본 Spotify 연결은 붙여넣은 `sp_dc` 웹 세션을 사용하므로 개발자 앱이나 콜백 URL이 필요하지 않습니다. 의도적으로 Docker 뒤의 기존 개발자 앱 OAuth 대체 또는 역방향 프록시를 사용하는 경우 `.env`에서 브라우저에 표시되는 기본 URL을 설정하세요. Compose는 이제 기본적으로 localhost에서만 수신합니다. 신뢰할 수 있는 LAN에서 접근하려면 `.env`에 `SONGMIRROR_BIND_ADDRESS=0.0.0.0`을 설정하세요.

```dotenv
SPOTIFY_AUTH_MODE=oauth
SPOTIFY_CLIENT_ID=your-client-id
SPOTIFY_CLIENT_SECRET=your-client-secret
SONGMIRROR_PUBLIC_URL=https://music.example.com
```

그러면 SongMirror이 `https://music.example.com/oauth/spotify/callback`를 광고합니다. Spotify 앱 대시보드에 정확한 URI를 등록하고 `docker compose up -d --force-recreate`를 사용하여 컨테이너를 다시 만듭니다. 역방향 프록시 기본 경로도 지원됩니다(예: `https://example.com/songmirror`). 모든 비루프백 리디렉션의 경우 [Spotify에는 HTTPS이 필요합니다.](https://developer.spotify.com/documentation/web-api/concepts/redirect_uri) 일반 HTTP은 `127.0.0.1`와 같은 리터럴 루프백 주소에만 허용되며 LAN IP 또는 `localhost`에는 허용되지 않습니다.

| | |
| --- | --- |
| 이미지 | `ghcr.io/ahnafnafee/songmirror:latest`는 AMD64 및 ARM64을 지원합니다. 각 빌드는 커밋별 `sha-...` 태그와 함께 게시됩니다. `v1.2.3`와 같은 Git 태그는 `1.2.3`, `1.2` 및 `1`를 추가로 게시합니다. 불변 다이제스트를 고정하려면 [컨테이너 이미지 가이드](../docker-image.md)를 사용하세요. |
| 포트 | UI는 호스트 8888에 게시됩니다(`docker-compose.yml`의 `8888:8080` 매핑, 충돌하는 경우 호스트 측 변경). 이 HTTP 포트를 외부에 공개하지 마세요. 원격 접속에는 HTTPS 리버스 프록시를 사용하세요. |
| 지속성 | `./data`에는 `playlist_backups/` 아래에 자격 증명, 토큰, 캐시, 노래 아카이브 및 예약된 재생 목록 스냅샷이 보관되어 있습니다. 재구축 시 설정과 아카이브를 유지하려면 백업하세요. |
| 다운로드 | `DOWNLOAD_DIR`(`.env` 또는 쉘에서)를 호스트 음악 디렉토리(예: `F:\Torrent\Music`)로 설정합니다. compose는 이를 `/music`에 바인드 마운트합니다. Docker에서 `JELLYFIN_URL`를 `http://host.docker.internal:8096`로 설정하세요. |
| 만료된 세션 | 갱신 가능한 세션은 다음 예약 또는 수동 전달에서 복구됩니다. TIDAL 웹 플레이어 세션은 캡처된 새로 고침 토큰에서 갱신됩니다. Qobuz 및 Apple Music 토큰은 거부되면 다시 붙여넣어야 합니다. 다시 시작할 필요가 없습니다. |

<a id="how-it-works"></a>

## ⚙️ 작동 원리

소스에 존재하는 선택된 각 재생 목록 이름에 대한 모든 패스:

1. 소스 재생목록(트랙, ISRC, 추가 날짜)의 스냅샷을 찍습니다.
2. 해당 서비스의 계정 승인 재생 목록 API을 통해 선택되고 연결된 모든 대상에서 동일한 이름의 재생 목록을 동시에 조정합니다.
3. 누락된 트랙이 해결되고(캐시된 링크 → ISRC → 점수가 매겨진 검색) 가장 오래된 것부터 추가됩니다. 소스에서 사라진 트랙은 가드 뒤에서 제거됩니다.
4. 선택적으로 [spotDL](https://github.com/spotDL/spotify-downloader)는 재생목록별로 로컬 오디오 폴더를 동기화합니다.

기본 진실 소스는 Spotify이지만 단방향 모드는 공급자에 구애받지 않습니다. 대신 연결된 모든 재생 목록 피어가 소스가 될 수 있습니다.

<a id="matching"></a>

### 매칭

교차 서비스 도구가 사용하는 것과 동일한 계층 구조([TuneLink](https://tommcfarlin.com/case-study-tunelink-matching-music-ai/), MusicBrainz): 정확한 식별자 → 검색 → 퍼지 점수.

1. 캐시된 링크 — 소스 트랙이 대상의 카탈로그 ID/비디오 ID와 일치하면 해당 링크가 저장되고 재사용됩니다(제목 드리프트에 영향을 받지 않음).
2. ISRC — 서비스가 노출하는 정확한 녹음 ID입니다.
3. 점수가 매겨진 검색 — [RapidFuzz](https://rapidfuzz.com/) `token_set_ratio` + Jaro-Winkler, 원시 및 로마자 표기([anyascii](https://github.com/anyascii/anyascii)) 제목과 아티스트에 대해 기간별로 고정됩니다. 하드코딩 없이 다음을 처리합니다.
   - 다중 아티스트 크레딧 — 한 서비스에는 모든 기능이 나열되고, 다른 서비스에는 기본 기능이 나열됩니다(`Arijit Singh, Ved Sharma, …` ← `Arijit Singh`).
   - 제목 장식 — `(feat. …)`, `- 2015 Remaster`, `(From "…")`, 추가 "공식 뮤직 비디오" 접미사.
   - 음역 — 키릴 문자/벵골어/그리스어/아랍어(`Камин` ← `Kamin`, `নেশার বোঝা` ← `Neshar Bojha`).
   - 동영상 전용 트랙 — YouTube 검색은 YT에 업로드로만 게시되는 인디/OST 트랙에 대해 `videos` 필터로 대체됩니다.

기간 앵커는 느슨한 제목 일치를 잠금 해제하므로 길이가 일치하지 않는 경우 다른 버전(`Runaway - Piano Version`) 또는 잘못된 아티스트 표지는 허용되지 않습니다. 확실한 일치가 없는 트랙은 보고되고 건너뜁니다.

<a id="multi-source-merge-sync"></a>

### 다중 소스 병합 동기화

소스 병합 작업은 하나 이상의 명시적 재생 목록을 선택한 하나의 대상으로 결합합니다. 각 소스는 연결된 계정의 라이브러리 또는 붙여넣은 공개 공급자 URL에서 가져올 수 있습니다. 후자는 공급자 및 재생 목록 ID로 한 번 확인되므로 재생 목록을 저장하거나 따를 필요가 없으며 예약된 실행은 임의 URL을 재생하지 않습니다.

- 하나의 멤버십 조합 — 대상이 조정되기 전에 모든 구성 요소를 읽습니다. 공유 ISRC는 하나의 녹음입니다. ISRC이 없으면 정확한/보수적인 제목, 아티스트, 버전 및 기간 증거가 중복되지 않습니다.
- 결정적 순서 — 소스 설명자 우선순위가 먼저이고 그 다음에는 각 소스 재생 목록에서 반환된 순서입니다. 첫 번째 항목은 대상 위치와 표시 메타데이터를 소유합니다. 이후 복사본은 누락된 ID 메타데이터만 보강합니다.
- Union-safe 제거: 대상 트랙은 전체 패스에서 모든 구성 소스에 해당 트랙이 없음을 확인한 경우에만 제거할 수 있습니다. 실패했거나, 잘렸거나, 형식이 잘못되었거나, 사용할 수 없거나 알 수 없을 정도로 비어 있는 소스는 해당 패스에 대한 모든 제거를 비활성화하는 반면, 읽을 수 있는 소스에서 안전한 추가는 계속될 수 있습니다. 그래도 원래 소스 중 하나가 더 이상 제공하지 않는 곡은 남겨 둡니다. 카탈로그에서 내려간 것은 삭제가 아니기 때문입니다.
- 기본적으로 추가 전용 — 모든 대상 전용 트랙을 유지하려면 모든 소스에 없는 트랙 제거를 꺼진 상태로 둡니다. 이 기능을 켜면 전체 읽기 가드가 통과한 후 일반적인 패스별 제거 캡이 선택됩니다.

병합 작업은 현재 하나의 공급자 재생 목록을 대상으로 합니다. 별도의 로컬 다운로드/Jellyfin 미러는 집계 작업에 사용할 수 없습니다.

<a id="authoritative-groups"></a>

### 권위 있는 그룹

두 개 이상의 서비스에서 동일한 논리적 재생 목록을 적극적으로 선별하지만 선택된 다른 모든 서비스가 이를 따르도록 하려는 경우 신뢰할 수 있는 그룹을 사용합니다. 일반적인 설정은 권한으로 Spotify + Apple Music, 미러로 TIDAL, Qobuz, Deezer, Amazon Music 및 YouTube Music을 사용하는 것입니다.

- 멤버십은 기관에서만 제공됩니다. Spotify 또는 Apple Music에 추가된 트랙은 다른 기관과 모든 미러에 전파됩니다. 미러에만 추가된 트랙은 드리프트입니다. 그것은 결코 당국으로 다시 수입되지 않습니다.
- 단일 주문 권한 - 재생 목록 이름과 추가 순서를 제공하는 권한을 선택합니다. 다른 당국은 여전히 ​​회원 변경에 기여하고 있습니다.
- 확인된 제거는 어느 기관에서나 전파됩니다. 부재는 두 번의 연속적인 전체 읽기에 나타나야 항목을 삭제할 수 있습니다. 동시에 권위 측 추가가 제거보다 승리합니다.
- 미러는 투표를 하지 않습니다. 미러에서 트랙을 삭제하면 해당 미러가 복구됩니다. Spotify 또는 Apple Music의 트랙은 삭제되지 않습니다.
- 안전한 첫 번째 통과 - 모든 권한 세트에는 자체 기준이 있습니다. 첫 번째 성공적인 패스에서는 누락된 트랙이 추가될 수 있지만 이후 패스에서 기준선이 안정적이라는 것이 입증될 때까지 모든 제거가 유지됩니다.
- 실패 시 폐쇄 - 권한이 연결 해제되었거나 읽을 수 없거나 해당 재생 목록을 열거나 생성할 수 없는 경우 자동으로 더 적은 권한으로 돌아가는 대신 해당 논리 재생 목록을 건너뜁니다.

삭제는 명시적으로 활성화해야 하며 삭제 건수에도 상한이 적용됩니다. 미러의 불필요한 곡을 삭제해 기준 소스의 곡 목록과 맞추려면 작업에서 **곡 삭제 동기화**를 켜거나, 그래픽 인터페이스 없이 실행할 때 `MAX_REMOVALS`를 설정하세요.

<a id="bidirectional-n-way-sync"></a>

### 양방향(N방향) 동기화

기본적으로 하나의 공급자가 진실의 소스이며 편집 흐름은 단방향입니다. N-way 모드에서는 선택된 모든 제공자가 피어입니다. 어느 하나에서 트랙을 추가하거나 제거하면 변경 사항이 다른 제공자에게 전파됩니다.

이름이 다른 재생목록을 동기화하려면 **재생목록 → 페어링**에서 **양방향(N 방향)** 페어링을 저장하고 양방향 작업에 두 계정을 모두 포함하세요. 재생목록 이름으로 작업을 필터링할 때는 페어링 이름이나 페어링에 포함된 재생목록 중 하나의 이름을 입력하세요. SongMirror는 재생목록을 만든 뒤 ID를 저장하므로 이름을 바꿔도 페어링이 유지됩니다. 단방향 페어링은 소스가 같은 단방향 작업에서만 실행됩니다.

양방향 동기화는 상태 비저장이 불가능하므로 각 논리 재생 목록의 정식 멤버십은 모든 정리 패스 후에 스냅샷이 생성됩니다. 각 패스는 모든 공급자를 해당 스냅샷과 비교하고, 변경 사항을 통합하고, 모든 사람을 결과에 맞게 조정합니다.

- 에코 없음 — 전파된 추가는 스냅샷의 일부가 되므로 다시 되돌아오지 않습니다.
- 충돌 시 추가 승리 - 노래를 잃는 것은 추가 노래를 유지하는 것보다 더 나쁩니다.
- 읽기 축소 보호 — 공급자가 갑자기 기준보다 훨씬 적은 수의 트랙을 읽는 경우(일시적인 API 딸꾹질) 해당 패스를 건너뛰므로 잘못된 읽기 하나가 연속적으로 대량 삭제될 수 없습니다.
- 단방향과 동일한 보호 장치(패스당 `MAX_ADDS` / `MAX_REMOVALS` 한도 및 순 손실 보호가 모든 쓰기 측면에서 유지됩니다.)
- **삭제는 직접 활성화해야 합니다**: `MAX_REMOVALS`의 기본값은 0입니다. 한 서비스에서 삭제한 곡은 다른 서비스에 보관되며 변경 내용은 로그에만 기록됩니다. 삭제를 다른 서비스에 반영하려면 상한을 설정하거나 화면의 **삭제 동기화**를 켜세요. 삭제는 연속된 두 번의 완전한 읽기로 확인된 후에만 반영됩니다.
- **카탈로그에서 내려간 곡은 삭제가 아닙니다**: 삭제를 반영하기 전에 SongMirror는 서비스가 여전히 그 곡을 제공하는지 확인합니다. 서비스 카탈로그에서 빠져서(예: 라이선스 문제) 사라진 곡은 다른 서비스에 그대로 남으며, SongMirror는 그 서비스에 곡을 다시 추가하려고 하지 않습니다.
- **반대 방향 동기화 두 개 대신 하나로**: 서로에게 복사하는 단방향 동기화 두 개는 삭제한 곡을 모두 되돌립니다. 동기화 마법사는 이런 조합을 경고하고 대신 양방향 동기화 하나를 제안합니다.

> 항상 시뮬레이션이 먼저입니다. `--execute` 없이 실행하고(또는 UI에서 미리보기 사용) 계획을 읽어보세요. 모든 제안된 추가/제거가 작성되기 전에 모든 공급자에 대해 인쇄됩니다.

<a id="liked-and-favorite-tracks"></a>

### 좋아요 및 즐겨찾는 트랙

동기화의 재생 목록 단계에서 소스 서비스에 내장된 좋아요 컬렉션을 선택하세요. SongMirror 그런 다음 선택한 모든 대상의 위치를 ​​묻습니다. 해당 서비스의 좋아요/즐겨찾기 컬렉션으로 직접 이동하거나 제안된 이름을 편집할 수 있는 새 재생 목록으로 이동합니다. 새로운 선택 항목은 좋아요 전용입니다. 또한 모든 일반 재생목록을 동기화하거나 개별 재생목록을 선택하여 두 가지를 모두 포함하도록 설정하세요.

이 기능은 Spotify 좋아요 노래, TIDAL/Qobuz/Deezer 즐겨찾는 트랙, Amazon Music 내가 좋아하는 노래, Apple Music 좋아하는 노래, YouTube Music 좋아요 음악에 적용됩니다. 동일한 단방향, 권한 있는 그룹 및 N방향 조정 경로와 안전 한도가 적용됩니다. 일반 재생 목록과 마찬가지로 **곡 삭제 동기화**를 켜기 전까지 삭제는 기본적으로 꺼져 있습니다.

TIDAL의 로그인된 웹 플레이어 권한은 `r_usr` 및 `w_usr`을 전달할 때 일반 재생 목록과 기본 즐겨찾기 트랙을 모두 처리합니다. 전체 로그인 토큰 응답을 캡처하면 SongMirror 새로 고침 토큰과 단기 Bearer 토큰이 제공되므로 세션이 자동으로 갱신될 수 있습니다.

이러한 통합 중 일부는 공급자의 자사 웹 인터페이스를 사용하며 예고 없이 변경될 수 있습니다. [타당성 평가](../design/2026-09-01-liked-tracks-sync-feasibility.md)는 API 및 각 공급자의 배포 제약 조건을 기록합니다.

<a id="playlist-metadata-backups"></a>

## 📦 재생목록 메타데이터 백업

백업에는 두 번째 공급자나 동기화 작업이 필요하지 않습니다.

- 설정 → 재생목록 백업에서 상단의 백업 추가를 이용하여 연결된 계정을 추가하세요. JSON 또는 XML을 선택한 다음 매일 또는 매주 등 빈도를 선택하세요. 사용자 정의 간격은 숫자와 단위를 사용합니다. Keep 백업은 보존 사전 설정, 사용자 정의 개수 또는 모든 백업을 제공합니다.
- 백업의 기본값은 `data/playlist_backups/<account-profile-id>/`(또는 Docker의 `/data/playlist_backups/<account-profile-id>/`)입니다. 내장된 폴더 선택기에서 백업 폴더를 클릭하거나 수동으로 경로 입력을 선택합니다. 사용자 정의 폴더에는 여전히 각 계정에 대해 별도의 하위 폴더가 있습니다. 기본 백업 폴더 사용은 기본값을 복원합니다. 위치를 변경하면 향후 백업에 영향을 미칩니다. 오래된 파일은 그대로 유지됩니다. 보존 및 최신 다운로드는 선택한 위치에 적용됩니다. 일정을 제거해도 저장된 파일은 삭제되지 않습니다.
- 설정 → 다운로드 & Jellyfin → 다운로드 폴더는 동일한 내장 선택기와 수동 항목을 사용합니다. Jellyfin 라이브러리에 액세스할 수 있는 폴더를 선택하세요. 다운로드는 동기화 탭에서 선택한 각 동기화 일정을 따릅니다. 선택기는 내부적으로 Docker 매핑(`/music`)을 유지하면서 구성된 호스트 경로(예: `F:\Torrent\Music`)를 표시합니다. 기존 다운로드 마운트는 변경되지 않습니다. 추가 호스트 폴더는 먼저 Docker 바인드 마운트로 공유되어야 합니다. 마운트 해제된 폴더를 선택하면 오류가 표시되고 현재 설정은 변경되지 않은 상태로 유지됩니다.

- 동일한 설정 카드에는 다음 실행, 저장된 스냅샷 수, 마지막으로 성공한 파일 및 수, 가장 최근의 실패가 표시됩니다. 지금 백업은 안전한 주문형 실행을 대기열에 추가합니다. 최신 다운로드는 최신 지속형 스냅샷을 검색합니다.
- 재생 목록 페이지에서 서비스 카드 내보내기를 사용하여 해당 서비스의 모든 재생 목록을 하나의 버전 JSON 또는 XML 파일로 다운로드합니다.
- 해당 재생 목록만 내보내려면 재생 목록을 엽니다. Soundiiz 옵션은 [Soundiiz의 문서화됨 JSON 가져오기 모양](https://soundiiz.com/data/fileExamples/playlistExport.json) 뒤에 있으므로 다운로드한 트랙 목록은 Soundiiz의 재생 목록 가져오기 → 파일에서 흐름을 통해 업로드할 수 있습니다.
- SongMirror JSON/XML는 재생목록 순서와 이름, 제공자 트랙/발생 ID, 사용 가능한 ISRC, 아티스트, 앨범, 앨범 트랙 위치, 기간, 추가된 날짜, 아트워크 링크, 사용할 수 없는 항목 마커를 보존합니다. ID가 없는 카탈로그 고스트는 사라지지 않고 백업에 남아 있습니다. 파일에는 쿠키, 토큰, 요청 헤더, 미리 보기 또는 스트리밍 파일 URL이 포함되어 있지 않습니다.

수동 내보내기는 브라우저를 통해 UI를 실행하는 장치로 다운로드됩니다. 예약된 내보내기는 기존 애플리케이션 데이터 볼륨을 사용하므로 두 번째 호스트 경로나 컨테이너 마운트가 필요하지 않습니다. 백업은 공급자 클라이언트에 동시에 액세스하는 대신 동기화 및 전송 뒤의 대기열을 읽습니다. `schema_version` 필드를 사용하면 향후 릴리스에서 이전 스냅샷을 모호하게 만들지 않고 무손실 형식을 발전시킬 수 있습니다.

<a id="built-in-folder-picker"></a>

### 내장 폴더 선택기

폴더 필드를 클릭하거나 찾아보기...를 클릭하여 내장된 선택기를 엽니다. 위치, 클릭 가능한 이동 경로, 뒤로, 앞으로 및 한 폴더 위로 이동을 사용하세요. 폴더를 클릭하여 선택하세요. 두 번 클릭하거나 Enter 키를 누르거나 화살표를 사용하여 엽니다. 검색은 현재 폴더를 필터링합니다. 폴더 경로를 입력하면 전체 주소가 허용됩니다. 폴더를 선택하면 초안이 업데이트됩니다. 적용하려면 설정이나 일정을 저장하세요. 취소하면 초안이 변경되지 않습니다. 데스크탑 도우미나 추가 프로세스가 필요하지 않습니다.

새 폴더는 현재 열려 있는 위치에 명명된 하위 폴더를 생성한 다음 엽니다. 기존 항목은 덮어쓰지 않습니다. 이름 입력을 취소하면 아무 것도 생성되지 않습니다. 생성 후 선택기를 취소하면 새 폴더가 디스크에 남게 됩니다. 저장된 백업 또는 다운로드 위치는 선택하고 저장한 후에만 변경됩니다. Docker에서 선택기는 공유되는 경로를 설명하고 사용 가능한 경우 컨테이너 경로와 구성된 컴퓨터 경로를 모두 표시합니다.

<a id="local-download-mirror-jellyfin"></a>

## 💿 로컬 다운로드 미러(Jellyfin)

[spotDL](https://github.com/spotDL/spotify-downloader)로 동기화한 재생목록마다 별도 폴더에 오디오를 저장해 오프라인으로 들을 수 있습니다. Jellyfin에서 곡과 재생목록을 보려면 다운로드 폴더를 Jellyfin 음악 라이브러리 경로로 지정하세요.

```text
<DOWNLOAD_DIR>/
  <Playlist>/
    <Playlist>.m3u8          # auto-(re)generated; Jellyfin imports it as a playlist
    cover.jpg                # the source playlist cover, highest resolution
    <AlbumArtist>/
      <Album>/
        Artists - Title.mp3  # tagged + cover art embedded
```

`DOWNLOAD_DIR`를 설정하고 spotDL + ffmpeg를 설치하여 활성화하세요.

```bash
uv tool install spotdl       # isolated CLI; or: pipx install spotdl
# ffmpeg required: winget install ffmpeg   (or: spotdl --download-ffmpeg)
```

- **증분 업데이트** — 처음에 모든 곡을 다운로드한 뒤에는 새 곡을 받고 실패한 다운로드를 다시 시도합니다. 중단된 작업은 미리 확보한 폴더에서 이어집니다. 파일을 삭제하려면 원본 서비스의 공식 API를 통해 재생목록 버전이 그대로이고 모든 곡을 읽었는지 확인해야 합니다. 다른 서비스나 쿠키만 사용하는 방식으로는 아직 이를 확인할 수 없습니다. 확인 후에도 삭제에 실패하면 다시 시도할 수 있도록 파일과 매핑을 보관합니다. 원본에서 곡이 사라졌고 현재 어떤 곡도 해당 파일을 사용하지 않는다고 확인되는 동안에는 M3U8에서 파일을 제외할 수 있습니다. 어떤 재생목록에 속하는지 불분명한 기존 폴더는 따로 유지합니다. LOCAL_MIRROR_VERBOSE 옵션은 삭제되었습니다. 로그에는 진행 상황과 오류를 표시하며 다운로더의 원본 출력은 표시하지 않습니다.
- **`.m3u8` 순서** — Spotify에서는 기본적으로 최근에 추가한 곡부터 표시합니다. 순서를 뒤집으려면 `LOCAL_MIRROR_ORDER=oldest`를 설정하세요. 다른 재생목록은 원본의 순서와 중복 항목을 유지합니다. 현재 원본에 있는 곡만 포함하며, 재생목록에서 빠진 곡의 오디오는 디스크에 남습니다. `uv run main.py --refresh-local`로 M3U8과 별도 표지 파일을 다시 만듭니다. 기존 오디오, 태그, 내장 표지는 그대로 유지됩니다. 다시 만들기 작업은 미러가 관리하는 Spotify 파일의 수정 시각을, 열린 파일을 검증하고 갱신된 소유 정보를 저장할 수 있을 때만 바꿉니다. SongMirror는 검증된 열린 파일을 통해서만 파일 시각을 바꾸며, 네이티브 Windows에서도 마찬가지이고 경로를 따라가서 바꾸는 일은 없습니다. 플랫폼이 열린 파일의 시각을 설정할 수 없으면 다시 만들기 작업은 로그에 메모를 남기고 기존 시각을 그대로 둡니다. 다운로드나 라이브러리 복사로 새로 가져온 오디오 중 원본 날짜를 적용하고 검증할 수 없는 것은 게시하지 않고 재시도 대기 상태로 남깁니다.
- Jellyfin의 재생 목록 커버 — Jellyfin는 m3u 옆의 커버 파일을 무시하므로 `JELLYFIN_URL` + `JELLYFIN_API_KEY`를 설정하고 각 패스는 Jellyfin API를 통해 실제 재생 목록 커버를 업로드합니다.
- **Jellyfin 재생목록 동기화**: 이 `.m3u8` 파일에서 가져온 Jellyfin 재생목록은 동기화에서 읽기 전용이므로, 같은 이름을 대상으로 하는 동기화는 그 재생목록을 건너뜁니다. 다른 재생목록을 Jellyfin 자체로 동기화하려면 [Jellyfin](../jellyfin-compatibility.md)을 참고하세요.
- **원본 선택** — 동기화 원본으로 선택한 서비스에서 재생목록을 읽습니다. Spotify 재생목록은 카탈로그 URL로 다운로드합니다. Last.fm을 비롯한 다른 서비스에서는 아티스트와 곡명으로 검색합니다. 두 길이를 모두 알 수 있을 때 요청한 길이와 15초 넘게 차이 나는 파일은 사용하지 않습니다. 기존 파일은 디스크에 남고 해당 곡은 재시도 대기 상태로 유지됩니다.
- **내 라이브러리 우선(진짜 FLAC)**: `LOCAL_LIBRARY_DIR`을 기존 음악 트리로 지정하면 거기서 찾은 트랙이 **원래 형식 그대로 재생목록 폴더로 복사**되므로 FLAC은 FLAC으로 남습니다. 로컬에 일치하는 것이 없는 트랙만 spotDL로 넘어갑니다. 대조는 ISRC 태그를 먼저 보고 그다음 곡명과 아티스트를 보며, 동기화 엔진과 같은 규칙을 씁니다. SongMirror는 라이브러리의 오디오를 먼저 비공개 준비 영역으로 복사합니다. 태그와 내장 표지 중 빠진 것을 채우고 Spotify에서 추가된 시각을 적용한 뒤 복사본을 게시합니다. 라이브러리 원본 파일에 직접 링크하거나 원본을 고치지 않습니다. 비워 두면 꺼집니다.
- 오디오 품질 — 소스는 YouTube이므로 YT Music Premium 쿠키가 없으면 최대치는 ~128~160kbps입니다. `LOCAL_MIRROR_FORMAT=opus`는 mp3 재인코딩 없이 YouTube의 기본 스트림을 유지합니다. Premium 쿠키(`LOCAL_MIRROR_COOKIE_FILE`)는 256kbps AAC를 잠금 해제합니다. `flac`를 선택하면 출력 컨테이너가 변경되지만 손실이 있는 소스를 무손실 오디오로 바꿀 수는 없습니다. 진짜 무손실 음원이 필요하면 `LOCAL_LIBRARY_DIR`을 사용하세요.

**업그레이드와 롤백.** 쓰기 작업을 하는 프로세스를 멈추고 다운로드 루트와 그에 맞는 DOWNLOAD_STATE_FILE을 함께 백업하세요. 업그레이드 후에는 일반 실행을 한 번 해서 관리 중인 폴더와 내보내기를 확인하세요. 다시 만들기만으로는 연결 정보가 없는 기존 폴더에 새 내보내기가 생기지 않습니다. 저장소를 옮길 때는 보이는 경로를 그대로 유지하거나, 별도의 루트와 상태 파일로 새로 시작하고 기존 미디어와 상태는 함께 두세요. 디스크에 이미 있는 파일이 곡과 일치한다고 해서 그 파일을 삭제할 권한이 생기지는 않습니다. 롤백하려면 업그레이드 전에 함께 만든 백업을 원래 경로에 복원하거나, 별도의 빈 루트와 상태 파일로 이전 버전을 실행하세요.

**안전을 위해 보관하는 파일.** 파일이 저장된 소유 기록과 더 이상 일치하지 않으면 SongMirror는 오디오와 대기 중인 삭제를 모두 보관합니다. 소유를 확인할 수 없어 건너뛴 삭제는 로컬 로그에 기록됩니다. 파일이 이동되거나 교체되었는지, 저장소가 파일 시각을 바꾸는지 확인하세요. 로컬 미러의 SMB/CIFS 호환성은 지원 대상으로 인정되지 않았습니다. 테스트한 QNAP 공유 폴더에서는 오디오 바이트와 파일 식별 정보가 그대로인데도 쓰기에 성공한 뒤 파일 시각이 바뀌었습니다. 이 경우 Spotify에서 가져온 파일의 과거 시각이 지워지고 오래된 오디오가 디스크에 남을 수 있습니다.

**로컬 게시.** SongMirror는 새 오디오를 미디어로 인식되지 않는 임시 파일 이름으로 쓴 뒤, 완성된 파일을 기존 경로를 덮어쓰지 않고 게시합니다. 지원 대상으로 인정된 POSIX 경로에서는 대상 파일 시스템이 하드 링크를 지원해야 합니다. 네이티브 Windows에서는 같은 볼륨 안에서 덮어쓰지 않는 이름 바꾸기를 사용합니다. 이 작업을 사용할 수 없으면 기존 파일과 상태를 유지하며, 다운로드나 라이브러리 복사는 다시 시도할 수 있는 상태로 남습니다. 지금까지 직접 복사를 허용하던 파일 시스템은 이제 지원되는 로컬 볼륨이 필요할 수 있습니다. 기존 볼륨에서 안전하게 게시할 수 없다면 자체 상태 파일을 둔 새 다운로드 루트를 사용하세요. 롤백할 수 있도록 기존 미디어와 상태는 함께 보관하세요.

복사가 중단되면 미디어로 인식되지 않는 임시 파일이 남을 수 있습니다. 중단 직전에 게시된 완전한 파일은 재시도할 때 검증한 뒤 다시 사용할 수 있으며, 이로 인해 삭제 권한이 생기지는 않습니다. 미완료로 표시된 기존 파일은 계속 내보내기에서 제외되며 복구된 오디오 옆에 남을 수 있습니다.

SongMirror는 스트리밍 카탈로그에서 FLAC을 추출하는 일을 자동화하지 않습니다. 새 음원은 먼저 `docs/monochrome-flac-assessment.md`의 기준을 충족해야 합니다. 공급자가 공개하고 버전이 관리되는 내려받기 또는 내보내기 지점, 사용자 단위 승인, 영구 복제에 대한 명시적 권리, 지역과 만료 및 오프라인 사용에 관한 문서화된 규정, 그리고 DRM이나 접근 제어를 우회하지 않는 것입니다. 로컬 미러는 본인 소유이거나 복제 권한이 있는 콘텐츠에만 사용하세요.

<a id="connecting-each-service"></a>

## 🔌 각 서비스 연결

웹 앱의 계정 페이지는 각 서비스를 안내하고 붙여넣을 정확한 값을 보여줍니다. 어떠한 것도 제3자를 통해 프록시되지 않습니다.

<a id="credential-renewal"></a>

### 자격증명 갱신

SongMirror 별도의 토큰 새로 고침 타이머를 사용하지 않고 적시에 자격 증명을 새로 고칩니다. 모든 수동 또는 예약된 동기화 단계는 사용하는 커넥터의 유효성을 검사하고 첫 번째 요청 전(또는 인증 거부 후 한 번) 지원되는 액세스 토큰을 갱신합니다. 패스 사이에 단기 액세스 토큰이 만료되는 것은 일반적인 현상입니다. 지속 가능한 새로 고침 토큰이나 갱신 쿠키가 중요합니다. 계정 페이지는 포커스를 로드하거나 다시 얻을 때 상태의 유효성을 검사하지만 이는 백그라운드 세션 유지 관리가 아닙니다. 활성화된 동기화 일정은 다음과 같습니다.

| 서비스 | 갱신 행동 |
| --- | --- |
| Spotify | 기본 연결은 요청 시 저장된 `sp_dc` 쿠키에서 웹 플레이어 액세스 토큰을 생성하고 `401` 후에 새 토큰으로 재시도합니다. 기본 로그인 세션은 여전히 ​​취소될 수 있습니다. 기존 개발자 앱 OAuth은 기존 설치에 대해 계속 지원됩니다. |
| TIDAL | 가져온 웹 플레이어 액세스 토큰은 로그인 응답의 새로 고침 토큰을 사용하여 `auth.tidal.com`를 통해 자동으로 갱신됩니다. SongMirror는 응답이 생략될 때 기존 새로 고침 토큰을 유지하고 TIDAL가 토큰을 반환할 때 회전된 토큰을 유지합니다. 로그아웃하거나 취소하려면 여전히 새로운 캡처가 필요합니다. |
| Qobuz | 붙여넣은 `X-User-Auth-Token`는 Qobuz가 거부할 때까지 사용되며, 이후에는 다시 캡처해야 합니다. |
| Deezer | 수명이 짧은 파이프 JWT는 사용 전과 `401/403` 후에 저장된 `refresh-token`에서 자동으로 갱신됩니다. 순환된 갱신 상태가 지속됩니다. |
| Amazon Music | 웹 액세스 토큰은 캡처된 브라우저 사용자 에이전트, 리퍼러 및 허용 목록에 있는 쿠키를 사용하여 `/pandaToken`를 통해 갱신됩니다. 현재 `POST config.json?skipToken=false` 흐름은 필요한 경우 장치 컨텍스트를 부트스트랩하고 회전된 쿠키는 유지됩니다. 로그아웃, 보안 변경 또는 서버 측 취소에는 여전히 새로운 캡처가 필요합니다. |
| Apple Music | 붙여넣은 Bearer 및 Media-User-Token는 SongMirror로 갱신할 수 없으며 거부 후 다시 캡처해야 합니다. |
| YouTube Music | Data API OAuth 만료 후 60초 이내에 자동으로 새로고침됩니다. 브라우저 모드는 동기화 대상이 구축될 때마다 Google의 쿠키 순환을 시도합니다. 이미 만료된 브라우저 세션을 다시 내보내야 합니다. |
| Last.fm | 브라우저 세션이 만료되면 새 요청을 붙여넣으세요. API 모드에서는 인증이 취소된 경우 계정을 다시 연결하세요. |
| Jellyfin | API 키에는 액세스 토큰 새로 고침 주기가 없습니다. 취소되거나 삭제된 경우에만 교체하십시오. |

<a id="spotify"></a>

### Spotify

1. <https://open.spotify.com>에 로그인하세요.
2. 브라우저 DevTools(`F12`) → 애플리케이션(Chrome/Edge) 또는 저장소(Firefox) → 쿠키 → `https://open.spotify.com`를 엽니다.
3. `sp_dc` 쿠키 값을 복사하여 계정 → Spotify에 붙여넣습니다.

단일 로그인 웹 세션은 라이브러리 탐색, 재생 목록 읽기 및 쓰기, 카탈로그 검색을 처리합니다. Spotify 개발자 앱, API 키 또는 Premium 계정이 필요하지 않습니다. `sp_dc`을 비밀번호처럼 취급합니다. SongMirror는 이를 개인 데이터 디렉토리에 저장하지만 통합은 Spotify의 내부 웹 플레이어 작업을 사용하며 Spotify이 이를 변경할 경우 유지 관리가 필요할 수 있습니다. 기존 개발자 앱 OAuth 자격 증명은 호환 가능한 대체 버전으로 유지됩니다.

<a id="tidal"></a>

### TIDAL

1. [TIDAL의 웹 플레이어](https://listen.tidal.com)를 열고, DevTools을 열고 → 네트워크를 열고 로그 보존을 활성화하세요.
2. 로그아웃했다가 다시 로그인한 다음 네트워크 목록을 `oauth2/token`로 필터링하세요.
3. 성공적인 `auth.tidal.com/v1/oauth2/token` 요청을 선택하세요. 페이로드(Chrome/Edge) 또는 요청(Firefox)에서 `client_id` 양식 값을 SongMirror의 웹 플레이어 클라이언트 ID 필드에 복사합니다.
4. 요청의 응답 탭을 열고 전체 JSON를 웹 플레이어 토큰 응답에 복사합니다. `access_token` 및 `refresh_token`을 모두 포함해야 합니다.
5. 연결하세요. SongMirror는 즉시 새로 고침 권한을 행사하고 해당 클라이언트 ID가 갱신될 수 없는 경우 성공 보고를 거부합니다.

OAuth 클라이언트 ID는 요청 메타데이터이며 TIDAL 액세스 토큰에 포함된 숫자 `cid` 클레임이 아닙니다. SongMirror 액세스 토큰, 새로 고침 토큰, 클라이언트 ID, 범위, 만료 및 카탈로그 국가만 추출합니다. 관련 없는 응답 데이터는 삭제됩니다. 만료 직전과 `https://auth.tidal.com/v1/oauth2/token`을 통해 인증 거부 후 한 번 갱신되어 새로 고침 토큰 순환이 유지됩니다. 이전 OpenAPI 요청 헤더 붙여넣기는 여전히 호환되지만 새로 고침 토큰이 포함되어 있지 않기 때문에 만료 후에도 다시 붙여넣어야 합니다. 카탈로그 메타데이터와 로그인한 사용자의 재생 목록만 사용되며 재생 자산은 이 통합 외부에 유지됩니다.

<a id="qobuz"></a>

### Qobuz

<https://play.qobuz.com>에 로그인하고 DevTools → 네트워크를 열고 `api.json/0.2`로 필터링하세요. 인증된 `album/story` 요청을 포함하여 `X-App-Id` 및 `X-User-Auth-Token`가 포함된 요청을 선택한 다음 해당 요청 헤더를 복사하거나 cURL로 복사하여 마법사에 붙여넣습니다. SongMirror 이 두 값만 유지하고 웹 플레이어와 동일한 헤더 기반 흐름을 사용하여 전송하며 쿠키 및 관련 없는 브라우저 메타데이터를 삭제합니다. 비즈니스 API 승인이나 사용자 ID가 필요하지 않습니다. 기존 파트너 자격 증명은 호환 가능한 환경 대체 상태로 유지됩니다.

어댑터는 카탈로그 검색 및 재생 목록 엔드포인트만 사용하며 스트림이나 파일 URL은 요청하지 않습니다.

<a id="deezer"></a>

### Deezer

<https://www.deezer.com>에서 로그인하고 DevTools → 네트워크를 열고 페이지를 새로고침하세요. `auth.deezer.com/login/renew`을 필터링하고 해당 요청의 헤더를 복사(또는 cURL로 복사)한 후 갱신 필드에 붙여넣습니다. Firefox 대신 요청 쿠키를 세미콜론으로 구분된 블록으로 복사할 수 있습니다. 그 모양도 받아들여진다. SongMirror는 전용 `refresh-token` 쿠키만 유지하고 이를 사용하여 Deezer의 단기 파이프 JWT를 자동으로 갱신합니다. 현재 `pipe.deezer.com/api` 요청을 즉시 부트스트랩으로 붙여넣을 수도 있지만 갱신이 구성된 경우에는 필요하지 않습니다. 재생 목록 추가 및 제거는 모두 재생 가능한 Pipe 세션을 사용합니다. 아니요 `arl` 쿠키가 필요합니다. 기존 개발자 OAuth 토큰은 호환 가능한 환경 폴백으로 유지됩니다.

<a id="amazon-music"></a>

### Amazon Music

기본 커넥터에는 개발자 승인이 필요하지 않습니다. Amazon Music 웹 플레이어와 동일한 인증된 GraphQL 및 토큰 갱신 경로를 사용합니다.

1. 거주 지역의 Amazon Music 사이트에 로그인하고 DevTools → 네트워크를 엽니다.
2. 페이지를 다시 로드하고 `config.json`로 필터링한 후 로그인된 요청을 선택하세요. (`pandaToken`가 나타날 때도 작동하지만 필수는 아닙니다.)
3. 요청 헤더 복사 또는 cURL로 복사를 선택한 다음 갱신 필드에 붙여넣습니다. `User-Agent`, `Referer`, `Cookie` 헤더 전체를 유지하여 SongMirror이 동일한 브라우저 컨텍스트를 재생할 수 있도록 하세요.
4. 선택적으로 로그인된 `config.json` 응답을 부트스트랩 필드에 복사합니다. SongMirror는 일반적으로 갱신 세션을 사용하여 해당 장치 컨텍스트를 가져올 수 있습니다. 응답에 기기 정보가 있고 `accessToken`이 없으면 선택 사항인 초기 설정 입력란을 비워 두세요.

SongMirror는 동일한 `AmznMusic` 인증 값을 로컬에서 파생하고 만료 전 또는 인증 거부 후 한 번 `/pandaToken`을 통해 새로 고칩니다. 연결하는 동안 장치 컨텍스트가 필요할 때 현재 브라우저 스타일 구성 요청을 사용하고 액세스 토큰을 생성하기 위해 `/pandaToken`를 요구하며 Amazon이 음악 갱신 쿠키를 취소하면 연결을 거부합니다. 브라우저 사용자 에이전트, 언어, 음악 참조자, Amazon 인증/세션 쿠키의 명명된 허용 목록 및 제한된 음악 클라이언트 장치 컨텍스트만 저장합니다. 분석, 실험, AWS 콘솔, CSRF 및 기타 관련 없는 브라우저 데이터는 삭제됩니다. 보관된 쿠키는 여전히 민감하므로 LAN에서 SongMirror를 비공개로 유지하세요. 로그아웃, 비밀번호/보안 변경 또는 Amazon 측 취소에는 여전히 한 번의 새로운 캡처가 필요할 수 있습니다.

지원되는 지역 사이트: `amazon.com`, `amazon.co.uk`, `amazon.de`, `amazon.fr`, `amazon.it`, `amazon.es`, `amazon.co.jp`, `amazon.ca`, `amazon.com.au`, `amazon.com.br`, `amazon.com.mx`, `amazon.in`, `amazon.ae`, `amazon.sa`, `amazon.eg`. SongMirror의 인터페이스 언어는 계정의 마켓플레이스를 결정하지 않습니다.

이는 지원되지 않는 자사 웹 클라이언트 인터페이스이며 Amazon에서는 사전 통지 없이 이를 변경할 수 있습니다. 문서화된 [Amazon Music 웹 API](https://developer.amazon.com/docs/music/API_web_overview.html)은 아직 비공개 베타 버전입니다. 승인된 파트너 자격 증명은 환경 변수를 통해 구성할 때 선택적 대체 상태로 유지됩니다.

<a id="apple-music"></a>

### Apple Music

Apple 개발자 계정이 필요하지 않습니다. `music.apple.com`의 헤더 두 개이면 충분합니다. <https://music.apple.com> 열기, 로그인, DevTools 열기 → 네트워크, 노래 재생, `amp-api.music.apple.com` 필터링 및 모든 요청 헤더 복사:

- `authorization: Bearer eyJ...` → Bearer 토큰(`eyJ...` 부분, `Bearer ` 제외)
- `media-user-token: ...` → 사용자 토큰(전체 값)

연결 마법사를 사용하면 원시 헤더를 붙여넣고 값을 구문 분석할 수 있습니다. 지난 달 토큰; 만료되면 계정 페이지에 다시 붙여넣으세요.

활성화된 Apple Music 구독이 없는 Apple ID는 여전히 카탈로그 전용 모드로 연결할 수 있습니다. 해당 모드에서는 공개 Apple Music 재생 목록 링크를 전송에 붙여넣어 다른 연결된 서비스에 복사하세요. Apple 라이브러리 탐색, 예약된 동기화 및 Apple Music를 전송 대상으로 사용하려면 여전히 유료 CloudLibrary 권한이 필요합니다. SongMirror는 유효한 카탈로그 자격 증명을 만료된 것으로 처리하는 대신 해당 작업을 사용할 수 없는 것으로 표시합니다.

<a id="youtube-music"></a>

### YouTube Music

OAuth 갱신 토큰이 내구성이 있고 다시 시작해도 유지되는 공식 [YouTube Data API v3](https://developers.google.com/youtube/v3)과 대화합니다.

1. [Google 클라우드 콘솔](https://console.cloud.google.com)에서 프로젝트를 생성하고, YouTube Data API v3를 활성화하고, TV 및 제한된 입력 장치 유형의 OAuth 클라이언트를 생성합니다.
2. 개발 중에는 **테스트** 모드를 사용할 수 있습니다. OAuth 동의 화면에서 Google 계정을 테스트 사용자로 추가하고, 7일 후 새로고침 토큰이 만료되면 다시 연결하세요. 장기간 무인 운영이 필요하면 **프로덕션** 모드를 선택할 수 있습니다. [Google의 토큰 만료 규칙](https://developers.google.com/identity/protocols/oauth2#expiration)을 참고하세요.
3. 앱에서 클라이언트 ID + 비밀번호를 붙여넣고 화면에 표시되는 장치 코드를 완성하세요.

> 할당량: Data API는 하루 10,000개 단위를 허용합니다(검색 비용은 100, 추가/제거 비용은 50). 정상 상태 유지 비용이 저렴합니다. 큰 규모의 최초 백로그가 한도에 도달하고 다음날 재개될 수 있습니다.

Google 계정 간 비공개 목록을 옮기려면 두 계정을 연결하고, 공개 목록은 대상 계정만 연결한 뒤 링크를 붙여 넣으세요. 브라우저 모드는 일반 YouTube 동영상 재생목록을 포함하며 모든 페이지를 읽습니다. 긴 복사에는 **할당량 없음 모드**를 사용하세요. Data API 연결에는 여전히 일일 할당량이 있습니다. YouTube에서 채널을 요청하면 대상 계정으로 설정을 완료한 뒤 재시도하세요. [계정 전송 가이드](../youtube-account-transfers.md)를 참고하세요.

<a id="soundcloud"></a>

### SoundCloud

**계정 → SoundCloud**에서 서비스를 연결하세요. 로그인된 브라우저 세션으로 **할당량 없음 모드**를 사용하거나 서버에 구성한 앱으로 OAuth를 사용할 수 있습니다. 재생 목록을 살펴보고 복사할 수 있으며 소유한 재생 목록은 동기화할 수 있습니다. [연결 가이드](../provider-application-credentials.md)

`soundcloud.com/you/sets`의 네트워크 패널에서 `/me/library/all` 요청과 `you/sets` 페이지 요청을 모두 cURL (bash)로 복사하세요. 브라우저에 따라 페이지 요청의 유형이 Doc 또는 Document로 표시됩니다. SongMirror는 페이지 요청으로 세션 갱신을 시도할 수 있습니다. SoundCloud가 확인을 요구하면 브라우저에서 완료한 뒤 계정을 다시 연결하세요. SoundCloud가 기준 그룹의 미러이면 다른 대상은 동기화를 계속할 수 있습니다.

<a id="lastfm"></a>

### Last.fm

Last.fm은 재생목록 동기화를 지원하지 않으므로 재생목록 대상이 되는 일은 없습니다. **감상 기록**을 읽기 전용 모음으로 제공하며, 그중 **Loved Tracks**는 다른 모든 공급자와 마찬가지로 좋아하는 트랙 모음이고, 계정을 승인하면 쓰기가 가능해집니다.

키 없이 접속하려면 **계정 → Last.fm → 할당량 없음 모드**을 열고 로그인된 브라우저에서 복사한 홈 페이지 요청을 붙여넣으세요. Docker 이미지에 Chromium이 포함되어 있습니다. 세션이 만료되면 새 요청을 붙여넣으세요.

API 접속 시 서버에 설정된 공유 앱 자격 증명이나 개인 키를 사용할 수 있습니다.

1. <https://www.last.fm/api/account/create>에서 API 계정을 만드세요. **API 키**와 **공유 시크릿** 둘 다 적어 두세요.
2. 계정 → Last.fm에서 둘을 붙여넣고, 이어서 Last.fm 승인 페이지를 진행하세요.

자격 증명에는 두 단계가 있고, 쓰기를 여는 것은 두 번째 단계입니다.

| 제공하는 것 | 얻는 것 |
| --- | --- |
| API 키 + 사용자 이름 | 해당 프로필의 공개 범위 읽기 |
| + 공유 시크릿 + 승인 | **비공개** 읽기와 좋아하는 트랙 추가 및 해제 |

승인은 브라우저를 한 번 거치는 과정입니다. SongMirror가 Last.fm으로 보내고, 앱을 승인하면 돌아온 토큰이 **수명이 무한한 세션 키**로 교환됩니다. 위 표의 붙여넣기 자격 증명과 달리 다시 확보할 필요가 전혀 없습니다. Last.fm 계정 설정에서 철회할 수 있습니다.

이렇게 하면 다음을 쓸 수 있습니다.

| 모음 | 내용 |
| --- | --- |
| **Loved Tracks** | 좋아하는 트랙 모음. 항상 읽을 수 있고 승인 후에는 **쓸 수 있으므로** Spotify, TIDAL, Apple의 좋아요를 Last.fm *으로* 동기화할 수 있습니다 |
| **Top Tracks(7일 … 전체 기간)** | 순위가 매겨진 읽기 전용 모음 여섯 개, Last.fm 기간마다 하나 |
| **Recent Scrobbles** | 재생 기록. 지금 재생 중인 항목은 제외합니다 |

의존하기 전에 알아 둘 제한이 세 가지 있습니다.

- **ISRC가 없습니다.** `user.*` 지점은 아티스트와 곡명만 돌려주므로 Last.fm 트랙은 카탈로그 동일성이 아니라 이름으로 대조됩니다. ISRC를 가진 공급자라면 피했을 다른 버전과의 오매칭이 이따금 생깁니다. 좋아요를 누르기 전에 SongMirror는 `track.getInfo`로 Last.fm의 표준 표기를 물어보므로, 아주 비슷한 제목이 두 번째 항목을 만들지 않습니다.
- **순위 모음에는 날짜가 없습니다.** Top Tracks에는 트랙별 시각 정보가 없어서 그 트랙들은 날짜 없이 동기화되고 추가 순서를 정할 수 없습니다.
- **재생목록 경로는 적용되지 않습니다.** 좋아하는 트랙을 Last.fm *으로* 동기화할 때는 기본 경로를 써야 합니다. 이름이 있는 재생목록을 만드는 경로가 쓸 대상이 없습니다.

공유 시크릿이 없으면 지정한 프로필의 Loved Tracks와 Top Tracks가 공개되어 있어야 합니다.

<a id="headless-cli"></a>

## 🖥️ 그래픽 인터페이스 CLI 없이

`.env` + cron / Task Scheduler을 선호하시나요? 동일한 엔진이 그래픽 인터페이스 없이 실행됩니다.

```bash
uv sync
cp .env.example .env            # fill in credentials
uv run main.py                  # dry run — prints every add/remove it *would* do
uv run main.py --execute        # apply for real
```

유용한 플래그:

```bash
uv run main.py --execute --playlists "Aurora,Chill"   # only these pairs
uv run main.py --execute --loop --interval 15m        # run forever
uv run main.py --execute --max-removals 100           # one-off larger cleanup
uv run main.py --execute --sync-mode group --sync-source spotify \
  --authorities spotify,apple --providers spotify,apple,tidal,ytmusic
```

주요 환경 변수(`.env.example` 참조): 사용하는 공급자에 대한 자격 증명, `PLAYLISTS`, `SYNC_INTERVAL`, `MAX_ADDS` / `MAX_REMOVALS`, `DOWNLOAD_DIR`, `SYNC_MODE`, `SYNC_SOURCE`, `SYNC_AUTHORITIES`, `PROVIDERS`.

<a id="safety-rails"></a>

## 🛡️ 안전 보호 장치

제거는 파괴적이므로 보호됩니다.

- 시뮬레이션이 기본값입니다. `--execute`(또는 UI의 실제 동기화 작업) 없이는 아무 것도 변경되지 않습니다.
- 소스가 대상이 비어 있지 않은 것으로 표시되는 재생 목록에 대해 0개의 트랙을 반환하는 경우 해당 단계에서 제거를 건너뜁니다(일시적인 API 실패로 인해 재생 목록이 비워질 수 없음).
- **삭제는 기본적으로 꺼져 있습니다** — `MAX_REMOVALS=0`은 모든 삭제를 보류하며, 로그에 기록만 하고 실행하지 않습니다. 따라서 한 플랫폼에서 라이선스 문제로 곡이 내려가더라도 다른 플랫폼에서 연쇄적으로 삭제되지 않습니다. 각 동기화에서 **곡 삭제 동기화**를 켜거나 `MAX_REMOVALS`를 설정하세요. 활성화한 뒤에도 한 번의 실행에서 삭제 예정 건수가 상한을 넘으면 모든 삭제를 건너뛰고 로그에 기록합니다.
- **카탈로그에서 내려가도 삭제되지 않습니다**: 삭제가 켜져 있으면, 재생목록에서 빠진 곡은 빠진 쪽 카탈로그가 여전히 그 곡을 제공하는 동안에만 다른 서비스에서 삭제됩니다. 그 카탈로그가 제공하지 않는 곡(예: 라이선스 문제로 내려간 곡)은 다른 서비스에 그대로 남습니다. 단방향 동기화에서는 소스가 제공하지 않는 경우 미러에만 추가한 곡도 남습니다. 각 답변은 저장되므로 보류된 삭제는 패스마다가 아니라 한 번만 확인됩니다.
- `MAX_ADDS` 연대순 복구를 포함하여 동기화 패스에서 모든 타임스탬프 생성 쓰기를 제한합니다. 오래된 복구 일치 항목에 한도가 허용하는 것보다 더 큰 접미사 재생이 필요한 경우 SongMirror 최신 항목으로 보이도록 하거나 대규모 공급자 버스트를 유발하는 대신 다음 단계로 연기합니다. 일회성 전송에는 다음 패스가 없으므로 결코 지연되지 않습니다. 해당 전송에 대해 "최근 추가된 순서 유지"를 전환하지 않는 한 요청된 모든 트랙을 복사하여 소스 순서에 추가합니다. 이 경우 수리 비용이 무엇이든 지출됩니다.
- Apple Music과 Deezer에서는 다시 찾은 곡을 재생목록 끝에 추가합니다. 두 서비스 모두 특정 위치에 곡을 삽입할 수 없고, 한 곡을 삭제하면 그 곡의 모든 복사본이 사라집니다. 변경 사항이 목록에 늦게 반영되기도 합니다. 복사본을 추가하고 원래 항목을 삭제해 순서를 복원하려 하면 곡이 사라지거나, 삭제에 실패해 나중에 추가된 곡이 중복될 수 있습니다. 전송 양식에서는 순서 유지 옵션을 비활성화하고 그 이유를 표시합니다.
- 순 손실 보호 — 해당 서비스와 일치하는 항목이 없는 소스 트랙과 유사한 대상 측 트랙은 삭제되지 않고 유지됩니다.
- 공급자 인증에 실패하면 해당 공급자의 패스가 즉시 중단됩니다. 만료된 토큰은 부분적으로 삭제되지 않습니다.
- 병합 작업은 대상에서 삭제하기 전에 읽기된 모든 구성 소스를 완료해야 합니다. 추가 전용 동작으로 전달되는 부분적/실패한 소스 스냅샷 강제.

<a id="caching-song-archive"></a>

## 🗃️ 캐싱 및 노래 보관

해결 가능한 모든 것이 캐시되므로 정상 상태 통과가 거의 즉각적입니다. 서비스별 해결 캐시(ISRC + 검색, 누락 포함), `snapshot_id` 키 트랙 목록 캐시, SQLite의 정확한 식별자 링크, 쌍별 스냅샷 건너뛰기(`unchanged since last clean sync`).

모든 패스는 또한 보는 모든 트랙의 메타데이터를 `song_cache.db`(계속 커지기만 하는 SQLite 파일)에 보관합니다. 제거된 트랙은 이름, 아티스트, 앨범, 기간, ISRC, 원시 스냅샷 JSON 및 처음/마지막으로 본 타임스탬프와 함께 보관됩니다.

```bash
sqlite3 song_cache.db "SELECT name, artist, album, first_seen FROM songs ORDER BY first_seen DESC LIMIT 20"
```

<a id="resolve-mappings"></a>

### 매핑 해결

각 서비스는 자체 확인 캐시를 유지하여 정규화된 `title|artist` 키를 일치하는 카탈로그 ID에 매핑합니다.
그 서비스. 일치 항목은 영원히 재사용되며 "일치 없음" 결과도 마찬가지입니다. 이로 인해 트랙이 실패하게 됩니다.
한 번 일치하려면 이후 패스마다 일치하지 않는 상태로 유지됩니다.

웹 UI의 매핑 페이지는 서비스별로 해당 캐시를 직접 노출합니다.

- 제목, 아티스트 또는 확인된 ID로 전체 캐시를 검색하세요.
- **직접 설정한** 항목(전송 충돌 편집기에서 선택한 일치 항목), **원곡** 일치 항목(선택 기능을 켠 동기화가 일반 원곡으로 대체했을 때 **원곡** 배지가 표시됨) 또는 **일치 없음** 항목으로 필터링
- 올바른 트랙의 링크를 붙여넣어 잘못된 ID를 수정하거나(**원곡** 일치 항목은 일반 수동 설정 매핑으로 바뀜) 다음 패스에서 다시 찾을 수 있도록 매핑을 삭제하세요 — **원곡** 행을 삭제하면 이 계정에서 해당 대체 매칭이 영구적으로 거부됩니다 (이후 해당 곡은 **일치 없음**으로 표시되며, 정확한 버전을 다시 찾으려면 일치 없음 항목을 지우세요).
- 한 번의 작업으로 서비스에 대한 모든 "일치 없음" 항목을 삭제하여 실패한 조회 배치에 대해 다시 시도합니다(거부되지 않은 원곡 조회 실패도 함께 지워지며, 승인된 원곡과 거부 항목은 유지됩니다).

이전에 찾지 못한 곡을 나중에 찾으면 Spotify, YouTube Music, TIDAL, Amazon Music, Apple Music, Qobuz, Navidrome/Subsonic에서는 그 곡을 재생목록 맨 끝에 추가합니다. 따라서 최근에 추가한 곡으로 표시됩니다. 더 최근에 추가한 곡들을 다시 추가한 뒤 기존 항목을 삭제하지 못하면 곡이 중복됩니다. 이 때문에 전송 양식에서는 이러한 대상의 **최근 추가된 순서 유지** 옵션이 비활성화됩니다. 순서 복원을 지원하는 대상에서는 SongMirror가 더 최근에 추가한 곡들을 원본 재생목록 순서대로 다시 추가할 수 있습니다. 서비스 자체의 좋아요 또는 즐겨찾기 목록에서는 어떤 곡이 포함되어 있는지만 동기화합니다.

동기화가 실행되는 동안에는 명확한 메시지와 함께 편집이 거부됩니다. 왜냐하면 패스는 해당 작업에 대한 캐시를 메모리에 보유하기 때문입니다.
전체 기간 동안 완료되며 덮어쓰게 됩니다.

<a id="project-layout"></a>

## 🧱 프로젝트 레이아웃

CLI 항목: `uv run main.py`(얇은 심) 또는 `python -m songmirror`. 웹 항목: `songmirror.web:app`.

```text
songmirror/
  engine/       # provider-agnostic sync core (no web deps): runner, matching, targets/, spotify, downloads, archive
  services/     # stateful services over the engine: accounts/ connectors, syncs, sync_service, transfers, playlists, settings
  web/          # FastAPI app: thin HTTP/SSE over services/ (routers/)
frontend/       # React + Vite SPA (built and served by the API in production)
```

다른 서비스 추가: 하위 클래스 `MirrorTarget`, ~8개의 메소드 구현, `engine/targets`' `_REGISTRY`에 해당 빌더를 추가하고 `_CLASSES`에 해당 클래스를 추가하고, `services/accounts` 아래에 일치하는 `Connector`를 추가합니다. 모든 조정(차이, 순서 지정, 안전 보호, 로깅, 스냅샷 건너뛰기)이 상속됩니다.

<a id="troubleshooting"></a>

## 🩺 문제 해결

- `Missing required environment variable` — `.env`(CLI)을 입력하거나 UI에서 서비스를 연결합니다.
- TIDAL 보고서 `Expired` — `listen.tidal.com`에서 로그아웃했다가 다시 로그인한 다음 `oauth2/token` 요청 페이로드의 `client_id`와 전체 응답 JSON을 계정에 붙여넣습니다. 복사된 OpenAPI 요청에는 단기 Bearer 요청만 포함되며 갱신할 수 없습니다.
- TIDAL 보고서 HTTP 429 — 이는 만료된 로그인이 아니라 임시 속도 제한입니다. SongMirror는 API를 반복적으로 조사하는 대신 공급자의 재시도 지연을 존중하고 계정 상태 확인을 캐시합니다.
- Qobuz 또는 Apple 보고서 `Expired` / `401` / `403` — 붙여넣은 세션에는 재생 가능한 비밀이 없습니다. 계정에서 새로 로그인한 요청이나 토큰을 캡처하세요.
- TIDAL는 토큰에 좋아요 트랙 액세스가 부족하다고 말합니다. `r_usr` 및 `w_usr`을 포함하는 새로 로그인한 웹 플레이어 토큰 응답을 캡처합니다.
- Deezer 갱신 실패 — 새로운 `auth.deezer.com/login/renew` 요청(또는 해당 `refresh-token` 쿠키)을 캡처합니다. 현재 파이프 Bearer만으로는 임시 부트스트랩일 뿐입니다.
- Amazon Music 갱신 실패 — 전체 `User-Agent`, `Referer` 및 `Cookie` 헤더가 포함된 새로 로그인한 `POST /config.json?skipToken=false` 요청을 캡처합니다. 응답 JSON는 선택 사항입니다.
- YouTube Music 브라우저 모드 만료 — 새로운 브라우저 요청 헤더를 내보냅니다. 가장 안정적인 무인 설정을 위해서는 제작 중인 동의 화면에서 Data API OAuth를 사용하세요.
- Spotify 보고서가 만료되었습니다. `open.spotify.com`에서 다시 로그인하고 계정에 새로운 `sp_dc` 쿠키를 붙여넣으세요.
- 재생 목록이 동기화되지 않습니다. 동기화의 재생 목록 범위에 있고 소스에 존재하는지 확인하세요(대상은 실제 패스에서 자동 생성됨).

<a id="license"></a>

## 📄 라이센스

저작권 © 2026 [Ahnaf An Nafee](https://github.com/ahnafnafee).<br/>
이 프로젝트는 [MIT](../../LICENSE) 라이선스가 부여되었습니다.

<a id="support"></a>

## SongMirror 후원하기

후원금은 여러 음악 서비스의 연동을 유지하고 테스트하는 데 도움이 됩니다.

[![Ko-fi에서 후원하기][kofi-badge]][kofi-link]
[![GitHub에서 후원하기][sponsor-badge]][sponsor-link]

[GitHub에서 별표 누르기][stars-link] · [맨 위로](#readme-top)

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
