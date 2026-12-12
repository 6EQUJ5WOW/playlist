#!/usr/bin/env python3
"""Create a fail-closed afterlife scoring snapshot when sources are unavailable.

This exporter deliberately does not infer a match or a criterion from a title.
Rows remain review until verified source evidence is supplied by a future
research-enabled run.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


FIELDS = [
    "Title",
    "Artist",
    "Album",
    "mbid",
    "match_confidence",
    "C1_charted",
    "C1_detail",
    "C2_covered_sampled",
    "C2_detail",
    "C3_media",
    "C3_detail",
    "C4_reappraised",
    "C4_detail",
    "lastfm_listeners",
    "ratio_to_artist_top",
    "evidence_urls",
    "verdict",
]

SOURCE_NAMES = [
    "MusicBrainz recording/work lookup",
    "Chart sources (Wikipedia, Wikidata, Official Charts, Billboard)",
    "Cover/sample sources (MusicBrainz, SecondHandSongs, WhoSampled)",
    "Media-use sources (Wikipedia, TuneFind, IMDb)",
    "Retrospective sources (Wikipedia, AllMusic, RYM, music publications)",
    "Last.fm track.getInfo",
]


def read_tracks(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"Title", "Artist", "Album"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"{path} must contain columns: {', '.join(sorted(required))}")
        return [
            {name: (row.get(name) or "").strip() for name in ("Title", "Artist", "Album")}
            for row in reader
        ]


def cache_unavailable_run(
    cache_path: Path, tracks: list[dict[str, str]], reason: str
) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(cache_path) as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS source_status (
                source TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                reason TEXT NOT NULL,
                checked_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS track_results (
                row_number INTEGER PRIMARY KEY,
                input_json TEXT NOT NULL,
                result_json TEXT NOT NULL,
                checked_at TEXT NOT NULL
            );
            """
        )
        checked_at = datetime.now(timezone.utc).isoformat()
        db.executemany(
            """
            INSERT INTO source_status(source, status, reason, checked_at)
            VALUES (?, 'unavailable', ?, ?)
            ON CONFLICT(source) DO UPDATE SET
                status=excluded.status,
                reason=excluded.reason,
                checked_at=excluded.checked_at
            """,
            [(name, reason, checked_at) for name in SOURCE_NAMES],
        )
        db.executemany(
            """
            INSERT INTO track_results(row_number, input_json, result_json, checked_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(row_number) DO UPDATE SET
                input_json=excluded.input_json,
                result_json=excluded.result_json,
                checked_at=excluded.checked_at
            """,
            [
                (
                    index,
                    json.dumps(track, ensure_ascii=False),
                    json.dumps(
                        {
                            "mbid": "",
                            "match_confidence": "low",
                            "verdict": "review",
                            "reason": reason,
                        },
                        ensure_ascii=False,
                    ),
                    checked_at,
                )
                for index, track in enumerate(tracks, start=1)
            ],
        )


def make_result(track: dict[str, str], reason: str) -> dict[str, str]:
    pending = f"manual_check: source not reached; {reason}"
    return {
        **track,
        "mbid": "",
        "match_confidence": "low",
        "C1_charted": "manual_check",
        "C1_detail": pending,
        "C2_covered_sampled": "manual_check",
        "C2_detail": pending,
        "C3_media": "manual_check",
        "C3_detail": pending,
        "C4_reappraised": "manual_check",
        "C4_detail": pending,
        "lastfm_listeners": "",
        "ratio_to_artist_top": "",
        "evidence_urls": "",
        "verdict": "review",
    }


def write_report(
    path: Path,
    tracks: list[dict[str, str]],
    reason: str,
    seed: int,
) -> None:
    review_sample = random.Random(seed).sample(tracks, min(20, len(tracks)))
    lines = [
        "# Afterlife scoring run report",
        "",
        f"- Input rows: {len(tracks)}",
        f"- keep: 0",
        f"- review: {len(tracks)}",
        f"- cut: 0",
        f"- Run limitation: {reason}",
        "",
        "## Source coverage",
        "",
        "| Source group | Verified hits | Evaluated rows | Status |",
        "|---|---:|---:|---|",
    ]
    lines.extend(
        f"| {name} | 0 | 0 | unavailable; no source results retrieved |"
        for name in SOURCE_NAMES
    )
    lines.extend(
        [
            "",
            "A hit rate is not reported: the sources were not reached, so zero hits "
            "must not be interpreted as negative findings. No row was eligible for "
            "a cut, and no MBID or evidence URL was fabricated.",
            "",
            "## Random review sample",
            "",
            f"Deterministic sample seed: `{seed}`. Each row is review because the "
            "recording/work match and all evidence sources remain unverified.",
            "",
        ]
    )
    for index, track in enumerate(review_sample, start=1):
        lines.append(
            f"{index}. **{track['Title']}** — {track['Artist']} "
            f"(*{track['Album']}*): review — {reason}; match confidence low."
        )
    lines.extend(["", "## Cut sample", "", "No cuts; source coverage was unavailable.", ""])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Input CSV")
    parser.add_argument("--output", type=Path, default=Path("scored.csv"))
    parser.add_argument("--report", type=Path, default=Path("afterlife_report.md"))
    parser.add_argument(
        "--cache",
        type=Path,
        default=Path("afterlife_cache.sqlite3"),
        help="SQLite run-state cache",
    )
    parser.add_argument(
        "--reason",
        default=(
            "MusicBrainz API probe failed DNS resolution; remaining external "
            "sources were not reached in this run"
        ),
        help="Why evidence sources were unavailable in this run",
    )
    parser.add_argument("--seed", type=int, default=1977, help="Review sample seed")
    args = parser.parse_args()

    tracks = read_tracks(args.input)
    cache_unavailable_run(args.cache, tracks, args.reason)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(make_result(track, args.reason) for track in tracks)
    write_report(args.report, tracks, args.reason, args.seed)
    print(f"Wrote {len(tracks)} fail-closed review rows to {args.output}")
    print(f"Run-state cache: {args.cache}")
    print(f"Run report: {args.report}")


if __name__ == "__main__":
    main()
