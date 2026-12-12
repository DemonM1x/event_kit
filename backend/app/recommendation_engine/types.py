from enum import StrEnum


class EventType(StrEnum):
    CONFERENCE = "conference"
    BIRTHDAY = "birthday"
    CORPORATE = "corporate"


class EventFormat(StrEnum):
    TALKS = "talks"
    BANQUET = "banquet"
    PARTY = "party"
    WORKSHOP = "workshop"
    NETWORKING = "networking"


ALLOWED_FORMATS = {
    EventType.CONFERENCE: (EventFormat.TALKS, EventFormat.WORKSHOP, EventFormat.NETWORKING),
    EventType.BIRTHDAY: (EventFormat.BANQUET, EventFormat.PARTY),
    EventType.CORPORATE: tuple(EventFormat),
}


class RequirementCode(StrEnum):
    CHAIRS = "chairs"
    TABLES = "tables"
    PROJECTOR = "projector"
    SCREEN = "screen"
    MICROPHONE = "microphone"
    SOUND_SYSTEM = "sound_system"
    WIFI = "wifi"
    CATERING = "catering"
    VIDEO_RECORDING = "video_recording"
    LIGHTING = "lighting"


class Priority(StrEnum):
    REQUIRED = "required"
    OPTIONAL = "optional"
