import pytest
from pydantic import ValidationError

from app.schemas.auth import LoginRequest, RegisterRequest


def registration(email: str) -> RegisterRequest:
    return RegisterRequest.model_validate(
        {
            "name": "Тестовый пользователь",
            "email": email,
            "password": "valid-password",
            "role": "customer",
        }
    )


@pytest.mark.parametrize("email", ["1@mail.comcom", "user@example.ruru", "user@example.cmo"])
def test_unknown_registration_zone(email: str) -> None:
    with pytest.raises(ValidationError, match="доменную зону"):
        registration(email)
    assert LoginRequest(email=email, password="valid-password").email == email


@pytest.mark.parametrize(
    "email",
    ["1@mail.ru", "user@example.com", "user@example.co.uk", "user@example.technology", "user@пример.рф"],
)
def test_public_registration_zone(email: str) -> None:
    assert registration(email).email == email
