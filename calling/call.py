"""Calling functions inside the target process. Platform entry point.

Delegates to the active platform injector backend in `calling/process/`.
"""
from process import Injector, CallError

__all__ = ["Injector", "CallError"]
