"""Selectable directors that render one shared storyboard.

Directors are opt-in. Nothing in the existing daily pipeline imports this package, so existing
defaults are unchanged.
"""
from pipeline.directors.storyboard import DIRECTOR_NAMES, STORYBOARD_VERSION  # noqa: F401


def get_director(name):
    if name == "stickman":
        from pipeline.directors import stickman
        return stickman
    if name == "realistic_footage":
        from pipeline.directors import realistic
        return realistic
    raise ValueError(f"Unknown director {name!r}. Choose one of {list(DIRECTOR_NAMES)}.")
