mod dto;
pub(crate) mod http;
mod repository;
mod security;
mod service;

use serde::{Deserialize, Serialize};

pub use service::AuthService;

#[derive(Clone, Copy, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Role {
    Customer,
    Seller,
}

impl Role {
    fn parse(value: &str) -> Option<Self> {
        match value {
            "customer" => Some(Self::Customer),
            "seller" => Some(Self::Seller),
            _ => None,
        }
    }

    fn as_str(self) -> &'static str {
        match self {
            Self::Customer => "customer",
            Self::Seller => "seller",
        }
    }
}
