use axum::http::StatusCode;
use chrono::TimeDelta;
use serde::Serialize;
use sha2::{Digest, Sha256};
use uuid::Uuid;

use crate::{error::AppError, events::EventKey};

pub(crate) const RESPONSE_TTL: TimeDelta = TimeDelta::hours(24);

pub(crate) fn fingerprint<T: Serialize>(operation_id: &str, event: EventKey, payload: T) -> String {
    #[derive(Serialize)]
    struct Scope {
        event_id: Uuid,
    }

    // These fields and the caller's payload fields serialize in canonical key order.
    #[derive(Serialize)]
    struct Canonical<'a, T> {
        operation_id: &'a str,
        payload: T,
        scope: Scope,
        user_id: Uuid,
    }

    let canonical = serde_json::to_vec(&Canonical {
        operation_id,
        payload,
        scope: Scope {
            event_id: event.event_id,
        },
        user_id: event.customer_id,
    })
    .expect("canonical request contains only JSON primitives");
    hex::encode(Sha256::digest(canonical))
}

pub(crate) fn in_progress() -> AppError {
    AppError::new(StatusCode::CONFLICT).with_code("REQUEST_IN_PROGRESS")
}
