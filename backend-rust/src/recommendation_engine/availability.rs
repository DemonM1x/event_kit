use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum IntervalStatus {
    Available,
    Unavailable,
}

impl IntervalStatus {
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "available" => Some(Self::Available),
            "unavailable" => Some(Self::Unavailable),
            _ => None,
        }
    }

    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Available => "available",
            Self::Unavailable => "unavailable",
        }
    }
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct AvailabilityInterval {
    pub starts_at: DateTime<Utc>,
    pub ends_at: DateTime<Utc>,
    pub status: IntervalStatus,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Availability {
    Available,
    Unknown,
    Unavailable,
}

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
#[error("availability window must be nonempty")]
pub struct EmptyWindow;

/// Evaluate a half-open window over intervals in any order.
pub fn evaluate_availability(
    starts_at: DateTime<Utc>,
    ends_at: DateTime<Utc>,
    intervals: &[AvailabilityInterval],
) -> Result<Availability, EmptyWindow> {
    if ends_at <= starts_at {
        return Err(EmptyWindow);
    }

    let mut overlapping = Vec::new();
    for interval in intervals {
        if interval.ends_at <= starts_at || interval.starts_at >= ends_at {
            continue;
        }
        if interval.status == IntervalStatus::Unavailable {
            return Ok(Availability::Unavailable);
        }
        overlapping.push(interval);
    }

    overlapping.sort_unstable_by_key(|interval| interval.starts_at);
    let mut covered_until = starts_at;
    for interval in overlapping {
        if interval.starts_at > covered_until {
            break;
        }
        covered_until = covered_until.max(interval.ends_at);
        if covered_until >= ends_at {
            return Ok(Availability::Available);
        }
    }
    Ok(Availability::Unknown)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at(hour: i64) -> DateTime<Utc> {
        DateTime::from_timestamp(hour * 3_600, 0).unwrap()
    }

    #[test]
    fn half_open_coverage_matches_the_reference() {
        use Availability::{Available, Unavailable, Unknown};
        use IntervalStatus::{Available as Free, Unavailable as Busy};

        type Intervals = [(i64, i64, IntervalStatus)];
        let cases: &[(&Intervals, Availability)] = &[
            (&[], Unknown),
            (&[(-1, 5, Free)], Available),
            (&[(2, 4, Free), (0, 2, Free)], Available),
            (&[(0, 1, Free), (2, 4, Free)], Unknown),
            (&[(0, 4, Free), (2, 3, Busy)], Unavailable),
            (&[(3, 5, Busy)], Unavailable),
            (&[(-3, 0, Busy), (4, 5, Busy)], Unknown),
            (&[(0, 4, Free), (4, 5, Busy)], Available),
            (&[(0, 2, Free), (1, 4, Free)], Available),
        ];
        for &(intervals, expected) in cases {
            let rows: Vec<_> = intervals
                .iter()
                .map(|&(start, end, status)| AvailabilityInterval {
                    starts_at: at(start),
                    ends_at: at(end),
                    status,
                })
                .collect();
            assert_eq!(evaluate_availability(at(0), at(4), &rows), Ok(expected));
        }
    }

    #[test]
    fn rejects_empty_or_reversed_windows() {
        assert_eq!(evaluate_availability(at(0), at(0), &[]), Err(EmptyWindow));
        assert_eq!(evaluate_availability(at(1), at(0), &[]), Err(EmptyWindow));
    }
}
