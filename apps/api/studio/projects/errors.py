# SPDX-License-Identifier: AGPL-3.0-or-later
"""API errors with a machine-readable `error` code next to the usual `detail` message.

The app's handler (main.py) renders `{"detail": ..., "error": ..., **extra}`.
"""
from __future__ import annotations

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse


class ApiError(HTTPException):
    def __init__(self, status_code: int, error: str, detail: str, **extra):
        super().__init__(status_code, detail)
        self.error = error
        self.extra = extra


def handle(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse({"detail": exc.detail, "error": exc.error, **exc.extra}, status_code=exc.status_code)
