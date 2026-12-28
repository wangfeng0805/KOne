"""Short-lived local paths for authorized bytes and consumers that require a file."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi.responses import FileResponse


@contextmanager
def temporary_path(data: bytes, suffix: str = ""):
    with NamedTemporaryFile(suffix=suffix) as f:
        f.write(data)
        f.flush()
        yield Path(f.name)


class _PrivateFileResponse(FileResponse):
    """Keep Starlette's range handling, including 416 and multipart requests."""

    def __init__(self, data: bytes, **kwargs):
        self._file = NamedTemporaryFile()
        try:
            self._file.write(data)
            self._file.flush()
            super().__init__(self._file.name, **kwargs)
            self.headers["etag"] = '"' + sha256(data).hexdigest() + '"'
        except BaseException:
            self._file.close()
            raise

    async def __call__(self, scope, receive, send):
        # A background callback alone does not run for invalid ranges or disconnects.
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._file.close()


def private_file_response(data: bytes, *, media_type: str, headers: dict, filename: str | None = None,
                          content_disposition_type: str = "attachment") -> FileResponse:
    return _PrivateFileResponse(data, media_type=media_type, headers=headers, filename=filename,
                                content_disposition_type=content_disposition_type)
