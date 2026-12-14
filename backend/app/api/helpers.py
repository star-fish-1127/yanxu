from fastapi import HTTPException


def error(status: int, code: str, message: str, retryable: bool = False, job_id=None):
    raise HTTPException(status_code=status, detail={"code": code, "message": message, "retryable": retryable, "job_id": str(job_id) if job_id else None, "redacted_fields": []})
