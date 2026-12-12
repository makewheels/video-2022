"""Signed delivery decision with callbacks at verification and redirect preparation."""

from collections.abc import Callable
from dataclasses import dataclass

from video_serverless.ports.file_access import FileRedirectKeys, FileRedirectResult, FileRedirectUrls
from video_serverless.ports.playback_signatures import AccessClaim, AccessSignatures


@dataclass(frozen=True)
class FileRedirects:
    keys: FileRedirectKeys
    urls: FileRedirectUrls
    signatures: AccessSignatures

    def get(self, claim: AccessClaim, signature: str | None, *,
            on_verified: Callable[[], None] | None = None,
            on_redirect: Callable[[str], None] | None = None) -> FileRedirectResult:
        if not self.signatures.timestamp_valid(claim.timestamp):
            return FileRedirectResult(error_code=35, detail="文件访问签名已过期")
        if not self.signatures.verify(claim, signature):
            return FileRedirectResult(error_code=35)
        if on_verified is not None:
            on_verified()
        key = self.keys.key_for_file(claim.file_id)
        if key is None:
            return FileRedirectResult(error_code=31)
        url = self.urls.sign(key, 3 * 60 * 60)
        if on_redirect is not None:
            on_redirect(key)
        return FileRedirectResult(url=url)
