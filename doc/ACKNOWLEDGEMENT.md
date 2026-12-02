# Acknowledgements

MikuInvidious relies on the collective wisdom and reverse-engineering efforts of the open-source community. We would like to express our deepest gratitude to the following projects and individuals for their invaluable contributions to understanding the Bilibili API.

## Core Research & Documentation

- **[SocialSisterYi/bilibili-API-collect](https://github.com/SocialSisterYi/bilibili-API-collect)**: The foundational resource for Bilibili API documentation. Although the original repository has been archived, its legacy continues to power almost all third-party Bilibili tools.
- **[cv-cat/BilibiliApis](https://github.com/cv-cat/BilibiliApis)**: For maintaining up-to-date Bilibili Web API reverse-engineering, parameter ordering, WBI/device fingerprint references, and pure-Python protocol documentation.
- **[warterbili/-bilibili-](https://github.com/warterbili/-bilibili-)**: For providing comprehensive reverse-engineering records, Frida scripts, and deep insights into the `x-bili-ticket` mechanism, gRPC protocols, and App-specific signing algorithms.
- **[InfinityLoop1308/PipePipe](https://github.com/InfinityLoop1308/PipePipe)**: An open-source Android app to browse YouTube, NicoNico and BiliBili freely — a NewPipe fork with Bilibili support, SponsorBlock, danmaku/live chats, and a privacy-first, no-account-needed experience that shares our goals. MikuInvidious is essentially a Python web version of PipePipe's Bilibili experience.
- **[TypeType-Video/TypeType](https://github.com/TypeType-Video/TypeType)**: A self-hosted, privacy-respecting video platform for YouTube, NicoNico, and BiliBili. Its Go backend and web client inspired several MikuInvidious improvements, including fMP4 BYTERANGE HLS audio-only playback for Safari/iOS, expected-time mirror scoring, 3-tier space risk-control fallbacks, RFC 5987 Unicode download filenames, and watch-page UX refinements.

## Libraries & Tools

- **[bilibili-api-python](https://github.com/nemo2011/bilibili-api)**: For providing a robust Python wrapper that simplifies interacting with Bilibili's complex API ecosystem.
- **The Frida Community**: For creating the essential instrumentation tools that made this research possible.
- **The Video.js & Media-Chrome teams**: For the excellent web player primitives.
