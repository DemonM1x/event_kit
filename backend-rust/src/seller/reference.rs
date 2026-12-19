use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use uuid::Uuid;

use crate::{
    db::{self, DbPool},
    error::AppError,
    validation::text,
};

use super::{City, repository};

macro_rules! reference_enum {
    ($name:ident { $($variant:ident),+ $(,)? }) => {
        #[derive(Clone, Copy, Deserialize, Eq, Ord, PartialEq, PartialOrd, Serialize)]
        #[serde(rename_all = "snake_case")]
        pub(crate) enum $name {
            $($variant),+
        }

        impl $name {
            const ALL: &'static [Self] = &[$(Self::$variant),+];
        }
    };
}

reference_enum!(EventType {
    Conference,
    Birthday,
    Corporate
});
reference_enum!(EventFormat {
    Talks,
    Banquet,
    Party,
    Workshop,
    Networking
});
reference_enum!(Category {
    Venue,
    Av,
    Furniture,
    Catering
});
reference_enum!(RequirementCode {
    Chairs,
    Tables,
    Projector,
    Screen,
    Microphone,
    SoundSystem,
    Wifi,
    Catering,
    VideoRecording,
    Lighting,
});

impl EventType {
    pub(crate) fn allowed_formats(self) -> &'static [EventFormat] {
        match self {
            Self::Conference => &[
                EventFormat::Talks,
                EventFormat::Workshop,
                EventFormat::Networking,
            ],
            Self::Birthday => &[EventFormat::Banquet, EventFormat::Party],
            Self::Corporate => EventFormat::ALL,
        }
    }
}

#[derive(Serialize)]
struct CityRead {
    id: Uuid,
    name: String,
    timezone: String,
}

impl TryFrom<City> for CityRead {
    type Error = AppError;

    fn try_from(city: City) -> Result<Self, Self::Error> {
        let normalize = |value: &str| {
            text(value, false)
                .map(str::to_owned)
                .map_err(|_| AppError::new(axum::http::StatusCode::INTERNAL_SERVER_ERROR))
        };
        Ok(Self {
            id: city.id,
            name: normalize(&city.name)?,
            timezone: normalize(&city.timezone)?,
        })
    }
}

#[derive(Serialize)]
pub(super) struct ReferenceRead {
    cities: Vec<CityRead>,
    event_types: &'static [EventType],
    event_formats: &'static [EventFormat],
    categories: &'static [Category],
    requirement_codes: &'static [RequirementCode],
    allowed_formats: BTreeMap<EventType, &'static [EventFormat]>,
    currency: &'static str,
}

pub(super) async fn get(pool: &DbPool) -> Result<ReferenceRead, AppError> {
    let cities = db::unit_of_work(pool, repository::active_cities)
        .await?
        .into_iter()
        .map(CityRead::try_from)
        .collect::<Result<_, _>>()?;
    Ok(ReferenceRead {
        cities,
        event_types: EventType::ALL,
        event_formats: EventFormat::ALL,
        categories: Category::ALL,
        requirement_codes: RequirementCode::ALL,
        allowed_formats: EventType::ALL
            .iter()
            .map(|&kind| (kind, kind.allowed_formats()))
            .collect(),
        currency: "RUB",
    })
}
