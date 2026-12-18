"""Small helpers."""

import os
import re

import requests

DEFAULT_TIMEOUT = 5


def slugify(text):
    """Lowercase and dash-separate."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def clamp(value, low, high):
    return max(low, min(value, high))


def fetch(url):
    return requests.get(url, timeout=DEFAULT_TIMEOUT).text


def home():
    return os.path.expanduser("~")
