"""Core engine."""

import json

import requests

from . import utils
from .sub import helpers
from ..outside import nothing


def decorator(fn):
    return fn


class Engine:
    """Runs things."""

    def __init__(self, name):
        self.name = name

    @decorator
    def run(self):
        return utils.helper(self.name)

    @staticmethod
    def version():
        return "1.0"


@decorator
def make_engine(name):
    """Build an Engine."""
    return Engine(name)


if json:
    def pick():
        return 1
else:
    def pick():
        return 2


def pick():
    return 3
