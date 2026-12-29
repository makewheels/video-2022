"""Read-only FC result inspection on the existing output object adapter."""

import json

from video_serverless.adapters.oss_output_objects import OssOutputObjects
from video_serverless.business.output_validation import OutputValidation
from video_serverless.ports.output_validation import OutputManifest, OutputObject


class OssCloudObjects(OssOutputObjects):
    def manifest(self, key):
        from video_serverless.adapters.s3_storage import NoSuchKey, OssError

        try:
            content = self.read_text(key)
            return None if content is None else json.loads(content)
        except NoSuchKey:
            return None
        except OssError:
            raise OSError("Could not read cloud result manifest") from None

    def validate_playlist(self, key, manifest):
        objects = manifest.get("objects")
        if objects is not None:
            objects = tuple(OutputObject(item.get("key"), int(item.get("size") or 0)) for item in objects)
        return OutputValidation(self).validate(key, OutputManifest(manifest.get("playlistKey"), objects)) is None
