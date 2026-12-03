"""Individual contributor vs management: which track a job belongs to.

Decided from the title first. A people-management title ("Engineering Manager", "Director of Engineering",
"Head of Platform", "VP Engineering", "CTO") is management. "Lead" titles are ambiguous: "Tech Lead" and
"Lead Engineer" are usually hands-on, so they count as IC unless the description talks about managing people
(direct reports, hiring and growing a team). Deterministic and cheap, so it runs for every posting.
"""
from __future__ import annotations

import re
from typing import Literal

Track = Literal["ic", "management"]
TRACKS: tuple[Track, ...] = ("ic", "management")

_MANAGEMENT_TITLE = re.compile(
    r"\b(manager|management|director|head of|vice president|vp|svp|evp|chief|cto|cio|ciso)\b", re.I)
# Titles that contain a management word but describe hands-on work.
_IC_DESPITE = re.compile(r"\b(manager of one|product manager|program manager|project manager)\b", re.I)
_LEAD_TITLE = re.compile(r"\b(lead|leader)\b", re.I)
_PEOPLE_MANAGEMENT = re.compile(
    r"direct reports?|people management|people manager|manage (a|the) team|managing (a|the) team|"
    r"(hire|hiring|grow|growing|build|building)[^.]{0,40}\b(team|engineers)\b[^.]{0,40}\b(manage|lead|mentor)|"
    r"performance reviews|1:1s with your (team|reports)|line management", re.I)


def classify_role_track(title: str, description: str = "") -> Track:
    if _MANAGEMENT_TITLE.search(title) and not _IC_DESPITE.search(title):
        return "management"
    if _LEAD_TITLE.search(title) and _PEOPLE_MANAGEMENT.search(description or ""):
        return "management"
    return "ic"
