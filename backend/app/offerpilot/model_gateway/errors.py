"""Stable errors at the OfferPilot model boundary, without provider payloads."""


class ModelNotFoundError(Exception):
    def __init__(self):
        super().__init__("Model alias is not configured")


class VisionNotSupportedError(Exception):
    def __init__(self):
        super().__init__("Model does not support image inputs")


class ModelUnavailableError(Exception):
    def __init__(self):
        super().__init__("Model is unavailable")


class ModelOutputInvalidError(Exception):
    def __init__(self):
        super().__init__("Model output is invalid")
