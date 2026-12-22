"""Listen to one sound or music track on its own (no game, no network).

    python -m tools.listen music/haunted_house          # loop the track until Ctrl+C
    python -m tools.listen music/cellar --seam          # only the 4 s around the loop point, 3 times
    python -m tools.listen bump_glass --once            # any sound in client/assets/sounds/
    python -m tools.listen C:/path/to/my_track.ogg      # or any file

Names are looked up in client/assets/sounds/ (.wav, .ogg, .mp3), like the game does.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import pygame

from client.audio import MUSIC_EXTS, SOUND_DIR


def find(name: str) -> Path | None:
    """A file path as given, else <name>.wav / .ogg / .mp3 in client/assets/sounds/."""
    if Path(name).is_file():
        return Path(name)
    return next((SOUND_DIR / f"{name}{ext}" for ext in MUSIC_EXTS if (SOUND_DIR / f"{name}{ext}").is_file()), None)


def seam(path: Path, around: float = 2.0, times: int = 3) -> None:
    """Play the end of the file straight into its start: a click or a jump here = a bad loop."""
    sound = pygame.mixer.Sound(str(path))
    freq, _, channels = pygame.mixer.get_init()
    frame = 2 * channels                               # 16-bit samples
    raw = sound.get_raw()
    cut = int(around * freq) * frame
    clip = pygame.mixer.Sound(buffer=raw[-cut:] + raw[:cut])
    for i in range(times):
        print(f"seam {i + 1}/{times}: last {around:.0f} s -> first {around:.0f} s (the loop point is in the middle)")
        clip.play()
        time.sleep(clip.get_length() + 0.8)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="e.g. music/haunted_house, ambient, bump_glass, or a file path")
    parser.add_argument("--seam", action="store_true", help="only play around the loop point")
    parser.add_argument("--once", action="store_true", help="play once instead of looping")
    parser.add_argument("--volume", type=float, default=0.8)
    args = parser.parse_args()
    path = find(args.name)
    if path is None:
        sys.exit(f"not found: {args.name} (looked in {SOUND_DIR})")
    pygame.mixer.init(frequency=44100, size=-16, channels=2)
    if args.seam:
        seam(path)
        return
    length = pygame.mixer.Sound(str(path)).get_length()
    pygame.mixer.music.load(str(path))
    pygame.mixer.music.set_volume(args.volume)
    pygame.mixer.music.play(loops=0 if args.once else -1)
    print(f"playing {path.name} ({length:.1f} s){'' if args.once else ', looping'} - Ctrl+C to stop")
    start = time.monotonic()
    try:
        while pygame.mixer.music.get_busy():
            played = time.monotonic() - start
            print(f"\r  loop {int(played // length) + 1}  {played % length:5.1f} / {length:.1f} s ", end="", flush=True)
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    print()


if __name__ == "__main__":
    main()
