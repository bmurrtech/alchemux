"""Offline mocked seam tests for S3Uploader and GCPUploader.

Verifies configuration gating, upload calls, public URL formatting, error
handling, and temporary credential cleanup without requiring live cloud buckets
or real credentials.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

from botocore.exceptions import ClientError

from app.services import gcp_upload, s3_upload


class _FakeConfig:
    def __init__(self, values: dict[str, Any]) -> None:
        self._values = values

    def get(self, key: str, default: Any = None) -> Any:
        return self._values.get(key, default)


def test_s3_uploader_rejects_unconfigured_or_empty_file(tmp_path: Path) -> None:
    unconfigured = s3_upload.S3Uploader(_FakeConfig({}))
    assert unconfigured.is_configured() is False
    ok, msg = unconfigured.upload(str(tmp_path / "a.mp3"), "a.mp3", "youtube")
    assert ok is False
    assert "not configured" in (msg or "").lower()

    empty_file = tmp_path / "empty.mp3"
    empty_file.write_bytes(b"")
    configured = s3_upload.S3Uploader(
        _FakeConfig(
            {
                "storage.s3.endpoint": "s3.example.invalid",
                "storage.s3.bucket": "alchemux-test",
                "storage.s3.ssl": True,
                "S3_ACCESS_KEY": "AKIA_FAKE",
                "S3_SECRET_KEY": "SECRET_FAKE",
            }
        )
    )
    assert configured.is_configured() is True
    ok, msg = configured.upload(str(empty_file), "empty.mp3", "youtube")
    assert ok is False
    assert "empty" in (msg or "").lower()


def test_s3_uploader_uploads_new_object_and_formats_public_url(
    tmp_path: Path, monkeypatch
) -> None:
    media = tmp_path / "track.flac"
    media.write_bytes(b"fLaC-fake-audio")
    uploaded: list[dict[str, Any]] = []

    class _FakeS3Client:
        def head_object(self, **_kwargs: Any) -> None:
            raise ClientError(
                {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
            )

        def upload_file(
            self,
            filename: str,
            bucket: str,
            key: str,
            ExtraArgs: dict[str, Any] | None = None,
        ) -> None:
            uploaded.append(
                {
                    "filename": filename,
                    "bucket": bucket,
                    "key": key,
                    "extra": ExtraArgs or {},
                }
            )

    monkeypatch.setattr(s3_upload.boto3, "client", lambda *_a, **_kw: _FakeS3Client())
    uploader = s3_upload.S3Uploader(
        _FakeConfig(
            {
                "storage.s3.endpoint": "s3.example.invalid",
                "storage.s3.bucket": "alchemux-test",
                "storage.s3.ssl": True,
                "S3_ACCESS_KEY": "AKIA_FAKE",
                "S3_SECRET_KEY": "SECRET_FAKE",
            }
        )
    )
    ok, url = uploader.upload(str(media), "track.flac", "youtube")
    assert ok is True
    assert url == "https://s3.example.invalid/alchemux-test/track.flac"
    assert len(uploaded) == 1
    assert uploaded[0]["extra"]["ContentType"] == "audio/flac"
    assert uploaded[0]["extra"]["Metadata"]["source_type"] == "youtube"


def test_s3_uploader_short_circuits_when_object_exists(
    tmp_path: Path, monkeypatch
) -> None:
    media = tmp_path / "existing.mp3"
    media.write_bytes(b"ID3-fake")
    upload_called = False

    class _FakeS3Client:
        def head_object(self, **_kwargs: Any) -> dict[str, Any]:
            return {"ContentLength": 8}

        def upload_file(self, *_a: Any, **_kw: Any) -> None:
            nonlocal upload_called
            upload_called = True

    monkeypatch.setattr(s3_upload.boto3, "client", lambda *_a, **_kw: _FakeS3Client())
    uploader = s3_upload.S3Uploader(
        _FakeConfig(
            {
                "storage.s3.endpoint": "https://cdn.example.invalid",
                "storage.s3.bucket": "media",
                "storage.s3.ssl": True,
                "S3_ACCESS_KEY": "AKIA_FAKE",
                "S3_SECRET_KEY": "SECRET_FAKE",
            }
        )
    )
    ok, url = uploader.upload(str(media), "existing.mp3", "youtube")
    assert ok is True
    assert url == "https://cdn.example.invalid/media/existing.mp3"
    assert upload_called is False


def test_gcp_uploader_uploads_and_cleans_up_temp_credentials(
    tmp_path: Path, monkeypatch
) -> None:
    media = tmp_path / "clip.mp3"
    media.write_bytes(b"ID3-fake")
    fake_sa_b64 = base64.b64encode(
        json.dumps({"type": "service_account", "project_id": "test"}).encode("utf-8")
    ).decode("ascii")
    observed_creds_paths: list[Path] = []
    blob_calls: list[str] = []

    class _FakeBlob:
        def __init__(self, name: str) -> None:
            self.name = name
            self.metadata: dict[str, str] | None = None

        def exists(self) -> bool:
            return False

        def upload_from_filename(self, path: str) -> None:
            blob_calls.append(f"upload:{Path(path).name}")

        def patch(self) -> None:
            blob_calls.append("patch")

        def make_public(self) -> None:
            blob_calls.append("make_public")

    class _FakeBucket:
        def blob(self, name: str) -> _FakeBlob:
            return _FakeBlob(name)

    class _FakeStorageClient:
        def __init__(self) -> None:
            creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
            assert creds
            observed_creds_paths.append(Path(creds))
            assert Path(creds).is_file()

        def bucket(self, _name: str) -> _FakeBucket:
            return _FakeBucket()

    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.setattr(gcp_upload.storage, "Client", _FakeStorageClient)
    uploader = gcp_upload.GCPUploader(
        _FakeConfig(
            {
                "storage.gcp.bucket": "alchemux-gcp-test",
                "GCP_SA_KEY_BASE64": fake_sa_b64,
            }
        )
    )
    assert uploader.is_configured() is True
    ok, url = uploader.upload(str(media), "folder/clip.mp3", "youtube")
    assert ok is True
    assert url == "https://storage.googleapis.com/alchemux-gcp-test/folder/clip.mp3"
    assert blob_calls == ["upload:clip.mp3", "patch", "make_public"]
    assert len(observed_creds_paths) == 1
    assert not observed_creds_paths[0].exists()
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in os.environ
