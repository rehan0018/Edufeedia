import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

import unittest
import datetime
from unittest import mock

from app.safety.age_policy import AgePolicy


def _years_ago(day: datetime.date, years: int) -> datetime.date:
    """Same month and day `years` earlier. Feb 29 becomes Feb 28 when the earlier year is not a leap year."""
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


class _FrozenDatetime:
    """Stand-in for the `datetime` module inside app.core.age_policy, with date.today() pinned to `today`."""

    def __init__(self, today: datetime.date):
        class _FrozenDate(datetime.date):
            @classmethod
            def today(cls):
                return today

        self.date = _FrozenDate

    def __getattr__(self, name):
        return getattr(datetime, name)


def _pin_today(today: datetime.date):
    return mock.patch("app.core.age_policy.datetime", _FrozenDatetime(today))


# The old tests built birthdays from the real run date. That broke on 28-31 December
# (a "birthday tomorrow" date that had already passed) and crashed on 29 February.
# Every check below runs against these fixed "today" values, so the result never depends on the run date.
PINNED_DAYS = (
    datetime.date(2026, 6, 15),   # ordinary day
    datetime.date(2026, 12, 28),  # the old test first failed on this date
    datetime.date(2026, 12, 31),  # year end
    datetime.date(2027, 1, 1),    # year rollover
    datetime.date(2028, 2, 29),   # leap day
    datetime.date(2028, 3, 1),    # day after leap day
)


class TestAgeGatingSafety(unittest.TestCase):
    """Verifies that age calculation, platform eligibility, and parental consent gating behave correctly."""

    def test_age_calculation(self):
        one_day = datetime.timedelta(days=1)
        for today in PINNED_DAYS:
            with _pin_today(today):
                birthday_today = _years_ago(today, 15)
                # Turns 15 today
                self.assertEqual(AgePolicy.calculate_age(birthday_today), 15, f"today={today}")
                # Turned 15 yesterday
                self.assertEqual(AgePolicy.calculate_age(birthday_today - one_day), 15, f"today={today}")
                # 14 years old (birthday tomorrow)
                self.assertEqual(AgePolicy.calculate_age(birthday_today + one_day), 14, f"today={today}")

    def test_age_calculation_with_real_clock(self):
        """Unpinned smoke check: must pass on any run date, including 29 February."""
        today = datetime.date.today()
        self.assertEqual(AgePolicy.calculate_age(_years_ago(today, 15)), 15)

    def test_age_eligibility_and_consent_requirement(self):
        for today in PINNED_DAYS:
            with _pin_today(today):
                day = f"today={today}"

                # Age 13: Eligible, requires guardian consent
                res_13 = AgePolicy.validate_student_age(_years_ago(today, 13))
                self.assertTrue(res_13["is_eligible"], day)
                self.assertTrue(res_13["requires_guardian_consent"], day)

                # Age 17: Eligible, requires statutory guardian consent under DPDP Act 2023 (under 18)
                res_17 = AgePolicy.validate_student_age(_years_ago(today, 17))
                self.assertTrue(res_17["is_eligible"], day)
                self.assertTrue(res_17["requires_guardian_consent"], day)

                # Age 8: Ineligible (under minimum platform age)
                res_8 = AgePolicy.validate_student_age(_years_ago(today, 8))
                self.assertFalse(res_8["is_eligible"], day)

        # Band lookup does not depend on the date.
        self.assertEqual(AgePolicy.get_age_band(13), "BAND_13_15")
        self.assertEqual(AgePolicy.get_age_band(17), "BAND_16_17")

if __name__ == "__main__":
    unittest.main()
