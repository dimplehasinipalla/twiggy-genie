"""Request and response shapes. Validators normalise diet, allergens and city via app/profiles.py."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.profiles import normalize_allergens, normalize_city, normalize_diet


class _ProfileValidators(BaseModel):
    """Shared validators for any model that carries profile fields."""

    @field_validator("diet", check_fields=False)
    @classmethod
    def _diet(cls, v: str | None) -> str | None:
        return None if v is None else normalize_diet(v)

    @field_validator("allergens", check_fields=False)
    @classmethod
    def _allergens(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else normalize_allergens(v)

    @field_validator("city", check_fields=False)
    @classmethod
    def _city(cls, v: str | None) -> str | None:
        return None if v is None else normalize_city(v)


class SignupRequest(_ProfileValidators):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(default="", max_length=100)
    address: str = Field(default="", max_length=300)
    city: str
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: str
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = Field(default=500, ge=0, le=100_000)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        local, _, domain = v.partition("@")
        if not local or "." not in domain:
            raise ValueError("not a valid email address")
        return v


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdate(_ProfileValidators):
    """PATCH /api/me: every field optional, only the ones sent are changed."""

    name: str | None = Field(default=None, max_length=100)
    address: str | None = Field(default=None, max_length=300)
    city: str | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: int | None = Field(default=None, ge=0, le=100_000)


class EvalTokenRequest(_ProfileValidators):
    """Body of POST /api/eval/token, as fixed by the contest's contract."""

    diet: str
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: int | None = Field(default=500, ge=0, le=100_000)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    address: str
    city: str
    lat: float
    lng: float
    diet: str
    allergens: list[str]
    default_budget: int


class AuthResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: UserOut


class EvalTokenResponse(BaseModel):
    token: str
