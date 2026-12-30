"""Render only new, reviewed editions. One folder per unique slug."""
import importlib
import re
import sys
from pathlib import Path
from pipeline import budget
from scripts.fieldnotes import build


def validate(edition):
    if not edition.SOURCES or not all(re.fullmatch(r"https://[^\s]+",url) for url in edition.SOURCES):
        raise ValueError("Source links required")
    if not edition.TITLE.strip() or len(edition.TITLE)>100 or not edition.SUMMARY.strip():
        raise ValueError("Check title and summary")
    keys=[s[0] for s in edition.STORIES]
    if not keys or len(set(keys))!=len(keys) or not all(re.fullmatch("[a-z][a-z0-9_]+",k) for k in keys):
        raise ValueError("Unique scene names required")
    if not edition.WIDE and len(keys)!=1:
        raise ValueError("Use a single narration track for a Short")
    if not all(s[3 if edition.WIDE else 2].strip() for s in edition.STORIES):
        raise ValueError("Missing narration")


def main(paths):
    for path in paths:
        if not re.fullmatch("editions/[a-z][a-z0-9_]+[.]py",path):
            raise ValueError("Invalid episode path")
        name=Path(path).stem
        with budget.session("edition") as guard:
            edition=importlib.import_module("editions."+name)
            validate(edition)
            guard.check()
            folder,_,_=build("edition_"+name,edition)
            guard.check()
            (folder/"REVIEW.txt").write_text("Pending review. Original diagrams and synthetic narration. No stock music. Check cited sources and voice rights before release.")


if __name__=="__main__":
    main(sys.argv[1:])
