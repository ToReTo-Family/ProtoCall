from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Register(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=8, max_length=128)


class Login(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    email: EmailStr
    password: str = Field(max_length=128)


class AdminPasswordInput(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    password: str = Field(max_length=128)


class PasswordChange(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    old_password: str = Field(max_length=128)
    password: str = Field(max_length=128)


class Profile(Input):
    name: str = Field(min_length=1, max_length=200)
    theme: Literal["light", "dark", "system"] = "light"


class LibraryInput(Input):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    archived: bool = False


class Grant(Input):
    email: EmailStr
    permission: Literal["read", "remove"]


class SpeakerInput(Input):
    employee_id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    position: str = Field(default="", max_length=200)
    department: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=5000)
    archived: bool = False


class SpeakerSelection(Input):
    speaker_ids: list[str] = Field(min_length=1, max_length=1000)


class RevisionInput(Input):
    text: str = Field(min_length=1, max_length=200000)
    base_version: int
    message_id: str | None = None


class ChatInput(Input):
    text: str = Field(min_length=1, max_length=12000)
    template_id: str | None = None


class VersionInput(Input):
    version: int


class ExportInput(VersionInput):
    template_id: str | None = None


class AdminUserInput(Input):
    active: bool
    role: Literal["user", "admin"]


class TranscriptInput(Input):
    base_version: int
    segments: list[dict] = Field(max_length=100000)


class Flag(Input):
    active: bool


class ProcessingOptions(Input):
    diarization_lm_enabled: bool


class ComparisonInput(ProcessingOptions):
    source_run: str = Field(min_length=1, max_length=100)


class ApplyRunInput(Input):
    base_version: int = Field(ge=0)
    transcript_version: int = Field(ge=0)
