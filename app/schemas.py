from typing import Literal, TypeVar

from fastapi import HTTPException, Request
from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    StrictInt,
    ValidationError,
    field_validator,
)

ModelT = TypeVar("ModelT", bound=BaseModel)


class RegisterInput(BaseModel):
    username: str = Field(min_length=3, max_length=20, pattern=r"^[A-Za-z0-9_]+$")
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=20)
    password: str = Field(min_length=1, max_length=128)


class PasswordChangeInput(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class EmailChangeInput(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    email: EmailStr


BetType = Literal[
    "straight",
    "split",
    "street",
    "corner",
    "six_line",
    "dozen",
    "column",
    "red",
    "black",
    "even",
    "odd",
    "low",
    "high",
]


class BetInput(BaseModel):
    bet_type: BetType
    selection: StrictInt | list[StrictInt] | None = None
    amount: StrictInt = Field(gt=0)


class StrategyInput(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    bets: list[BetInput] = Field(min_length=1, max_length=10)
    is_public: bool = False

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value: str) -> str:
        """Przycina nazwę i odrzuca ciąg zawierający wyłącznie białe znaki."""
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class StrategyUpdateInput(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    bets: list[BetInput] = Field(min_length=1, max_length=10)
    is_public: bool | None = None

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value: str) -> str:
        """Stosuje tę samą normalizację nazwy przy zastępowaniu strategii."""
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class PublicStrategyCopyInput(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value: str | None) -> str | None:
        """Pozwala pominąć nazwę kopii, ale odrzuca pustą podaną nazwę."""
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class MessageInput(BaseModel):
    body: str = Field(min_length=1, max_length=500)

    @field_validator("body")
    @classmethod
    def body_not_blank(cls, value: str) -> str:
        """Nie pozwala zapisywać wiadomości z samych białych znaków."""
        if not value.strip():
            raise ValueError("body must not be blank")
        return value


class ChatSocketInput(BaseModel):
    action: Literal["create", "edit", "delete"]
    csrf_token: str = Field(min_length=1, max_length=128)
    message_id: StrictInt | None = None
    body: str | None = Field(default=None, min_length=1, max_length=500)

    @field_validator("body")
    @classmethod
    def body_not_blank(cls, value: str | None) -> str | None:
        """Odrzuca puste treści, gdy akcja WebSocket zawiera wiadomość."""
        if value is not None and not value.strip():
            raise ValueError("body must not be blank")
        return value


async def parse_request_model(request: Request, model: type[ModelT]) -> ModelT:
    """Parsuje JSON lub formularz i sprowadza błędy wejścia do HTTP 422."""
    content_type = request.headers.get("content-type", "").casefold()
    if "application/json" in content_type:
        try:
            data = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid JSON body") from exc
    elif (
        "application/x-www-form-urlencoded" in content_type
        or "multipart/form-data" in content_type
    ):
        data = dict(await request.form())
    else:
        raise HTTPException(status_code=415, detail="Unsupported content type")
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        errors = [
            {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
            for error in exc.errors()
        ]
        raise HTTPException(status_code=422, detail=errors) from exc
