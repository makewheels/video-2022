"""Query-only adapter for an injected provider lookup of one MPS Job document."""


class MpsJobQuery:
    def __init__(self, lookup):
        self.lookup = lookup

    def query(self, job_id):
        job = self.lookup(job_id)
        if job["JobId"] != job_id:
            raise ValueError("MPS returned another job")
        state = job["State"]
        if state == "TranscodeSuccess":
            return {"status": "SUCCEEDED"}
        if state in ("TranscodeFail", "TranscodeCancelled"):
            return {"status": "FAILED", "errorMessage": job.get("Message") or state}
        if state in ("Submitted", "Transcoding"):
            return {"status": "RUNNING"}
        raise ValueError("unknown MPS job state")
