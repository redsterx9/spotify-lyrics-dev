"""가사 매칭이 맞게 붙는지 확인한다.

두 부분이다.

`python3 tools/lyrics_check.py` 는 네트워크 없이 매칭 규칙만 검사한다.
같은 밴드의 다른 표기(넬/Nell, 새소년/SE SO NEON, 혁오/HYUKOH)를 한 팀으로
알아보는지, 다른 팀을 섞지 않는지, 소스가 내놓는 엉터리 길이에 속지 않는지,
그리고 **제목만 같은 남의 노래를 가져오지 않는지**를 본다. 마지막 항목이
이 파일이 있는 이유다. lrclib 에 '청춘' 이라는 곡이 열일곱 개 있고, 그중
하나를 길이가 비슷하다는 이유로 집어오면 가사는 틀렸는데 박자는 맞는
상태가 된다 — 이 앱이 할 수 있는 가장 나쁜 일이다.

`python3 tools/lyrics_check.py --live` 는 실제로 lrclib · NetEase 에 물어본다.
한국 인디 위주의 목록을 돌려서 몇 곡을 찾았는지, 어느 소스에서 어떤 레코드를
집었는지, 요청 몇 번에 몇 초가 걸렸는지를 찍는다. tier 가 3 인 줄이 있으면
눈으로 확인할 것: 아티스트도 앨범도 확인되지 않은 채 제목과 시계만 보고
고른 것이라, 틀릴 수 있는 유일한 경로다.

목록 맨 아래 세 줄은 존재하지 않는 밴드다. 여기에 가사가 붙으면 그게 버그다.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from spotifylyrics.core.lyricmatch import (            # noqa: E402
    Candidate, album_score, artist_score, choose, duration_score, lrc_fits,
    search_title, title_score, titles_agree,
)

FAILED = []


def ok(condition, label):
    print(("  ok   " if condition else "  FAIL ") + label)
    if not condition:
        FAILED.append(label)


class Want:
    def __init__(self, artist, title, album, duration):
        self.artist, self.title = artist, title
        self.album, self.duration = album, duration


def offline():
    print("— 같은 팀의 다른 표기를 한 팀으로 보는지 —")
    for a, b in [("새소년", "SE SO NEON"), ("넬", "Nell"),
                 ("잔나비", "JANNABI"), ("혁오", "HYUKOH"),
                 ("실리카겔", "Silica Gel"), ("선우정아", "Sunwoojunga"),
                 ("윤하", "YOUNHA"), ("권진아", "Kwon Jin Ah"),
                 ("브로콜리너마저", "브로콜리너마저 (Broccoli, you too?)"),
                 ("카더가든", "Car, the garden (카더가든)"),
                 ("HYUKOH", "HYUKOH; Sunset Rollercoaster"),
                 ("落日飛車 Sunset Rollercoaster", "Sunset Rollercoaster")]:
        score = artist_score(a, b)
        ok(score >= 0.72, f"{a} ~ {b} = {score:.2f}")

    print("\n— 다른 팀을 섞지 않는지 —")
    for a, b in [("선우정아", "선미"), ("넬", "노을"), ("잔나비", "자우림"),
                 ("백예린", "볼빨간사춘기"), ("새소년", "소년시대"),
                 ("터치드", "Jamie-Lee"), ("웨터", "nothing,nowhere."),
                 ("아침", "아이즈원")]:
        score = artist_score(a, b)
        ok(score < 0.72, f"{a} !~ {b} = {score:.2f}")

    print("\n— 제목은 다듬어서 물어봐야 한다 —")
    for raw, want in [("Catchball - guitar version", "Catchball"),
                      ("좋은 날 (Inst.)", "좋은 날"),
                      ("Antifreeze - 2022 Remaster", "Antifreeze"),
                      ("난춘 (亂春)", "난춘")]:
        got = search_title(raw)
        ok(got == want, f"{raw!r} -> {got!r}")

    print("\n— 괄호 안이 그 곡의 다른 이름일 때 —")
    ok(title_score("좋은 밤 좋은 꿈",
                   "Good Night Good Dream (좋은 밤 좋은 꿈)") >= 0.99,
       "괄호 안의 원제로 정확히 맞는다")
    ok(not titles_agree("Live", "TOMBOY (Live)"),
       "괄호 안이 버전 표시일 때는 제목으로 쓰지 않는다")

    print("\n— 앨범은 아티스트 표기가 전혀 다를 때의 보험이다 —")
    ok(album_score("201", "201 (Special Edition)") >= 0.99, "201")
    ok(album_score("20", "20 - EP") >= 0.99, "20 - EP")
    ok(album_score("Machine Boy", "졸업") < 0.8, "서로 다른 앨범")

    print("\n— 소스가 말하는 길이는 거부 사유가 되지 못한다 —")
    ok(duration_score(300, 50, last_stamp=190.7) == 0.5,
       "50초라고 적힌 3분 10초짜리 가사는 '모름'으로 본다")
    ok(duration_score(300, 0) == 0.5, "0초도 '모름'")
    ok(lrc_fits(190.7, 300), "곡보다 먼저 끝나는 가사는 들어맞는다")
    ok(not lrc_fits(400, 300), "곡이 끝난 뒤 100초를 더 부르는 가사는 아니다")

    print("\n— 검정치마 Antifreeze: 길이 여덟 개가 다 엉터리인 경우 —")
    want = Want("검정치마", "Antifreeze", "201", 300.0)
    pool = [Candidate("lrclib", i, "Antifreeze", "검정치마",
                      "201 (Special Edition)", d, True,
                      [(0.0, "우린 오래전부터"), (190.7, "")])
            for i, d in enumerate([50, 220, 238, 242, 244, 244, 260, 244])]
    best, _ = choose(want, pool)
    ok(best is not None and best.tier == 1, "아티스트·앨범으로 찾아낸다")

    print("\n— '청춘' 함정: 같은 제목의 다른 팀이 둘이면 포기한다 —")
    want = Want("아침", "청춘", "아침", 240.0)
    two = [Candidate("lrclib", 1, "청춘", "Dynamic Duo", "Band", 240.0, True,
                     [(0.0, "x"), (200.0, "y")]),
           Candidate("lrclib", 2, "청춘", "김필", "청춘", 239.0, True,
                     [(0.0, "a"), (210.0, "b")])]
    ok(choose(want, two)[0] is None, "둘 중 하나를 찍지 않는다")
    one = [two[1]]
    ok(choose(want, one)[0] is not None, "하나뿐이고 길이가 맞으면 받는다")

    print("\n— 서울 / Seoul: 읽는 소리가 같아도 같은 곡은 아니다 —")
    want = Want("터치드", "서울", "Blue Hour", 229.0)
    pool = [Candidate("lrclib", 1, "Seoul", "Jamie-Lee", "서울", 229.0, True,
                      [(0.0, "Wenn du nachts durch Hongdae gehst"),
                       (200.0, "x")])]
    ok(choose(want, pool)[0] is None, "독일어 Seoul 을 터치드의 서울로 쓰지 않는다")
    ok(choose(Want("Jamie-Lee", "Seoul", "서울", 229.0), pool)[0] is not None,
       "진짜 Jamie-Lee 는 그대로 찾는다")

    print("\n— 이름이 비슷한 것만으로 남의 가사가 붙지는 않는다 —")
    want = Want("혁오", "TOMBOY", "23", 232.0)
    ok(choose(want, [Candidate("lrclib", 1, "다른 노래", "혁규", "딴 앨범",
                               232.0, True, [(0.0, "a"), (200.0, "b")])])[0]
       is None, "이름만 닮고 곡이 다르면 거부")
    both = [Candidate("lrclib", 1, "TOMBOY", "혁규", "딴 앨범", 232.0, True,
                      [(0.0, "wrong"), (200.0, "wrong")]),
            Candidate("lrclib", 2, "TOMBOY", "혁오", "23", 232.0, True,
                      [(0.0, "right"), (200.0, "right")])]
    best, _ = choose(want, both)
    ok(best is not None and best.candidate.ident == 2, "앨범이 순서를 가른다")


# (artist, title, album, duration) — Spotify 가 넘겨주는 모양 그대로.
LIVE = [
    ("혁오", "TOMBOY", "23", 232.0),
    ("HYUKOH", "위잉위잉", "20", 229.0),
    ("HYUKOH, Sunset Rollercoaster", "Antenna", "AAA", 268.0),
    ("검정치마", "Antifreeze", "201", 300.0),
    ("새소년", "난춘", "비적임", 229.0),
    ("SE SO NEON", "난춘", "비적임", 229.0),
    ("실리카겔", "Desert Eagle", "Power Andre 99", 262.0),
    ("실리카겔", "NO PAIN", "KEY OF LIFE", 219.0),
    ("잔나비", "주저하는 연인들을 위해", "전설", 268.0),
    ("쏜애플", "시퍼런 봄", "이상기후", 293.0),
    ("백예린", "Square", "Every letter I sent you.", 262.0),
    ("ADOY", "Grace", "Catnip", 245.0),
    ("너드커넥션", "좋은 밤 좋은 꿈", "좋은 밤 좋은 꿈", 258.0),
    ("카더가든", "명동콜링", "더 팬 2ROUND Part.1", 236.0),
    ("브로콜리너마저", "졸업", "졸업", 325.0),
    ("장기하와 얼굴들", "싸구려 커피", "별일 없이 산다", 310.0),
    ("넬", "기억을 걷는 시간", "멀어지다", 311.0),
    ("한로로", "입춘", "입춘", 243.0),
    ("나상현씨밴드", "그대", "Bright", 220.0),
    ("Kangziwon", "Catchball - guitar version", "but be odd now?", 193.8),
    # 여기 아래 세 줄은 없는 밴드다. 가사가 붙으면 버그.
    ("무명밴드", "사랑", "없는앨범", 215.0),
    ("실존하지않는밴드", "밤", "없음", 200.0),
    ("가상그룹", "Lost", "Nowhere", 210.0),
]
FAKE = 3


def live():
    from spotifylyrics.core import lyrics, lyricnet

    calls = []
    original = lyricnet.get_json

    def counting(url, **kwargs):
        calls.append(url)
        return original(url, **kwargs)

    lyricnet.get_json = counting
    lyrics.lyricnet.get_json = counting
    lyricnet.forget()

    found = guessed = invented = 0
    requests = seconds = 0.0
    for index, (artist, title, album, duration) in enumerate(LIVE):
        calls.clear()
        start = time.time()
        entry = lyrics.resolve(artist, title, album, duration)
        elapsed = time.time() - start
        requests += len(calls)
        seconds += elapsed
        lines = lyricnet.entry_lines(entry)
        matched = entry.get("matched") or {}
        fake = index >= len(LIVE) - FAKE
        if lines:
            found += 1
            if matched.get("tier") == 3:
                guessed += 1
            if fake:
                invented += 1
            flag = "  <-- 없는 밴드인데 가사가 붙었다" if fake else ""
            print(f"  OK  {artist} · {title}{flag}")
            print(f"      tier{matched.get('tier')} "
                  f"conf={matched.get('confidence')} {matched.get('source')}"
                  f"  [{matched.get('artist')} — {matched.get('title')}"
                  f" / {matched.get('album')}]")
            print(f"      {len(lines)}줄, 첫 줄: {lines[0][1][:50]!r}")
        else:
            why = "싱크 없음" if entry.get("plain_only") else "아무 데도 없음"
            print(f"  --  {artist} · {title}   ({why})")
        print(f"      요청 {len(calls)}번, {elapsed:.2f}초")

    total = len(LIVE)
    real = total - FAKE
    print(f"\n  실제 곡 {found - invented}/{real} 찾음"
          f" · 제목만 보고 고른 것 {guessed}개"
          f" · 없는 밴드에 붙은 가사 {invented}개")
    print(f"  곡당 요청 {requests / total:.1f}번 · 곡당 {seconds / total:.2f}초")

    print("\n— 같은 목록을 한 번 더 (캐시) —")
    calls.clear()
    start = time.time()
    for artist, title, album, duration in LIVE:
        lyrics.resolve(artist, title, album, duration)
    print(f"  요청 {len(calls)}번, 전체 {time.time() - start:.2f}초")

    ok(invented == 0, "없는 밴드에는 가사가 붙지 않았다")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true",
                        help="lrclib · NetEase 에 실제로 물어본다")
    args = parser.parse_args()

    offline()
    if args.live:
        print("\n" + "=" * 70)
        print("실제 소스에 물어보기")
        print("=" * 70)
        live()

    print()
    print(f"{len(FAILED)}개 실패" if FAILED else "전부 통과")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
