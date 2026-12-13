import pytest
from pydantic import ValidationError

from app.schemas.auth import LoginRequest, RegisterRequest


def registration(password: str) -> RegisterRequest:
    return RegisterRequest(
        name="Тестовый пользователь",
        email="user@example.com",
        password=password,
        role="customer",
    )


@pytest.mark.parametrize("password", ["x" * 7, "🙂" * 7, "x" * 129, "🙂" * 129])
def test_registration_rejects_invalid_password_length(password: str) -> None:
    with pytest.raises(ValidationError):
        registration(password)


@pytest.mark.parametrize("password", ["x" * 8, "🙂" * 8, "x" * 128, "🙂" * 128])
def test_registration_accepts_password_length_boundaries(password: str) -> None:
    assert registration(password).password == password


def test_login_minimum_unchanged() -> None:
    assert LoginRequest(email="user@example.com", password="x").password == "x"
