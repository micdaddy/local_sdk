"""Client SDK for a local OpenAI-compatible inference server."""

from local_sdk.client import (
    Client,
    ClientError,
    HTTPError,
    StructuredOutputError,
    TimeoutError,
    detect_image_mime,
)
from local_sdk.models import Model, ModelSpec, get_model, list_models

__all__ = [
    "Client",
    "ClientError",
    "HTTPError",
    "Model",
    "ModelSpec",
    "StructuredOutputError",
    "TimeoutError",
    "detect_image_mime",
    "get_model",
    "list_models",
]

__version__ = "0.1.0"
