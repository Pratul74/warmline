from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.config import WEBSITE_URL_MAX_LENGTH

MAX_MESSAGE_CHARS = 2000


class ChatRequest(BaseModel):
    conversation_id: int | None = Field(default=None, ge=1)
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_MESSAGE_CHARS)
    ]


class ChatResponse(BaseModel):
    conversation_id: int
    reply: str


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Annotated[str, StringConstraints(max_length=320)]


class FinishSignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]
    password: Annotated[str, StringConstraints(max_length=128)]
    business_name: Annotated[str, StringConstraints(max_length=200)]


class FinishPasswordResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]
    password: Annotated[str, StringConstraints(max_length=128)]
    confirmation: Annotated[str, StringConstraints(max_length=128)]


class GoogleCompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business_name: Annotated[str, StringConstraints(max_length=200)] | None = None


class GoogleEmailProofRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]


class LoginRequest(BaseModel):
    email: Annotated[str, StringConstraints(max_length=320)]
    password: Annotated[str, StringConstraints(max_length=128)]


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class AccountResponse(BaseModel):
    id: int
    email: str
    business_name: str


class IntegrationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(max_length=100)]
    greeting: Annotated[str, StringConstraints(max_length=500)] | None = None


PrimaryColor = Annotated[
    str, StringConstraints(min_length=7, max_length=7, pattern=r"^#[0-9A-Fa-f]{6}$")
]


class IntegrationUpdate(BaseModel):

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(max_length=100)] | None = None
    greeting: Annotated[str, StringConstraints(max_length=500)] | None = None
    enabled: bool | None = None
    primary_color: PrimaryColor | None = None


class ColorSuggestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=WEBSITE_URL_MAX_LENGTH)
    ]


class ColorSuggestionResponse(BaseModel):
    primary_color: PrimaryColor | None


class IntegrationResponse(BaseModel):
    id: int
    public_id: str
    embed_url: str
    name: str
    greeting: str | None
    primary_color: str | None
    status: str
    created_at: datetime
    disabled_at: datetime | None


MAX_TOKEN_CHARS = 64


class PublicChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_MESSAGE_CHARS)
    ]
    conversation_token: Annotated[str, StringConstraints(min_length=1, max_length=MAX_TOKEN_CHARS)] | None = None


class PublicChatResponse(BaseModel):
    conversation_token: str
    reply: str


class PublicProfileResponse(BaseModel):
    name: str
    greeting: str | None
    business_name: str
    primary_color: str | None


class FaqEntryResponse(BaseModel):
    id: int
    question: str
    answer: str
    created_at: datetime
    updated_at: datetime


class FaqPageResponse(BaseModel):
    items: list[FaqEntryResponse]
    total: int
    page: int
    page_size: int


class FaqUploadResponse(BaseModel):
    inserted: int
    updated: int
    unchanged: int


class FaqRowErrorResponse(BaseModel):
    row: int | None
    field: str | None
    message: str


class FaqUploadErrorResponse(BaseModel):

    detail: str
    errors: list[FaqRowErrorResponse]

