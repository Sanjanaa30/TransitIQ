"""Upload checked pilot files to ADLS without replacing different content."""

from __future__ import annotations

from datetime import datetime, timezone
import re


ACCOUNT = "transitiqdl20263847"
FILE_SYSTEM = "transitiq"


def run_date(manifest: dict) -> str:
    """Get the UTC collection date and check it against the run ID."""
    run_id = manifest.get("run_id")
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", run_id):
        raise ValueError("Manifest has an invalid pilot run ID")
    try:
        retrieved = datetime.fromisoformat(manifest["retrieved_at_utc"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Manifest has an invalid retrieval time") from exc
    if retrieved.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError("Retrieval time must be in UTC")
    if retrieved.strftime("%Y%m%dT%H%M%SZ") != run_id[:16]:
        raise ValueError("Retrieval time and run ID disagree")
    return retrieved.date().isoformat()


def upload_files(
    remote_folder: str,
    files: list[tuple[str, bytes]],
    account: str = ACCOUNT,
    file_system: str = FILE_SYSTEM,
) -> None:
    """Sign in as the user, create the run folder, then upload each file once."""
    # Import Azure packages only when the user actually requests an upload.
    from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
    from azure.identity import InteractiveBrowserCredential
    from azure.storage.filedatalake import DataLakeServiceClient

    # The browser sign-in supplies a short-lived token; no key is saved in code.
    with InteractiveBrowserCredential() as credential:
        service = DataLakeServiceClient(
            account_url=f"https://{account}.dfs.core.windows.net",
            credential=credential,
        )
        lake = service.get_file_system_client(file_system)

        # ADLS needs each parent directory before a new file can be created.
        parts = remote_folder.split("/")
        for length in range(1, len(parts) + 1):
            directory = lake.get_directory_client("/".join(parts[:length]))
            try:
                directory.create_directory()
            except ResourceExistsError:
                pass

        # A matching file makes retries safe; a different file stops the run.
        for name, body in files:
            remote_file = lake.get_file_client(f"{remote_folder}/{name}")
            try:
                existing = remote_file.download_file().readall()
            except ResourceNotFoundError:
                existing = None

            if existing is not None:
                if existing != body:
                    raise ValueError(f"ADLS already has different content: {name}")
                print(f"Already present and identical: {name}")
                continue

            remote_file.upload_data(body, overwrite=True, if_none_match="*")
            if remote_file.download_file().readall() != body:
                raise ValueError(f"ADLS readback differs: {name}")
            print(f"Uploaded: {name} ({len(body)} bytes)")
