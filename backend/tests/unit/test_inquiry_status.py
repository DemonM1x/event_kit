import pytest

from app.schemas.common import InquiryItemStatus, InquiryStatus
from app.services.inquiries import aggregate_status


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ("pending", "pending"),
        ("accepted", "accepted"),
        ("rejected", "rejected"),
        ("cancelled", "cancelled"),
        ("cancelled rejected", "cancelled"),
        ("pending accepted", "partial"),
        ("pending rejected", "partial"),
        ("pending cancelled", "partial"),
        ("accepted rejected", "partial"),
        ("accepted cancelled", "partial"),
        ("pending accepted rejected", "partial"),
        ("pending accepted cancelled", "partial"),
        ("pending rejected cancelled", "partial"),
        ("accepted rejected cancelled", "partial"),
        ("pending accepted rejected cancelled", "partial"),
    ],
)
def test_inquiry_aggregate_status(items, expected):
    assert aggregate_status({InquiryItemStatus(status) for status in items.split()}) is (
        InquiryStatus(expected)
    )
