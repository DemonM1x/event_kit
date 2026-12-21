use std::borrow::Cow;

use axum::{
    Json,
    http::{HeaderValue, StatusCode, header},
    response::{IntoResponse, Response},
};
use serde::Serialize;
use uuid::Uuid;

#[derive(Clone, Debug)]
pub struct AppError {
    pub status: StatusCode,
    pub code: &'static str,
    message: &'static str,
    details: Vec<ErrorDetail>,
    retry_after: Option<u64>,
    bearer_challenge: bool,
}

#[derive(Clone, Debug, Serialize)]
pub struct ErrorDetail {
    pub field: String,
    pub code: &'static str,
    pub message: Cow<'static, str>,
}

#[derive(Serialize)]
struct ErrorResponse {
    error: ErrorBody,
}

#[derive(Serialize)]
struct ErrorBody {
    code: &'static str,
    message: &'static str,
    details: Vec<ErrorDetail>,
    request_id: Uuid,
}

impl AppError {
    pub fn new(status: StatusCode) -> Self {
        let (code, message) = match status {
            StatusCode::BAD_REQUEST => ("BAD_REQUEST", "Некорректный запрос"),
            StatusCode::UNAUTHORIZED => ("UNAUTHENTICATED", "Требуется аутентификация"),
            StatusCode::FORBIDDEN => ("FORBIDDEN", "Доступ запрещён"),
            StatusCode::NOT_FOUND => ("NOT_FOUND", "Ресурс не найден"),
            StatusCode::METHOD_NOT_ALLOWED => ("METHOD_NOT_ALLOWED", "Метод не поддерживается"),
            StatusCode::CONFLICT => ("CONFLICT", "Конфликт данных"),
            StatusCode::PAYLOAD_TOO_LARGE => ("PAYLOAD_TOO_LARGE", "Запрос слишком большой"),
            StatusCode::UNSUPPORTED_MEDIA_TYPE => {
                ("UNSUPPORTED_MEDIA_TYPE", "Требуется application/json")
            }
            StatusCode::UNPROCESSABLE_ENTITY => ("VALIDATION_ERROR", "Проверьте введённые данные"),
            StatusCode::PRECONDITION_REQUIRED => {
                ("PRECONDITION_REQUIRED", "Требуется заголовок If-Match")
            }
            StatusCode::TOO_MANY_REQUESTS => ("RATE_LIMITED", "Слишком много запросов"),
            StatusCode::SERVICE_UNAVAILABLE => {
                ("SERVICE_UNAVAILABLE", "Сервис временно недоступен")
            }
            _ => ("INTERNAL_ERROR", "Внутренняя ошибка"),
        };
        Self {
            status,
            code,
            message,
            details: Vec::new(),
            retry_after: None,
            bearer_challenge: false,
        }
    }

    pub fn bad_request() -> Self {
        Self::new(StatusCode::BAD_REQUEST)
    }

    pub fn unavailable() -> Self {
        Self::new(StatusCode::SERVICE_UNAVAILABLE)
    }

    pub fn validation(details: Vec<ErrorDetail>) -> Self {
        Self::new(StatusCode::UNPROCESSABLE_ENTITY).with_details(details)
    }

    pub fn with_details(self, details: Vec<ErrorDetail>) -> Self {
        Self { details, ..self }
    }

    pub fn rate_limited(retry_after: u64) -> Self {
        Self {
            retry_after: Some(retry_after),
            ..Self::new(StatusCode::TOO_MANY_REQUESTS)
        }
    }

    pub fn with_code(self, code: &'static str) -> Self {
        let message = match code {
            "INVALID_CREDENTIALS" => "Неверный email или пароль",
            "EMAIL_ALREADY_EXISTS" => "Этот email уже зарегистрирован",
            "CSRF_FAILED" => "Не удалось подтвердить безопасность запроса",
            "STALE_RECOMMENDATION" => {
                "Подбор устарел. Пересчитайте комплект и отправьте заявку снова"
            }
            _ => self.message,
        };
        Self {
            code,
            message,
            ..self
        }
    }

    pub fn bearer_required() -> Self {
        Self {
            bearer_challenge: true,
            ..Self::new(StatusCode::UNAUTHORIZED)
        }
    }

    pub fn render(self, request_id: Uuid) -> Response {
        let body = ErrorResponse {
            error: ErrorBody {
                code: self.code,
                message: self.message,
                details: self.details,
                request_id,
            },
        };
        let mut response = (self.status, Json(body)).into_response();
        if let Some(seconds) = self.retry_after {
            response
                .headers_mut()
                .insert(header::RETRY_AFTER, HeaderValue::from(seconds));
        }
        if self.bearer_challenge {
            response
                .headers_mut()
                .insert(header::WWW_AUTHENTICATE, HeaderValue::from_static("Bearer"));
        }
        response
    }
}

impl IntoResponse for AppError {
    fn into_response(self) -> Response {
        let mut response = self.status.into_response();
        response.extensions_mut().insert(self);
        response
    }
}

impl From<sqlx::Error> for AppError {
    fn from(error: sqlx::Error) -> Self {
        let status = match error {
            sqlx::Error::Io(_)
            | sqlx::Error::Tls(_)
            | sqlx::Error::PoolClosed
            | sqlx::Error::PoolTimedOut => StatusCode::SERVICE_UNAVAILABLE,
            sqlx::Error::Database(error) => match error.code().as_deref() {
                Some("23505" | "23P01" | "40001" | "40P01") => StatusCode::CONFLICT,
                Some("23502" | "23503" | "23514") => StatusCode::UNPROCESSABLE_ENTITY,
                Some(code)
                    if code.starts_with("08")
                        || code.starts_with("53")
                        || code.starts_with("57") =>
                {
                    StatusCode::SERVICE_UNAVAILABLE
                }
                _ => StatusCode::INTERNAL_SERVER_ERROR,
            },
            _ => StatusCode::INTERNAL_SERVER_ERROR,
        };
        Self::new(status)
    }
}
