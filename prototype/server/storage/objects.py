# SPDX-License-Identifier: AGPL-3.0-or-later
"""The object store adapter — an S3-shaped interface over files.

    store.put(key, data, content_type=None) -> ObjectInfo
    store.get(key) -> bytes
    store.open(key) -> binary file object (stream large files)
    store.head(key) -> ObjectInfo | None
    store.exists(key) -> bool
    store.delete(key) -> None
    store.list(prefix="") -> list[ObjectInfo]
    store.url(key, expires=3600) -> str     (file:// locally, presigned https on S3)

Keys are S3-style: "films/the-count/keyframes/s02_v1.png". No leading slash, no "..".

Backends (config.json -> storage.objects.backend):
    "local"  a folder on disk: <root>/<bucket>/<key>     (default: data/objects/studio)
    "s3"     AWS S3 or anything S3-compatible (Cloudflare R2, MinIO, Backblaze B2,
             DigitalOcean Spaces) via endpoint_url. Needs `pip install boto3`.
Credentials for s3 come from the standard AWS env vars / profile — never from config.json.
"""
import dataclasses, datetime, hashlib, io, mimetypes, os, pathlib, tempfile

_BACKENDS: dict[str, type["ObjectStore"]] = {}


@dataclasses.dataclass
class ObjectInfo:
    key: str
    size: int
    content_type: str
    etag: str
    modified: str


def register(name):
    def deco(cls):
        _BACKENDS[name] = cls
        return cls
    return deco


def open_object_store(cfg: dict, base: pathlib.Path) -> "ObjectStore":
    name = cfg.get("backend", "local")
    cls = _BACKENDS.get(name)
    if cls is None:
        raise ValueError(f"no object store backend '{name}' (known: {sorted(_BACKENDS)})")
    return cls(cfg, base)


def check_key(key: str) -> str:
    if not key or key.startswith("/") or "\\" in key or "\0" in key:
        raise ValueError(f"bad object key: {key!r}")
    if any(part in ("", ".", "..") for part in key.split("/")):
        raise ValueError(f"bad object key: {key!r}")
    return key


def guess_type(key: str) -> str:
    return mimetypes.guess_type(key)[0] or "application/octet-stream"


class ObjectStore:
    def __init__(self, cfg: dict, base: pathlib.Path):
        self.cfg = cfg
        self.bucket = cfg.get("bucket", "studio")
        self.prefix = (cfg.get("prefix") or "").strip("/")

    def _k(self, key: str) -> str:
        check_key(key)
        return f"{self.prefix}/{key}" if self.prefix else key

    def put(self, key, data: bytes, content_type=None) -> ObjectInfo: raise NotImplementedError
    def get(self, key) -> bytes: raise NotImplementedError
    def open(self, key): raise NotImplementedError
    def head(self, key) -> ObjectInfo | None: raise NotImplementedError
    def delete(self, key) -> None: raise NotImplementedError
    def list(self, prefix="") -> list[ObjectInfo]: raise NotImplementedError
    def url(self, key, expires=3600) -> str: raise NotImplementedError
    def describe(self) -> dict: raise NotImplementedError

    def exists(self, key) -> bool:
        return self.head(key) is not None

    def put_file(self, key, path, content_type=None) -> ObjectInfo:
        return self.put(key, pathlib.Path(path).read_bytes(), content_type)


