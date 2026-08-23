"""Document-wide mode shared by segmentation and recognition."""

from enum import Enum


class DocumentMode(str, Enum):
    UNKNOWN = "unknown"
    NORMAL = "normal"
    REPORT = "report"
    NOTICE = "notice"
    PLAN = "plan"
    MEETING_MINUTES = "meeting_minutes"
