"""Protected read-only metadata route, including journal-free error handling."""

from dataclasses import dataclass

from video_serverless.business.object_metadata import MetadataError, VideoObjectMetadata
from video_serverless.business.request_identity import IdentityResolver
from video_serverless.http import Response
from video_serverless.request_cycle import CycleResult, _unauthorized, unknown_error_response
from video_serverless.user_application import _parameter

METADATA_PATH = "/file/getOssObjectMetadataByKey"


@dataclass(frozen=True)
class ObjectMetadataApplication:
    metadata: VideoObjectMetadata
    identities: IdentityResolver

    def dispatch(self, request):
        try:
            identity = self.identities.resolve(request)
            if identity.user_id is None:
                response = _unauthorized()
            elif request.method == "OPTIONS":
                response = Response(200, b"", {"Allow": "GET,HEAD,OPTIONS"})
            elif request.method not in {"GET", "HEAD"}:
                response = Response(405, b"", {"Allow": "GET,HEAD,OPTIONS"})
            else:
                value = self.metadata.read(identity.user_id, _parameter(request, "key"))
                data = {"size": value.size, "etag": value.etag, "contentType": value.content_type,
                        "lastModified": value.last_modified}
                response = Response.json({"code": 0, "message": "success", "data": data})
        except MetadataError as error:
            response = Response.json({"code": error.code, "message": str(error), "data": None})
        except Exception as error:
            response = unknown_error_response(error)
        return CycleResult(Response(response.status, response.body,
                                    {**response.headers, "Cache-Control": "no-store"}), "skipped")
