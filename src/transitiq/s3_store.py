"""Small S3 helpers shared by the TransitIQ AWS jobs."""

import base64
import hashlib
from urllib.parse import urlsplit


def split_s3_uri(uri: str) -> tuple[str, str]:
    """Separate s3://bucket/key into the bucket and object key."""
    parts = urlsplit(uri)
    if parts.scheme != "s3" or not parts.netloc or not parts.path.strip("/"):
        raise ValueError("Expected an S3 URI such as s3://bucket/folder/file")
    return parts.netloc, parts.path.lstrip("/")


def s3_client(profile: str, region: str):
    """Use the named local AWS profile; never put credentials in code."""
    import boto3

    return boto3.Session(profile_name=profile, region_name=region).client("s3")


def read_bytes(client, bucket: str, key: str) -> bytes:
    """Read one known object, rather than scanning the bucket."""
    response = client.get_object(Bucket=bucket, Key=key)
    return response["Body"].read()


def put_immutable(client, bucket: str, key: str, body: bytes, content_type: str) -> bool:
    """Write once; a retry succeeds only when the existing bytes are identical."""
    from botocore.exceptions import ClientError

    checksum = base64.b64encode(hashlib.sha256(body).digest()).decode("ascii")
    try:
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=body,
            ContentType=content_type,
            ChecksumSHA256=checksum,
            IfNoneMatch="*",
        )
        return True
    except ClientError as error:
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status != 412:
            raise
        if read_bytes(client, bucket, key) != body:
            raise ValueError(f"An S3 object already exists with different bytes: {key}") from error
        return False
