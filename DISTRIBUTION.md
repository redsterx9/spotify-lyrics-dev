# 팔기 전에 남은 것

앱 자체는 다 됐습니다. 여기 적힌 건 **제가 대신 할 수 없는** 것들입니다.
전부 계정과 결제가 걸린 일이라 직접 하셔야 합니다.

## 1. Developer ID 인증서 (필수)

지금 이 맥에 있는 건 `Apple Development` 인증서입니다. 내 맥에서 돌리는
용도라 **남의 맥에서는 Gatekeeper 가 막습니다.**

배포하려면 `Developer ID Application` 인증서가 필요하고, 그건
**유료 Apple Developer Program (연 $99)** 가입자만 발급받습니다.

    https://developer.apple.com/programs/

가입하고 Xcode → Settings → Accounts → Manage Certificates 에서
`Developer ID Application` 을 만들면, 빌드 스크립트가 알아서 그걸 씁니다.

## 2. 공증 (notarization)

인증서가 생기면 Apple 에 앱을 보내 검사를 받아야 합니다. 이걸 해야
받는 사람이 **경고 없이 그냥 더블클릭**할 수 있습니다.

한 번만 자격증명을 저장해 두고:

    xcrun notarytool store-credentials "spotifylyrics" \
        --apple-id "your@email.com" \
        --team-id "YOUR-TEAM-ID" \
        --password "앱-암호"

앱 암호는 appleid.apple.com → 로그인 및 보안 → 앱 암호 에서 만듭니다.
그다음부터는:

    ./package.sh --notarize

## 3. 지금 상태로 보내면

받는 사람이 **오른쪽 클릭 → 열기** 를 한 번 해야 합니다. 친구에게 주는
정도면 충분하지만, 돈을 받고 파는 물건이라면 위 두 단계를 하는 게 맞습니다.

---

# 파는 물건으로서 아직 없는 것

정직하게 적습니다. 기능이 아니라 **장사에 필요한 것들**입니다.

- **라이선스 / 결제** — 아무 장치도 없습니다. Gumroad, Paddle, Lemon
  Squeezy 같은 데서 파는 게 개인 개발자에게는 제일 간단합니다.
- **자동 업데이트** — 장치는 다 들어 있지만 `FEED_URL` 이 비어 있어
  꺼져 있습니다 (아래 참고). 주소를 넣으면 켜지고, 그때까지는 설정 창에
  관련 항목이 아예 나오지 않습니다.
- **개인정보 처리방침** — 앱이 밖으로 보내는 건 곡 제목·아티스트뿐이고
  (가사·번역·BPM 조회) 계정이나 식별자는 보내지 않습니다. 파는 물건이면
  이 내용을 문서로 걸어두는 게 맞습니다.
- **가사 저작권** — lrclib 과 NetEase 에서 가져옵니다. 개인이 쓰는 건
  문제가 없지만, **가사를 보여주는 앱을 유료로 파는 건 나라마다 판단이
  다릅니다.** 파실 거면 이 부분은 확인해 보시는 걸 권합니다.

# 자동 업데이트를 켜려면

`spotifylyrics/updates.py` 의 `FEED_URL` 은 **비어 있습니다.** 비어 있는 동안
`updates.configured()` 가 False 라 확인 자체를 하지 않고, 설정 창의
"새 버전이 나오면 알려주기" 항목도 나오지 않습니다. 있지도 않은 채널을
켜둔 채 매일 실패 기록만 쌓는 것보다 이쪽이 정직합니다.

쓰시려면 아래 JSON 을 아무 정적 호스팅(GitHub Releases, S3, 개인 서버)에 올리고
그 주소를 `FEED_URL` 에 넣으세요. 그 순간부터 하루에 한 번 확인합니다.

    {
      "version": "1.1.0",
      "url": "https://example.com/Spotify-Lyrics-1.1.0.zip",
      "notes": {
        "ko": "무엇이 바뀌었는지 한 줄",
        "en": "One line about what changed"
      }
    }

`url` 에는 `./package.sh` 가 만든 zip 을 그대로 올리면 됩니다.

**안전장치**: 내려받은 앱이 (1) https 로 왔고 (2) 서명이 유효하며 (3) **지금
돌고 있는 앱과 같은 개발자 팀** 일 때만 설치합니다. 셋 중 하나라도 아니면
취소하고 로그에 이유를 남깁니다. 이 검사가 없으면 그 주소를 가로챌 수 있는
사람이 남의 맥에 아무 프로그램이나 설치할 수 있게 됩니다.

# 버전 올리기

`setup.py` 의 `VERSION` **한 곳만** 고치면 됩니다. 파일 이름·앱 정보가 거기서
나오고, 설정 창은 빌드된 앱의 Info.plist 를 직접 읽습니다. 예전에는 두 곳에
따로 적혀 있어서 서로 어긋날 수 있었습니다.
