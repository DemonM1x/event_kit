use num_bigint_dig::BigUint;
use num_traits::ToPrimitive;

use super::{
    availability::Availability,
    config::ScoreWeights,
    types::{BundleEvaluation, Priority, VenueRequirementBreakdown},
};

pub(super) struct Fraction {
    numerator: BigUint,
    denominator: BigUint,
}

impl Fraction {
    pub(super) fn new(numerator: impl Into<BigUint>, denominator: impl Into<BigUint>) -> Self {
        Self {
            numerator: numerator.into(),
            denominator: denominator.into(),
        }
    }

    pub(super) fn add(self, other: &Self) -> Self {
        Self::new(
            self.numerator * &other.denominator + &self.denominator * &other.numerator,
            self.denominator * &other.denominator,
        )
    }

    pub(super) fn multiply(self, other: &Self) -> Self {
        Self::new(
            self.numerator * &other.numerator,
            self.denominator * &other.denominator,
        )
    }

    pub(super) fn is_unit_weight(&self) -> bool {
        self.numerator <= self.denominator
    }

    pub(super) fn is_one(&self) -> bool {
        self.numerator == self.denominator
    }

    fn round_percent(self) -> u8 {
        let rounded = (self.numerator * 200u32 + &self.denominator) / (self.denominator * 2u32);
        rounded
            .to_u8()
            .expect("a weighted average of unit fractions is at most 100%")
    }
}

fn average_coverage<'a>(
    needs: impl Iterator<Item = &'a VenueRequirementBreakdown>,
    quantity: impl Fn(&VenueRequirementBreakdown) -> u64,
) -> Fraction {
    let mut count = 0u32;
    let mut coverage = Fraction::new(0u32, 1u32);
    for need in needs {
        let required = need.quantity_required;
        count += 1;
        if required == 0 {
            coverage = coverage.add(&Fraction::new(1u32, 1u32));
        } else {
            coverage = coverage.add(&Fraction::new(quantity(need).min(required), required));
        }
    }
    if count == 0 {
        Fraction::new(1u32, 1u32)
    } else {
        Fraction::new(coverage.numerator, coverage.denominator * count)
    }
}

pub(super) fn score(bundle: &BundleEvaluation, budget_minor: u64, weights: &ScoreWeights) -> u8 {
    let included = average_coverage(bundle.requirements.iter(), |need| need.quantity_included);
    let optional = average_coverage(
        bundle
            .requirements
            .iter()
            .filter(|need| need.priority == Priority::Optional),
        |need| {
            bundle
                .coverage
                .iter()
                .find(|item| item.code == need.code)
                .map_or(0, |item| item.quantity)
        },
    );
    let reserve =
        u64::try_from(bundle.budget_reserve_minor).expect("only valid bundles are scored");
    let factors = [
        Fraction::new(reserve, budget_minor),
        included,
        optional,
        Fraction::new(1u32, bundle.supplier_count),
        Fraction::new(
            u32::from(bundle.availability == Availability::Available),
            1u32,
        ),
    ];
    factors
        .into_iter()
        .zip(weights.values())
        .fold(Fraction::new(0u32, 1u32), |total, (factor, weight)| {
            total.add(&factor.multiply(weight))
        })
        .round_percent()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rounds_exactly_half_up_at_bigint_money_scale() {
        let scale = i64::MAX as u64 / 200;
        for (numerator, expected) in [(149 * scale - 1, 74), (149 * scale, 75), (151 * scale, 76)] {
            assert_eq!(
                Fraction::new(numerator, 200 * scale).round_percent(),
                expected
            );
        }
    }
}
