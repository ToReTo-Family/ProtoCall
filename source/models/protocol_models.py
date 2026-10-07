"""Compatibility with the original protocall_models module name."""
from source.models.protocall_models import (
    ActionItem, DiscussionTopic, IdentifiedSegment, MeetingTranscript,
    ProtocolDocument, ProtocolSummary,
)

__all__ = ["ActionItem", "DiscussionTopic", "IdentifiedSegment", "MeetingTranscript",
           "ProtocolDocument", "ProtocolSummary"]