@register("local")
class LocalObjectStore(ObjectStore):
    """Files under <root>/<bucket>/. Content type is kept in a sidecar so it round-trips."""

    def __init__(self, cfg, base):
        super().__init__(cfg, base)
        root = pathlib.Path(cfg.get("root") or "data/objects")
        self.dir = (root if root.is_absolute() else base / root) / self.bucket
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, key) -> pathlib.Path:
        p = (self.dir / self._k(key)).resolve()
        if self.dir.resolve() not in p.parents:
            raise ValueError(f"bad object key: {key!r}")
        return p

    @staticmethod
    def _meta(p: pathlib.Path) -> pathlib.Path:
        return p.with_name(p.name + ".meta")

    def _info(self, key, p) -> ObjectInfo:
        st = p.stat()
        m = self._meta(p)
        ctype = m.read_text().strip() if m.exists() else guess_type(key)
        etag = hashlib.md5(p.read_bytes()).hexdigest()
        mod = datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc).isoformat()
        return ObjectInfo(key, st.st_size, ctype, etag, mod)

    def put(self, key, data, content_type=None):
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".up-")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, p)  # readers never see half a file
        self._meta(p).write_text(content_type or guess_type(key))
        return self._info(key, p)

    def get(self, key):
        p = self._path(key)
        if not p.is_file():
            raise KeyError(key)
        return p.read_bytes()

    def open(self, key):
        p = self._path(key)
        if not p.is_file():
            raise KeyError(key)
        return p.open("rb")

    def head(self, key):
        p = self._path(key)
        return self._info(key, p) if p.is_file() else None

    def delete(self, key):
        p = self._path(key)
        p.unlink(missing_ok=True)
        self._meta(p).unlink(missing_ok=True)

    def list(self, prefix=""):
        base = self.dir / self.prefix if self.prefix else self.dir
        out = []
        for p in sorted(base.rglob("*")):
            if p.is_file() and not p.name.endswith(".meta") and not p.name.startswith(".up-"):
                key = p.relative_to(base).as_posix()
                if key.startswith(prefix):
                    out.append(self._info(key, p))
        return out

    def url(self, key, expires=3600):
        return self._path(key).as_uri()

    def describe(self):
        return {"backend": "local", "path": str(self.dir)}


@register("s3")
class S3ObjectStore(ObjectStore):
    def __init__(self, cfg, base):
        super().__init__(cfg, base)
        try:
            import boto3
        except ImportError as e:
            raise RuntimeError("the s3 backend needs `pip install boto3`") from e
        self.client = boto3.client("s3", endpoint_url=cfg.get("endpoint_url") or None,
                                   region_name=cfg.get("region") or None)

    def _info(self, key, h) -> ObjectInfo:
        return ObjectInfo(key, h.get("ContentLength", h.get("Size", 0)),
                          h.get("ContentType", guess_type(key)), h.get("ETag", "").strip('"'),
                          h["LastModified"].isoformat())

    def _missing(self, e) -> bool:
        return e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound")

    def put(self, key, data, content_type=None):
        self.client.put_object(Bucket=self.bucket, Key=self._k(key), Body=data,
                               ContentType=content_type or guess_type(key))
        return self.head(key)

    def get(self, key):
        return self.open(key).read()

    def open(self, key):
        from botocore.exceptions import ClientError
        try:
            return self.client.get_object(Bucket=self.bucket, Key=self._k(key))["Body"]
        except ClientError as e:
            if self._missing(e):
                raise KeyError(key) from e
            raise

    def head(self, key):
        from botocore.exceptions import ClientError
        try:
            return self._info(key, self.client.head_object(Bucket=self.bucket, Key=self._k(key)))
        except ClientError as e:
            if self._missing(e):
                return None
            raise

    def delete(self, key):
        self.client.delete_object(Bucket=self.bucket, Key=self._k(key))

    def list(self, prefix=""):
        full = self._k(prefix) if prefix else (self.prefix + "/" if self.prefix else "")
        out, cut = [], len(self.prefix) + 1 if self.prefix else 0
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=full):
            for o in page.get("Contents", []):
                out.append(self._info(o["Key"][cut:], o))
        return out

    def url(self, key, expires=3600):
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": self._k(key)}, ExpiresIn=expires)

    def describe(self):
        return {"backend": "s3", "bucket": self.bucket,
                "endpoint": self.cfg.get("endpoint_url") or "aws", "prefix": self.prefix}
