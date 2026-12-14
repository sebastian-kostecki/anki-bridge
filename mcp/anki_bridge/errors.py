"""Errors the core reports to callers. Each has a stable machine-readable code."""


class BridgeError(Exception):
    code = "error"


class FullSyncRequired(BridgeError):
    code = "full_sync_required"


class SyncFailed(BridgeError):
    code = "sync_failed"


class Busy(BridgeError):
    code = "busy"


class NotFound(BridgeError):
    code = "not_found"


class ValidationFailed(BridgeError):
    code = "validation_error"
