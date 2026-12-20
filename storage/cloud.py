"""Optional S3 storage for small, private synthetic demo collections."""

import os
import re
from contextlib import closing, contextmanager
from heapq import nlargest
from threading import Lock
from uuid import UUID

MAX_BYTES = 256 * 1024
MODE = os.getenv("REPROX_STORAGE_BACKEND", "local").strip().lower()
if MODE not in {"local", "s3"}:
    raise RuntimeError("REPROX_STORAGE_BACKEND must be local or s3")


class CloudError(OSError):
    """Messages here are fixed strings safe to return to the local dashboard."""


@contextmanager
def aws_errors():
    from botocore.exceptions import ClientError

    try:
        yield
    except CloudError:
        raise
    except Exception as exc:
        code = exc.response["Error"]["Code"] if isinstance(exc, ClientError) else type(exc).__name__
        if code == "NoSuchKey":
            raise FileNotFoundError("Record missing") from None
        if code in {"AccessDenied", "Forbidden", "403"}:
            raise CloudError("S3 access denied. Check bucket permissions.") from None
        if code in {"ExpiredToken", "ExpiredTokenException", "InvalidToken", "InvalidAccessKeyId",
                    "NoCredentialsError", "TokenRetrievalError", "CredentialRetrievalError",
                    "LoginRefreshRequired", "ProfileNotFound", "UnauthorizedSSOTokenError"}:
            raise CloudError("AWS authentication unavailable. Renew the profile login.") from None
        if code == "NoSuchBucket":
            raise CloudError("Configured S3 bucket not found.") from None
        raise CloudError("S3 unavailable. Check the region, login and connection.") from None


class Connection:
    def __init__(self, bucket, client=None):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
            raise RuntimeError("Set REPROX_S3_BUCKET to a private bucket name (letters, digits, hyphens)")
        self.args = {"Bucket": bucket}
        self._client = client
        self._lock = Lock()

    @property
    def client(self):
        with self._lock:
            if self._client is None:
                self._connect()
            return self._client

    def _connect(self):
        import boto3
        from botocore.config import Config

        session = boto3.Session(profile_name=os.getenv("AWS_PROFILE", "reprox"))
        region = os.getenv("AWS_REGION") or session.region_name
        if not region:
            raise CloudError("Configure the project region on the AWS profile.")
        credentials = session.get_credentials()
        if not credentials or not credentials.get_frozen_credentials().token:
            raise CloudError("Temporary AWS profile credentials are required.")
        config = Config(region_name=region, connect_timeout=3, read_timeout=6,
                        retries={"total_max_attempts": 2}, ignore_configured_endpoint_urls=True)
        identity = session.client("sts", config=config).get_caller_identity()
        self.args["ExpectedBucketOwner"] = identity["Account"]
        client = session.client("s3", config=config)
        public = client.get_public_access_block(**self.args)["PublicAccessBlockConfiguration"]
        rules = client.get_bucket_ownership_controls(**self.args)["OwnershipControls"]["Rules"]
        if not all(public.get(k) for k in ("BlockPublicAcls", "IgnorePublicAcls",
                                           "BlockPublicPolicy", "RestrictPublicBuckets")) or (
                rules[0]["ObjectOwnership"] != "BucketOwnerEnforced"):
            raise CloudError("S3 requires blocked public access and disabled ACLs.")
        self._client = client

    def probe(self):
        with aws_errors():
            self.client.list_objects_v2(**self.args, Prefix="incidents/", MaxKeys=1)


connection = Connection(os.getenv("REPROX_S3_BUCKET", "")) if MODE == "s3" else None


class S3Store:
    def __init__(self, connection, prefix, model, summary=lambda record: record):
        self.connection = connection
        self.prefix = prefix + "/"
        self.id_field = {"incidents": "request_id", "experiments": "experiment_id",
                         "verifications": "verification_id"}[prefix]
        self.model = model
        self.summary = summary

    def key(self, identifier):
        return f"{self.prefix}{UUID(str(identifier))}.json"

    def save(self, record):
        data = record.model_dump()
        if self.id_field != "request_id":
            data["persisted"] = True
        validated = self.model.model_validate(data)
        if validated.timestamp.utcoffset() is None:
            raise ValueError("Missing timezone")
        raw = validated.model_dump_json().encode()
        if len(raw) > MAX_BYTES:
            raise ValueError("Record exceeds storage size limit")
        key = self.key(getattr(validated, self.id_field))
        with aws_errors():
            self.connection.client.put_object(
                **self.connection.args, Key=key, Body=raw, ContentType="application/json",
                StorageClass="STANDARD", ServerSideEncryption="AES256", IfNoneMatch="*",
            )

    def get(self, identifier):
        key = self.key(identifier)
        with aws_errors():
            obj = self.connection.client.get_object(**self.connection.args, Key=key)
            with closing(obj["Body"]) as body:
                raw = body.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or len(raw) != obj["ContentLength"]:
            raise ValueError("Invalid record size")
        record = self.model.model_validate_json(raw)
        if self.key(getattr(record, self.id_field)) != key or record.timestamp.utcoffset() is None:
            raise ValueError("Invalid record identity or timestamp")
        return record

    def _records(self):
        # UUID keys are unrelated to capture time. Select by validated timestamps.
        token = None
        while True:
            params = {"ContinuationToken": token} if token else {}
            with aws_errors():
                page = self.connection.client.list_objects_v2(
                    **self.connection.args, Prefix=self.prefix, MaxKeys=100, **params)
            for entry in page.get("Contents", []):
                key = entry["Key"]
                if not key.endswith(".json") or entry.get("Size", 0) > MAX_BYTES:
                    continue
                try:
                    identifier = UUID(key.removeprefix(self.prefix)[:-5])
                    if self.key(identifier) == key:
                        yield self.summary(self.get(identifier))
                except (ValueError, FileNotFoundError):
                    continue
            if not page.get("IsTruncated"):
                return
            following = page.get("NextContinuationToken")
            if not following or following == token:
                raise CloudError("Incomplete S3 listing.")
            token = following

    def list(self, limit=20):
        return nlargest(min(limit, 100), self._records(), key=lambda record: record.timestamp)
