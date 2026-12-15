"""Publish a validated cloud rendition using the existing playlist and segment records."""

from video_serverless.business.local_output_registration import LocalOutputRegistration


def persist_cloud_transcode(*, registration: LocalOutputRegistration, lane: dict, manifest: dict) -> None:
    codecs = manifest.get("hlsCodecs")
    if codecs is not None and (not codecs or any(c not in
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.," for c in codecs)):
        raise ValueError("invalid playback codecs")
    lane.update(status="FINISHED", finishTime=registration.clock())
    for src, dst in (("width", "actualWidth"), ("height", "actualHeight"), ("frameRate", "actualFrameRate"),
                     ("dynamicRange", "actualDynamicRange"), ("hlsCodecs", "actualCodecs")):
        if src in manifest:
            lane[dst] = manifest[src]
    registration.persist(lane)
