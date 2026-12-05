#!/usr/bin/env python3
"""Find the same song liked more than once on YouTube Music, and unlike the extra copies.

YouTube cannot like one video twice, so a "duplicate" here is one song under several uploads: the song version,
the music video, a lyric video, a remaster.  Live takes, remixes, covers, acoustic and instrumental versions count
as different songs and are never grouped with the studio one.

Two steps, so nothing changes before the list is read:

    ytmusic_dedupe.py scan      reads Liked Music, saves a backup of it and writes duplicates.txt (changes nothing)
    ytmusic_dedupe.py apply     unlikes the lines still marked REMOVE in duplicates.txt

In duplicates.txt, change REMOVE to KEEP on any line that should stay (or delete the line), then run apply.

Needs the unofficial ytmusicapi library (pip install ytmusicapi) and a sign-in file made with it
(`ytmusicapi browser` or `ytmusicapi oauth`); the file holds the account's session, so it stays outside the
repository (default: ~/.config/dl-ai/ytmusic_auth.json).
"""
import argparse
import json
import re
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path

DATA_DIR = Path.home() / ".local" / "share" / "ytmusic-dedupe"
AUTH_FILE = Path.home() / ".config" / "dl-ai" / "ytmusic_auth.json"

# words in brackets that only describe the upload, not the recording: the bracket is dropped
UPLOAD_WORDS = re.compile(
    r"official|video|audio|lyric|visuali[sz]er|\bhd\b|\bhq\b|\b4k\b|\b1080p\b|\b720p\b|remaster|explicit|\bclean\b|"
    r"\bmv\b|full song|high quality|original version|album version|single version|with lyrics|napisy|tekst",
    re.I,
)
# words that make it a different recording: they stay in the key, so these are never merged with the studio song
VERSION_WORDS = re.compile(
    r"\blive\b|remix|\bmix\b|acoustic|cover|instrumental|karaoke|\bdemo\b|\bedit\b|unplugged|orchestral|"
    r"sped up|slowed|nightcore|reverb|8d|session|version|u[zž]ivo|akusti",
    re.I,
)
FEAT = re.compile(r"\s*[\(\[]?\s*\b(feat|ft|featuring)\b\.?\s+[^\)\]\-]*[\)\]]?", re.I)
# how good a copy is to keep: the song version first, then the official video, then anything else
TYPE_RANK = {"MUSIC_VIDEO_TYPE_ATV": 0, "MUSIC_VIDEO_TYPE_OMV": 1}
TYPE_NAME = {
    "MUSIC_VIDEO_TYPE_ATV": "song",
    "MUSIC_VIDEO_TYPE_OMV": "video",
    "MUSIC_VIDEO_TYPE_UGC": "upload",
    "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC": "upload",
}


def plain(text):
    """Lower case, no accents, no punctuation, single spaces."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower().replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", text)).strip()


def clean_artist(name):
    name = re.sub(r"\s*-\s*topic$", "", name or "", flags=re.I)
    name = re.sub(r"vevo$|\bofficial\b|\bmusic\b$|\bchannel\b|\btv\b$", "", name, flags=re.I)
    return plain(name).replace(" ", "")


def clean_title(title):
    """The song's name without upload notes; a version note (live, remix, ...) is kept as part of the name."""
    title = FEAT.sub(" ", title or "")
    versions = []

    def bracket(match):
        inner = match.group(1)
        if VERSION_WORDS.search(inner):
            versions.append(plain(inner))
            return " "
        return " " if UPLOAD_WORDS.search(inner) else match.group(0)

    title = re.sub(r"[\(\[\{]([^\)\]\}]*)[\)\]\}]", bracket, title)
    # "Song - Remastered 2011", "Song | Official Video": a trailing upload note after a dash or bar
    parts = re.split(r"\s+[-|–—]\s+", title)
    while len(parts) > 1 and UPLOAD_WORDS.search(parts[-1]) and not VERSION_WORDS.search(parts[-1]):
        parts.pop()
    title = " - ".join(parts)
    title = re.sub(r"\b(official|lyrics?|hd|hq)\b\s*(music\s*)?(video|audio)?\s*$", " ", title, flags=re.I)
    return title, sorted(set(versions))


def song_key(track):
    """(artist, title, version) used to decide that two likes are the same song."""
    artists = [a.get("name", "") for a in (track.get("artists") or []) if a.get("name")]
    title, versions = clean_title(track.get("title", ""))
    artist = artists[0] if artists else ""
    # an upload's title is often "Artist - Song" and its "artist" is the channel: take both from the title
    if track.get("videoType") != "MUSIC_VIDEO_TYPE_ATV":
        split = re.split(r"\s+[-–—]\s+", title, maxsplit=1)
        if len(split) == 2 and plain(split[0]) and plain(split[1]):
            artist, title = split
    if not versions and VERSION_WORDS.search(title):
        found = VERSION_WORDS.search(title)
        versions = [plain(found.group(0))]
    return clean_artist(artist), plain(title), " ".join(versions)


