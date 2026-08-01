#!/usr/bin/env python3
"""Export the best available transcript for every upload on a YouTube channel."""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import time
from pathlib import Path
from typing import Any

from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import YouTubeTranscriptApiException
from yt_dlp import YoutubeDL


DEFAULT_CHANNEL = "https://www.youtube.com/@jasonfladlien"
TABS = ("videos", "shorts", "streams")


def slugify(value: str, limit: int = 90) -> str:
    value = re.sub(r"[^\w\s-]", "", value, flags=re.UNICODE)
    value = re.sub(r"[-\s]+", "-", value).strip("-_").lower()
    return value[:limit].rstrip("-") or "untitled"


def timestamp(seconds: float) -> str:
    whole = max(0, int(seconds))
    hours, remainder = divmod(whole, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def atomic_json(path: Path, payload: Any) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temporary.replace(path)


def enumerate_uploads(channel_url: str) -> list[dict[str, Any]]:
    uploads: dict[str, dict[str, Any]] = {}
    options = {
        "extract_flat": True,
        "skip_download": True,
        "quiet": True,
        "ignoreerrors": True,
        "playlistend": None,
    }

    with YoutubeDL(options) as ydl:
        for tab in TABS:
            try:
                info = ydl.extract_info(f"{channel_url.rstrip('/')}/{tab}", download=False)
            except Exception as error:
                # Channels without a Live tab are normal.
                print(f"[{tab}] skipped: {type(error).__name__}")
                continue
            for entry in (info or {}).get("entries") or []:
                if not entry or not entry.get("id"):
                    continue
                video_id = entry["id"]
                existing = uploads.get(video_id, {})
                uploads[video_id] = {
                    "video_id": video_id,
                    "title": entry.get("title") or existing.get("title") or video_id,
                    "url": entry.get("url")
                    or existing.get("url")
                    or f"https://www.youtube.com/watch?v={video_id}",
                    "upload_type": tab[:-1] if tab.endswith("s") else tab,
                    "duration": entry.get("duration"),
                    "view_count": entry.get("view_count"),
                }
            print(f"[{tab}] cumulative unique uploads: {len(uploads)}")

    return list(uploads.values())


def select_transcript(transcript_list: Any) -> tuple[Any, bool]:
    tracks = list(transcript_list)
    english_codes = ("en", "en-US", "en-GB", "en-CA", "en-AU")

    for generated in (False, True):
        for code in english_codes:
            for track in tracks:
                if track.language_code == code and track.is_generated == generated:
                    return track, False

    for generated in (False, True):
        for track in tracks:
            if track.language_code.startswith("en") and track.is_generated == generated:
                return track, False

    for track in tracks:
        if track.is_translatable:
            try:
                return track.translate("en"), True
            except Exception:
                pass

    if tracks:
        return tracks[0], False
    raise RuntimeError("No transcript tracks returned")


def compact_error(error: Exception) -> str:
    cause = getattr(error, "cause", "")
    if cause:
        return re.sub(r"\s+", " ", str(cause)).strip()[:500]
    message = re.sub(r"\s+", " ", str(error)).strip()
    return message[:500] or type(error).__name__


def save_index(output_dir: Path, uploads: list[dict[str, Any]], state: dict[str, Any]) -> None:
    fields = [
        "video_id",
        "title",
        "url",
        "upload_type",
        "duration",
        "view_count",
        "status",
        "language",
        "language_code",
        "is_generated",
        "translated_to_english",
        "snippet_count",
        "text_file",
        "json_file",
        "error_type",
        "error",
    ]
    with (output_dir / "index.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for upload in uploads:
            record = {**upload, **state.get(upload["video_id"], {})}
            writer.writerow({field: record.get(field, "") for field in fields})


def export_transcripts(
    uploads: list[dict[str, Any]], output_dir: Path, delay: float, retries: int
) -> None:
    json_dir = output_dir / "json"
    text_dir = output_dir / "txt"
    json_dir.mkdir(parents=True, exist_ok=True)
    text_dir.mkdir(parents=True, exist_ok=True)
    state_path = output_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    api = YouTubeTranscriptApi()

    total = len(uploads)
    for position, upload in enumerate(uploads, 1):
        video_id = upload["video_id"]
        if state.get(video_id, {}).get("status") == "downloaded":
            print(f"[{position}/{total}] {video_id}: already downloaded")
            continue

        file_stem = f"{video_id}_{slugify(upload['title'])}"
        text_path = text_dir / f"{file_stem}.txt"
        json_path = json_dir / f"{file_stem}.json"
        last_error: Exception | None = None

        for attempt in range(retries + 1):
            try:
                track, translated = select_transcript(api.list(video_id))
                fetched = track.fetch()
                raw = fetched.to_raw_data()
                payload = {
                    **upload,
                    "language": fetched.language,
                    "language_code": fetched.language_code,
                    "is_generated": fetched.is_generated,
                    "translated_to_english": translated,
                    "snippets": raw,
                }
                atomic_json(json_path, payload)

                lines = [
                    upload["title"],
                    upload["url"],
                    f"Language: {fetched.language} ({fetched.language_code})",
                    f"Generated: {'yes' if fetched.is_generated else 'no'}",
                    "",
                ]
                lines.extend(f"[{timestamp(item['start'])}] {item['text']}" for item in raw)
                text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

                state[video_id] = {
                    "status": "downloaded",
                    "language": fetched.language,
                    "language_code": fetched.language_code,
                    "is_generated": fetched.is_generated,
                    "translated_to_english": translated,
                    "snippet_count": len(raw),
                    "text_file": str(text_path.relative_to(output_dir)),
                    "json_file": str(json_path.relative_to(output_dir)),
                    "error_type": "",
                    "error": "",
                }
                print(f"[{position}/{total}] {video_id}: downloaded {len(raw)} snippets")
                break
            except YouTubeTranscriptApiException as error:
                # Caption-disabled/unavailable errors are normally permanent; request
                # errors are retried to make longer runs more resilient.
                last_error = error
                retryable = type(error).__name__ in {
                    "YouTubeRequestFailed",
                    "RequestBlocked",
                    "IpBlocked",
                    "YouTubeDataUnparsable",
                }
                if retryable and attempt < retries:
                    if type(error).__name__ in {"IpBlocked", "RequestBlocked"}:
                        wait = max(delay, 120.0) + random.uniform(0.0, 5.0)
                    else:
                        wait = (2**attempt) * 3 + random.random()
                    print(
                        f"[{position}/{total}] {video_id}: {type(error).__name__}; "
                        f"retrying in {wait:.1f}s"
                    )
                    time.sleep(wait)
                    continue
                break
            except Exception as error:
                last_error = error
                if attempt < retries:
                    wait = (2**attempt) * 3 + random.random()
                    print(
                        f"[{position}/{total}] {video_id}: {type(error).__name__}; "
                        f"retrying in {wait:.1f}s"
                    )
                    time.sleep(wait)
                    continue
                break

        if last_error is not None and state.get(video_id, {}).get("status") != "downloaded":
            rate_limited = type(last_error).__name__ in {"IpBlocked", "RequestBlocked"}
            state[video_id] = {
                "status": "rate_limited" if rate_limited else "unavailable",
                "language": "",
                "language_code": "",
                "is_generated": "",
                "translated_to_english": "",
                "snippet_count": 0,
                "text_file": "",
                "json_file": "",
                "error_type": type(last_error).__name__,
                "error": compact_error(last_error),
            }
            print(
                f"[{position}/{total}] {video_id}: "
                f"{'rate limited' if rate_limited else 'unavailable'} "
                f"({type(last_error).__name__})"
            )

        atomic_json(state_path, state)
        save_index(output_dir, uploads, state)
        if last_error is not None and type(last_error).__name__ in {
            "IpBlocked",
            "RequestBlocked",
        }:
            print("Pausing run because YouTube is still rate limiting transcript requests.")
            return
        time.sleep(max(0.0, delay + random.uniform(0.0, delay * 0.35)))

    save_index(output_dir, uploads, state)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default=DEFAULT_CHANNEL)
    parser.add_argument("--output", type=Path, default=Path("jasonfladlien_transcripts"))
    parser.add_argument("--delay", type=float, default=120.0)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument(
        "--types",
        nargs="+",
        choices=("video", "short", "stream"),
        default=("video",),
        help="Upload types to export (default: standard videos only).",
    )
    parser.add_argument(
        "--inventory",
        type=Path,
        help="Reuse an existing uploads JSON file instead of querying channel tabs.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    uploads_path = args.output / "uploads.json"
    if args.inventory:
        uploads = json.loads(args.inventory.read_text(encoding="utf-8"))
    elif uploads_path.exists():
        uploads = json.loads(uploads_path.read_text(encoding="utf-8"))
        print(f"Reusing inventory with {len(uploads)} uploads")
    else:
        uploads = enumerate_uploads(args.channel)
        atomic_json(uploads_path, uploads)
        print(f"Saved inventory with {len(uploads)} unique uploads")

    uploads = [upload for upload in uploads if upload.get("upload_type") in args.types]
    print(f"Selected {len(uploads)} uploads with types: {', '.join(args.types)}")

    export_transcripts(uploads, args.output, args.delay, args.retries)
    print(f"Finished. See {args.output / 'index.csv'}")


if __name__ == "__main__":
    main()
