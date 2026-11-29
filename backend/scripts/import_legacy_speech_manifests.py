"""Import legacy JSON speech manifests into the persistent speech tables.

The old implementation stored recordings as object-storage manifests under
``speech/private/<owner>/<recording>/manifest.json``. This script is idempotent
and never deletes legacy objects. Run with ``--apply`` to write rows; the default
is a dry run that only reports what would be imported.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from backend.core.db.session import SessionLocal
from backend.core.storage import ObjectStorageError, object_storage
from backend.modules.speech.models import (
    SpeechAudioAsset,
    SpeechRecording,
    SpeechSegment,
    SpeechTranscript,
)

LEGACY_PREFIX = "speech/private/"


async def _import_manifest(db, manifest_key: str, *, apply: bool) -> str:
    raw = await object_storage.download_bytes(manifest_key)
    try:
        manifest = json.loads(raw)
    except (ValueError, UnicodeError):
        return f"skip invalid-json {manifest_key}"
    if not isinstance(manifest, dict):
        return f"skip invalid-manifest {manifest_key}"
    recording_id = str(manifest.get("recording_id") or "")
    owner_id = str(manifest.get("owner_id") or "")
    if not recording_id or not owner_id:
        return f"skip missing-ids {manifest_key}"
    existing = await db.get(SpeechRecording, recording_id)
    if existing is not None:
        return f"skip exists {recording_id}"
    if not apply:
        return f"would import {recording_id}"

    recording = SpeechRecording(
        id=recording_id,
        user_id=owner_id,
        organization_id=manifest.get("organization_id"),
        mode="dictation",
        source="upload",
        title=None,
        status="completed",
        language=(manifest.get("transcript") or {}).get("language"),
        retention="standard",
        metadata_json={"legacy_manifest": manifest_key},
    )
    db.add(recording)
    audio = manifest.get("audio") or {}
    if audio.get("object_key"):
        db.add(
            SpeechAudioAsset(
                recording_id=recording.id,
                track_id="track-0",
                sequence=0,
                object_key=str(audio["object_key"]),
                content_type=str(audio.get("content_type") or "audio/webm"),
                size_bytes=int(audio.get("size_bytes") or 0),
                sha256=str(audio.get("sha256") or ""),
                duration_ms=round(float(audio.get("duration_seconds") or 0) * 1000),
                codec=audio.get("codec"),
                channels=audio.get("channels"),
                sample_rate=audio.get("sample_rate"),
                is_original=True,
            )
        )
    transcript_payload = manifest.get("transcript")
    if isinstance(transcript_payload, dict) and transcript_payload.get("text"):
        transcript = SpeechTranscript(
            recording_id=recording.id,
            version=1,
            kind="original",
            status="final",
            text=str(transcript_payload.get("text") or ""),
            language=transcript_payload.get("language"),
            provider=transcript_payload.get("provider"),
            model=transcript_payload.get("model"),
            revision=1,
        )
        db.add(transcript)
        await db.flush()
        for index, segment in enumerate(transcript_payload.get("segments") or []):
            db.add(
                SpeechSegment(
                    transcript_id=transcript.id,
                    sequence=index,
                    start_ms=int(segment.get("start_ms") or 0),
                    end_ms=int(segment.get("end_ms") or 0),
                    text=str(segment.get("text") or ""),
                    speaker_id=segment.get("speaker_id"),
                    language=segment.get("language"),
                    words_json=list(segment.get("words") or []),
                )
            )
    await db.commit()
    return f"imported {recording_id}"


async def _run(*, apply: bool) -> int:
    if not object_storage.is_configured:
        print("Object storage is not configured.", file=sys.stderr)
        return 2
    try:
        keys = await asyncio.to_thread(object_storage.list_object_keys_sync, LEGACY_PREFIX)
    except ObjectStorageError as exc:
        print(f"Could not list legacy objects: {exc}", file=sys.stderr)
        return 2
    manifests = [key for key in keys if key.endswith("/manifest.json")]
    imported = 0
    async with SessionLocal() as db:
        for key in manifests:
            try:
                message = await _import_manifest(db, key, apply=apply)
            except Exception as exc:
                await db.rollback()
                message = f"failed {key}: {type(exc).__name__}"
            print(message)
            if message.startswith("imported"):
                imported += 1
    print(f"Scanned {len(manifests)} manifests; imported {imported}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write imported rows. Without this flag the script is a dry run.",
    )
    args = parser.parse_args()
    return asyncio.run(_run(apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
