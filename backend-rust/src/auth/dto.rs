use serde::Serialize;
use serde_json::Value;
use uuid::Uuid;

use crate::{
    error::AppError,
    validation::{BodyFields, Invalid, email, text, timestamp},
};

use super::{Role, repository::User};

pub(super) struct Registration {
    pub(super) name: String,
    pub(super) email: String,
    pub(super) password: String,
    pub(super) role: Role,
}

pub(super) struct Login {
    pub(super) email: String,
    pub(super) password: String,
}

pub(super) struct ProfilePatch {
    pub(super) name: String,
}

#[derive(Serialize)]
pub(super) struct UserRead {
    id: Uuid,
    name: String,
    email: String,
    role: Role,
    created_at: String,
}

impl From<User> for UserRead {
    fn from(user: User) -> Self {
        Self {
            id: user.id,
            name: user.name,
            email: user.email,
            role: user.role,
            created_at: timestamp(user.created_at),
        }
    }
}

#[derive(Serialize)]
pub(super) struct AuthResponse {
    pub(super) access_token: String,
    pub(super) token_type: &'static str,
    pub(super) expires_in: u32,
    pub(super) user: UserRead,
}

impl Registration {
    pub(super) fn parse(body: Value) -> Result<Self, AppError> {
        let mut fields = BodyFields::new(&body)?;
        let name = fields.read("name", name);
        let email = fields.read("email", |value| email(value, true));
        let password = fields.read("password", |value| password(value, 8));
        let role = fields.read("role", |value| Role::parse(value).ok_or(Invalid::Value));
        fields.finish(
            &["name", "email", "password", "role"],
            name.zip(email)
                .zip(password.zip(role))
                .map(|((name, email), (password, role))| Self {
                    name,
                    email,
                    password,
                    role,
                }),
        )
    }
}

impl Login {
    pub(super) fn parse(body: Value) -> Result<Self, AppError> {
        let mut fields = BodyFields::new(&body)?;
        let email = fields.read("email", |value| email(value, false));
        let password = fields.read("password", |value| password(value, 1));
        fields.finish(
            &["email", "password"],
            email
                .zip(password)
                .map(|(email, password)| Self { email, password }),
        )
    }
}

impl ProfilePatch {
    pub(super) fn parse(body: Value) -> Result<Self, AppError> {
        let mut fields = BodyFields::new(&body)?;
        let name = fields.read("name", name);
        fields.finish(&["name"], name.map(|name| Self { name }))
    }
}

fn name(value: &str) -> Result<String, Invalid> {
    let value = text(value, false)?;
    if !(2..=100).contains(&value.chars().count()) {
        return Err(Invalid::Range);
    }
    Ok(value.into())
}

fn password(value: &str, min: usize) -> Result<String, Invalid> {
    if !(min..=128).contains(&value.chars().count()) {
        return Err(Invalid::Range);
    }
    if value.len() > 512 || value.chars().any(char::is_control) {
        return Err(Invalid::Value);
    }
    Ok(value.into())
}
