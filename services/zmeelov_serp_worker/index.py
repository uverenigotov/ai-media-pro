"""Yandex Cloud Function entry point for the Zmeelov timer worker."""
from serp_monitor.scheduler import handler

__all__ = ["handler"]
