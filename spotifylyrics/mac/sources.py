"""The name the rest of the Mac app already knows playback and lyrics by.

Nothing is implemented here any more. The lyric lookup went to
`core.lyrics` — it is HTTP and string matching, and never needed a Mac.
Choosing which app to read went to `core.player`, because that is the same
argument on any system. Asking this system what is playing went to
`mac.player_impl`.

What is left is the seam: a dozen call sites across the menu bar, the
settings window, the tour and the doctor say `sources.this` and
`sources.that`, and none of them should have to be rewritten because the
file underneath was taken apart.
"""

from ..core.lyrics import *                  # noqa: F401,F403
from ..core.lyrics import (                  # noqa: F401  named for linters
    fetch_bpm,
    fetch_lyrics,
    fetch_netease,
    is_credit_line,
    parse_lrc,
)
from ..core.player import (                  # noqa: F401
    active_player,
    can_control_music,
    can_control_player,
    can_control_spotify,
    get_player_state,
    last_state_error,
    music_running,
    now_playing,
    player_choice,
    player_running,
    request_spotify_control,
    set_now_playing,
    spotify_running,
    subscribe,
)
from .player_impl import (                   # noqa: F401
    MUSIC_BUNDLE_ID,
    MUSIC_NOTIFICATION,
    SPOTIFY_BUNDLE_ID,
    SPOTIFY_NOTIFICATION,
    get_music_state,
    get_spotify_state,
    state_from_notification,
)