def find_duplicates(tracks):
    """Groups of 2+ likes that are one song; each group sorted with the copy to keep first."""
    groups = {}
    for position, track in enumerate(tracks):
        if not track.get("videoId"):
            continue
        key = song_key(track)
        if not key[1]:
            continue
        groups.setdefault(key, []).append((position, track))
    result = []
    for key, members in groups.items():
        if len(members) < 2:
            continue
        # keep: the song version, else the official video; among equals the one liked first (last in the list,
        # which is newest first)
        members.sort(key=lambda m: (TYPE_RANK.get(m[1].get("videoType"), 2), -m[0]))
        result.append((key, [m[1] for m in members]))
    result.sort(key=lambda g: g[0])
    return result


def describe(track):
    artists = ", ".join(a.get("name", "") for a in (track.get("artists") or []) if a.get("name"))
    seconds = track.get("duration_seconds") or 0
    return "\t".join([
        track["videoId"],
        TYPE_NAME.get(track.get("videoType"), "other"),
        f"{seconds // 60}:{seconds % 60:02d}" if seconds else "?",
        f"{artists} - {track.get('title', '')}",
    ])


def write_review(groups, path, total):
    extra = sum(len(g) - 1 for _, g in groups)
    lines = [
        f"# {total} liked songs read, {len(groups)} songs liked more than once, {extra} copies marked REMOVE.",
        "# Change REMOVE to KEEP (or delete the line) for anything that should stay, then run: ytmusic_dedupe.py apply",
        "# 'check' marks a group whose copies differ by more than 20 s in length: they may be different recordings.",
        "# columns: action, video id, kind, length, artist - title",
        "",
    ]
    for key, members in groups:
        lengths = [m.get("duration_seconds") for m in members if m.get("duration_seconds")]
        check = "  (check)" if lengths and max(lengths) - min(lengths) > 20 else ""
        lines.append(f"## {key[0]} / {key[1]}{' / ' + key[2] if key[2] else ''}{check}")
        for i, track in enumerate(members):
            lines.append(("KEEP" if i == 0 else "REMOVE") + "\t" + describe(track))
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return extra


def client(auth):
    try:
        from ytmusicapi import YTMusic
    except ImportError:
        sys.exit("ytmusicapi is not installed: pip install ytmusicapi")
    if not Path(auth).exists():
        sys.exit(f"No sign-in file at {auth}. Make one with: ytmusicapi browser --file {auth}")
    return YTMusic(str(auth))


def cmd_scan(args):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if args.from_json:
        tracks = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        tracks = tracks.get("tracks", tracks) if isinstance(tracks, dict) else tracks
    else:
        liked = client(args.auth).get_liked_songs(limit=None)
        tracks = liked.get("tracks", [])
        backup = DATA_DIR / f"liked-{datetime.now():%Y%m%d-%H%M%S}.json"
        backup.write_text(json.dumps(tracks, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Backup of the liked list: {backup}")
    groups = find_duplicates(tracks)
    extra = write_review(groups, Path(args.review), len(tracks))
    print(f"{len(tracks)} liked songs, {len(groups)} liked more than once, {extra} copies marked REMOVE.")
    print(f"Review file: {args.review}")
    print("Nothing was changed on the account.")


def cmd_apply(args):
    review = Path(args.review)
    if not review.exists():
        sys.exit(f"No review file at {review}. Run scan first.")
    todo = []
    for line in review.read_text(encoding="utf-8").splitlines():
        cols = line.split("\t")
        if cols[0].strip() == "REMOVE" and len(cols) >= 2 and re.fullmatch(r"[A-Za-z0-9_-]{11}", cols[1].strip()):
            todo.append((cols[1].strip(), cols[-1]))
    if not todo:
        print("No lines marked REMOVE.")
        return
    print(f"{len(todo)} songs will be unliked.")
    if args.dry_run:
        for video_id, name in todo:
            print(f"  would unlike {video_id}  {name}")
        return
    if not args.yes and input("Type yes to unlike them: ").strip().lower() != "yes":
        print("Stopped, nothing changed.")
        return
    from ytmusicapi import LikeStatus
    yt = client(args.auth)
    log = DATA_DIR / f"unliked-{datetime.now():%Y%m%d-%H%M%S}.txt"
    done = failed = 0
    with log.open("w", encoding="utf-8") as out:
        for video_id, name in todo:
            try:
                yt.rate_song(video_id, LikeStatus.INDIFFERENT)
                done += 1
                out.write(f"unliked\t{video_id}\t{name}\n")
            except Exception as error:           # one failed song must not stop the rest
                failed += 1
                out.write(f"FAILED\t{video_id}\t{name}\t{error}\n")
                print(f"  failed {video_id}: {error}")
            out.flush()
            time.sleep(args.delay)
    print(f"Unliked {done}, failed {failed}. Log (to like them again by id): {log}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--auth", default=str(AUTH_FILE), help="ytmusicapi sign-in file")
    parser.add_argument("--review", default=str(DATA_DIR / "duplicates.txt"), help="the list to review")
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan", help="read Liked Music and write the list of duplicates (changes nothing)")
    scan.add_argument("--from-json", help="read the songs from a saved list instead of the account")
    scan.set_defaults(run=cmd_scan)
    apply = sub.add_parser("apply", help="unlike the lines marked REMOVE in the review file")
    apply.add_argument("--dry-run", action="store_true", help="only print what would be unliked")
    apply.add_argument("--yes", action="store_true", help="do not ask before unliking")
    apply.add_argument("--delay", type=float, default=1.0, help="seconds between two unlikes (default 1)")
    apply.set_defaults(run=cmd_apply)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
