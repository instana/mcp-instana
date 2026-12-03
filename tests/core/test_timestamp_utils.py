"""
Tests for Timestamp Utility Module

This module contains comprehensive tests for the timestamp utility functions.
"""

import math
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from src.core.timestamp_utils import (
    MS_PER_DAY,
    MS_PER_HOUR,
    MS_PER_MINUTE,
    MS_PER_MONTH,
    MS_PER_WEEK,
    TIMEZONE_ALIASES,
    build_time_params,
    check_time_order,
    convert_datetime_param,
    convert_datetime_params,
    convert_nested_datetime_param,
    convert_time_range_to_window_size,
    convert_to_timestamp,
    default_window,
    epoch_ms_to_utc,
    get_current_timestamp,
    is_utc_zone,
    parse_datetime_string,
    parse_relative_offset_ms,
    parse_timezone,
    utc_now,
    utc_now_iso,
    utc_now_ms,
)


class TestParseTimezone(unittest.TestCase):
    """Test parse_timezone function"""

    def test_parse_timezone_with_alias(self):
        """Test parsing timezone with common alias"""
        tz = parse_timezone("IST")
        self.assertEqual(datetime(2026, 3, 19, tzinfo=tz).tzname(), "IST")

    def test_parse_timezone_with_iana_name(self):
        """Test parsing timezone with IANA name"""
        tz = parse_timezone("America/New_York")
        self.assertEqual(str(tz), "America/New_York")

    def test_parse_timezone_utc(self):
        """Test parsing UTC timezone"""
        tz = parse_timezone("UTC")
        self.assertEqual(str(tz), "UTC")

    def test_parse_timezone_invalid_raises_error(self):
        """Test that an unknown timezone raises instead of silently defaulting to UTC"""
        with self.assertRaises(ValueError) as ctx:
            parse_timezone("Invalid/Timezone")
        self.assertIn("Unknown timezone 'Invalid/Timezone'", str(ctx.exception))

    def test_convert_to_timestamp_unknown_timezone_returns_error(self):
        """Test that callers report an unknown timezone as an error dict"""
        result = convert_to_timestamp("2026-03-10 14:00:00", "Bogus")
        self.assertIn("error", result)
        self.assertIn("Unknown timezone", result["error"])

    def test_convert_datetime_param_unknown_timezone_returns_error(self):
        """Test that a typo such as '|ISTT' is reported, not treated as UTC"""
        result = convert_datetime_param("2026-03-10 14:00:00|ISTT", "to")
        self.assertIn("error", result)
        self.assertIn("Unknown timezone 'ISTT'", result["error"])

    def test_parse_timezone_case_insensitive_alias(self):
        """Test that timezone aliases are case-insensitive"""
        tz = parse_timezone("ist")
        self.assertEqual(datetime(2026, 3, 19, tzinfo=tz).tzname(), "IST")

    def test_parse_timezone_case_insensitive_iana_name(self):
        """IANA names resolve in any case and always carry the canonical key"""
        for given, canonical in (
            ("asia/kolkata", "Asia/Kolkata"),
            ("ASIA/KOLKATA", "Asia/Kolkata"),
            ("america/new_york", "America/New_York"),
            ("America/NEW_YORK", "America/New_York"),
            ("europe/london", "Europe/London"),
            ("etc/gmt-10", "Etc/GMT-10"),
        ):
            with self.subTest(given=given):
                self.assertEqual(parse_timezone(given).key, canonical)

    def test_parse_timezone_iana_case_insensitive_on_case_sensitive_tz_database(self):
        """
        Linux containers look zone files up case-sensitively (macOS and Windows do not).
        Reproduce that by restricting zoneinfo to the bundled 'tzdata' package, where
        ZoneInfo('asia/kolkata') raises, and check that parse_timezone still resolves it.
        """
        import zoneinfo

        original_path = zoneinfo.TZPATH
        zoneinfo.reset_tzpath(to=[])
        try:
            with self.assertRaises(zoneinfo.ZoneInfoNotFoundError):
                ZoneInfo("asia/kolkata")
            self.assertEqual(parse_timezone("asia/kolkata").key, "Asia/Kolkata")
            self.assertEqual(parse_timezone("America/new_york").key, "America/New_York")
        finally:
            zoneinfo.reset_tzpath(to=list(original_path))

    def test_parse_timezone_lower_case_iana_name_in_datetime_param(self):
        """The case-insensitive lookup also applies to the '|zone' form"""
        result = convert_datetime_param("2026-03-19 14:47:00|asia/kolkata", "to")
        self.assertNotIn("error", result)
        self.assertEqual(result["value"], int(datetime(2026, 3, 19, 9, 17, tzinfo=ZoneInfo("UTC")).timestamp() * 1000))

    def test_parse_timezone_close_but_wrong_iana_name_still_rejected(self):
        """Case folding must not turn typos into valid zones"""
        for bad in ("Asia/Kolkatta", "Asia/Kolkata ", "Asia-Kolkata"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_timezone(bad)


class TestParseDatetimeString(unittest.TestCase):
    """Test parse_datetime_string function"""

    def test_parse_datetime_format_1(self):
        """Test parsing '10 March 2026, 2:00 PM' format"""
        dt = parse_datetime_string("10 March 2026, 2:00 PM", "UTC")
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.month, 3)
        self.assertEqual(dt.day, 10)
        self.assertEqual(dt.hour, 14)
        self.assertEqual(dt.minute, 0)

    def test_parse_datetime_format_2(self):
        """Test parsing '10 March 2026, 2 PM' format"""
        dt = parse_datetime_string("10 March 2026, 2 PM", "UTC")
        self.assertEqual(dt.hour, 14)
        self.assertEqual(dt.minute, 0)

    def test_parse_datetime_format_3(self):
        """Test parsing 'March 10, 2026 2:00 PM' format"""
        dt = parse_datetime_string("March 10, 2026 2:00 PM", "UTC")
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.month, 3)
        self.assertEqual(dt.day, 10)

    def test_parse_datetime_format_4(self):
        """Test parsing '2026-03-10 14:00:00' format"""
        dt = parse_datetime_string("2026-03-10 14:00:00", "UTC")
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.hour, 14)

    def test_parse_datetime_format_5(self):
        """Test parsing '2026-03-10T14:00:00' format"""
        dt = parse_datetime_string("2026-03-10T14:00:00", "UTC")
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.hour, 14)

    def test_parse_datetime_with_timezone(self):
        """Test parsing datetime with IST timezone"""
        dt = parse_datetime_string("10 March 2026, 2:00 PM", "IST")
        self.assertEqual(dt.tzname(), "IST")

    def test_parse_datetime_with_embedded_timezone(self):
        """Test parsing datetime with timezone in the string"""
        dt = parse_datetime_string("10 March 2026, 2:00 PM IST", "UTC")
        # Should use IST from the string, not UTC
        self.assertEqual(dt.tzname(), "IST")

    def test_parse_datetime_invalid_format_raises_error(self):
        """Test that invalid format raises ValueError"""
        with self.assertRaises(ValueError) as context:
            parse_datetime_string("invalid date format", "UTC")
        self.assertIn("Unable to parse datetime string", str(context.exception))

    def test_parse_datetime_slash_format(self):
        """Test parsing '10/03/2026 14:00' format"""
        dt = parse_datetime_string("10/03/2026 14:00", "UTC")
        self.assertEqual(dt.day, 10)
        self.assertEqual(dt.hour, 14)

    def test_parse_datetime_iso8601_with_z_suffix(self):
        """Test parsing ISO 8601 format with Z suffix (UTC indicator)"""
        dt = parse_datetime_string("2023-10-10T00:00:00Z", "UTC")
        self.assertEqual(dt.year, 2023)
        self.assertEqual(dt.month, 10)
        self.assertEqual(dt.day, 10)
        self.assertEqual(dt.hour, 0)
        self.assertEqual(dt.minute, 0)
        self.assertEqual(str(dt.tzinfo), "UTC")

    def test_parse_datetime_iso8601_with_z_suffix_ignores_provided_timezone(self):
        """Test that Z suffix forces UTC regardless of provided timezone"""
        dt = parse_datetime_string("2023-10-10T14:30:00Z", "IST")
        # Should use UTC from Z suffix, not IST
        self.assertEqual(str(dt.tzinfo), "UTC")
        self.assertEqual(dt.hour, 14)

    def test_parse_datetime_midnight_am_format(self):
        """Test parsing '10 October 2023, 00:00 AM' format"""
        dt = parse_datetime_string("10 October 2023, 00:00 AM", "UTC")
        self.assertEqual(dt.year, 2023)
        self.assertEqual(dt.month, 10)
        self.assertEqual(dt.day, 10)
        self.assertEqual(dt.hour, 0)
        self.assertEqual(dt.minute, 0)

    def test_parse_datetime_midnight_am_format_with_timezone(self):
        """Test parsing midnight AM format with IST timezone"""
        dt = parse_datetime_string("10 October 2023, 00:00 AM", "IST")
        self.assertEqual(dt.hour, 0)
        self.assertEqual(dt.tzname(), "IST")

    def test_yearless_dd_month_comma_time(self):
        """'10 March, 2:00 PM' — no year — should default to current UTC year"""
        current_year = datetime.now(ZoneInfo("UTC")).year
        dt = parse_datetime_string("10 March, 2:00 PM", "UTC")
        self.assertEqual(dt.year, current_year)
        self.assertEqual(dt.month, 3)
        self.assertEqual(dt.day, 10)
        self.assertEqual(dt.hour, 14)
        self.assertEqual(dt.minute, 0)

    def test_yearless_uses_year_in_target_timezone(self):
        """Around New Year the year comes from the target timezone, not UTC"""
        from unittest.mock import patch

        class FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                # 2025-12-31 20:00 UTC == 2026-01-01 01:30 in Asia/Kolkata
                return cls(2025, 12, 31, 20, 0, tzinfo=ZoneInfo("UTC")).astimezone(tz)

        with patch("src.core.timestamp_utils.datetime", FakeDatetime):
            self.assertEqual(parse_datetime_string("10 March, 2:00 PM", "UTC").year, 2025)
            self.assertEqual(parse_datetime_string("10 March, 2:00 PM", "IST").year, 2026)

    def test_yearless_dd_month_comma_hour_only(self):
        """'10 March, 2 PM' — no year — should default to current UTC year"""
        current_year = datetime.now(ZoneInfo("UTC")).year
        dt = parse_datetime_string("10 March, 2 PM", "UTC")
        self.assertEqual(dt.year, current_year)
        self.assertEqual(dt.month, 3)
        self.assertEqual(dt.day, 10)
        self.assertEqual(dt.hour, 14)

    def test_yearless_month_dd_comma_time(self):
        """'March 10, 2:00 PM' — no year — should default to current UTC year"""
        current_year = datetime.now(ZoneInfo("UTC")).year
        dt = parse_datetime_string("March 10, 2:00 PM", "UTC")
        self.assertEqual(dt.year, current_year)
        self.assertEqual(dt.month, 3)
        self.assertEqual(dt.day, 10)
        self.assertEqual(dt.hour, 14)

    def test_yearless_with_ist_timezone(self):
        """'26 October, 9:00 AM' with IST tz — should default to current year, apply IST offset"""
        current_year = datetime.now(ZoneInfo("UTC")).year
        dt = parse_datetime_string("26 October, 9:00 AM", "IST")
        self.assertEqual(dt.year, current_year)
        self.assertEqual(dt.month, 10)
        self.assertEqual(dt.day, 26)
        self.assertEqual(dt.hour, 9)
        self.assertEqual(dt.tzname(), "IST")

    def test_yearless_with_embedded_ist_timezone(self):
        """'26 October, 9:00 AM IST' — inline timezone extracted, current year assumed"""
        current_year = datetime.now(ZoneInfo("UTC")).year
        dt = parse_datetime_string("26 October, 9:00 AM IST")
        self.assertEqual(dt.year, current_year)
        self.assertEqual(dt.month, 10)
        self.assertEqual(dt.day, 26)
        self.assertEqual(dt.hour, 9)
        self.assertEqual(dt.tzname(), "IST")

    def test_yearless_no_comma_format(self):
        """'10 March 2:00 PM' (no comma) — no year — should default to current UTC year"""
        current_year = datetime.now(ZoneInfo("UTC")).year
        dt = parse_datetime_string("10 March 2:00 PM", "UTC")
        self.assertEqual(dt.year, current_year)
        self.assertEqual(dt.month, 3)
        self.assertEqual(dt.day, 10)
        self.assertEqual(dt.hour, 14)

    def test_abbreviated_month_yearless(self):
        """Abbreviated month ('Oct') must parse the same as the full name ('October')."""
        dt_full = parse_datetime_string("26 October, 9:00 AM", "IST")
        dt_abbr = parse_datetime_string("26 Oct, 9:00 AM", "IST")
        self.assertEqual(dt_full, dt_abbr)

    def test_abbreviated_month_with_year(self):
        """Abbreviated month with explicit year: '10 Mar 2026, 2:00 PM'."""
        dt = parse_datetime_string("10 Mar 2026, 2:00 PM", "UTC")
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.month, 3)
        self.assertEqual(dt.day, 10)
        self.assertEqual(dt.hour, 14)

    def test_abbreviated_month_no_comma(self):
        """No-comma abbreviated month: '26 Oct 9:00 AM'."""
        current_year = datetime.now(ZoneInfo("UTC")).year
        dt = parse_datetime_string("26 Oct 9:00 AM", "UTC")
        self.assertEqual(dt.year, current_year)
        self.assertEqual(dt.month, 10)
        self.assertEqual(dt.day, 26)

    def test_yearless_24_hour_times(self):
        """24-hour year-less input parses, with and without a comma, full or abbreviated month."""
        current_year = datetime.now(ZoneInfo("UTC")).year
        cases = [("26 Oct 14:00", 10, 26, 14, 0), ("10 March, 18:30", 3, 10, 18, 30),
                 ("October 26 09:00", 10, 26, 9, 0), ("10 March 14:00", 3, 10, 14, 0),
                 ("March 10, 14:00", 3, 10, 14, 0), ("Oct 26, 14:00", 10, 26, 14, 0),
                 ("10 March, 00:00", 3, 10, 0, 0)]
        for text, month, day, hour, minute in cases:
            with self.subTest(text=text):
                dt = parse_datetime_string(text, "UTC")
                self.assertEqual((dt.year, dt.month, dt.day, dt.hour, dt.minute),
                                 (current_year, month, day, hour, minute))

    def test_yearless_date_only_is_midnight(self):
        for text, month, day in (("10 March", 3, 10), ("March 10", 3, 10), ("26 Oct", 10, 26)):
            with self.subTest(text=text):
                dt = parse_datetime_string(text, "UTC")
                self.assertEqual((dt.month, dt.day, dt.hour, dt.minute), (month, day, 0, 0))

    def test_yearless_24_hour_with_zone(self):
        dt = parse_datetime_string("26 Oct 14:00 IST", "UTC")
        self.assertEqual((dt.month, dt.day, dt.hour, dt.tzname()), (10, 26, 14, "IST"))
        self.assertEqual(convert_datetime_param("26 Oct 14:00|IST", "x")["converted"], True)

    def test_yearless_12_hour_forms_still_win(self):
        """A trailing AM/PM keeps its 12-hour meaning."""
        self.assertEqual(parse_datetime_string("10 March, 2:00 PM", "UTC").hour, 14)
        self.assertEqual(parse_datetime_string("10 March, 2:00 AM", "UTC").hour, 2)

    def test_yearless_invalid_forms_are_rejected(self):
        for text in ("10 March 14", "10 March 25:00", "31 April 14:00"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_datetime_string(text, "UTC")

    def test_abbreviated_months_with_and_without_comma(self):
        """Jan/Sep/Oct abbreviations parse with and without a comma after the day-month."""
        cases = [("5 Jan, 9:00 AM", 1, 5), ("5 Jan 9:00 AM", 1, 5),
                 ("12 Sep, 9:00 AM", 9, 12), ("12 Sep 9:00 AM", 9, 12),
                 ("26 Oct, 9:00 AM", 10, 26), ("26 Oct 9:00 AM", 10, 26)]
        for text, month, day in cases:
            with self.subTest(text=text):
                dt = parse_datetime_string(text, "UTC")
                self.assertEqual((dt.month, dt.day, dt.hour), (month, day, 9))

    def test_convert_datetime_param_abbreviated_month_with_zone(self):
        """The router-doc example '26 Oct, 9:00 AM|IST' converts successfully."""
        result = convert_datetime_param("26 Oct, 9:00 AM|IST", "x")
        self.assertNotIn("error", result)
        self.assertTrue(result["converted"])

    @staticmethod
    def _clock_in_year(year):
        """Patch the module's datetime so 'now' is 12:00 UTC on 1 June of the given year."""
        class FrozenDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(year, 6, 1, 12, 0, tzinfo=tz)
        return patch("src.core.timestamp_utils.datetime", FrozenDatetime)

    def test_yearless_leap_day_in_leap_year(self):
        """'29 February' succeeds when the (patched) current year is a leap year, whatever year it really is."""
        for year in (2024, 2028):
            with self.subTest(year=year), self._clock_in_year(year):
                dt = parse_datetime_string("29 February, 2:00 PM", "UTC")
                self.assertEqual((dt.year, dt.month, dt.day, dt.hour), (year, 2, 29, 14))

    def test_yearless_leap_day_in_non_leap_year(self):
        """'29 February' raises ValueError (not a silent fallback) when the patched year is not a leap year."""
        for year in (2025, 2026, 2100):
            with self.subTest(year=year), self._clock_in_year(year):
                with self.assertRaises(ValueError):
                    parse_datetime_string("29 February, 2:00 PM", "UTC")

    def test_yearless_year_follows_the_target_timezone(self):
        """Just before New Year in UTC it is already next year in Asia/Kolkata, and that year is substituted."""
        class NewYearEve(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 31, 20, 0, tzinfo=ZoneInfo("UTC")).astimezone(tz)
        with patch("src.core.timestamp_utils.datetime", NewYearEve):
            self.assertEqual(parse_datetime_string("5 January, 9:00 AM", "UTC").year, 2026)
            self.assertEqual(parse_datetime_string("5 January, 9:00 AM", "IST").year, 2027)

    def test_explicit_year_still_takes_priority(self):
        """A fully-specified string must NOT be overridden by the current year"""
        dt = parse_datetime_string("26 October 2025, 9:00 AM", "UTC")
        self.assertEqual(dt.year, 2025)
        self.assertEqual(dt.month, 10)
        self.assertEqual(dt.day, 26)


class TestUserNamedTimezone(unittest.TestCase):
    """How a timezone named by the user (e.g. IST) reaches the timestamp"""

    # 2026-03-19 14:47 IST == 09:17 UTC
    EXPECTED_MS = int(datetime(2026, 3, 19, 9, 17, tzinfo=ZoneInfo("UTC")).timestamp() * 1000)

    def test_pipe_form_applies_ist(self):
        result = convert_datetime_param("2026-03-19 14:47:00|IST", "to")
        self.assertEqual(result["value"], self.EXPECTED_MS)
        self.assertEqual(result["timezone"], "IST")

    def test_inline_form_applies_ist(self):
        result = convert_datetime_param("19 March 2026, 2:47 PM IST", "to")
        self.assertEqual(result["value"], self.EXPECTED_MS)

    def test_inline_form_is_case_insensitive(self):
        result = convert_datetime_param("19 March 2026, 2:47 PM ist", "to")
        self.assertEqual(result["value"], self.EXPECTED_MS)

    def test_no_zone_defaults_to_utc(self):
        result = convert_datetime_param("2026-03-19 14:47:00", "to")
        self.assertEqual(result["value"], self.EXPECTED_MS + 5.5 * 3600 * 1000)

    def test_pipe_and_inline_agree(self):
        pipe = convert_datetime_param("19 March 2026, 2:47 PM|IST", "to")["value"]
        inline = convert_datetime_param("19 March 2026, 2:47 PM IST", "to")["value"]
        self.assertEqual(pipe, inline)

    def test_am_pm_is_not_treated_as_zone(self):
        dt = parse_datetime_string("19 March 2026, 2:47 PM", "IST")
        self.assertEqual(dt.tzname(), "IST")
        self.assertEqual(dt.hour, 14)

    def test_inline_unknown_zone_reports_unknown_timezone(self):
        """'XYZ' is not an alias: report it clearly instead of 'Unable to parse'"""
        with self.assertRaises(ValueError) as ctx:
            parse_datetime_string("19 March 2026, 2:47 PM XYZ", "UTC")
        self.assertIn("Unknown timezone 'XYZ'", str(ctx.exception))

    def test_inline_zone_is_case_insensitive(self):
        """A lowercase unknown zone is reported like an uppercase one; a lowercase known one is applied."""
        with self.assertRaises(ValueError) as ctx:
            parse_datetime_string("10 March 2026, 2:00 PM xyz", "UTC")
        self.assertIn("Unknown timezone 'xyz'", str(ctx.exception))
        self.assertEqual(parse_datetime_string("10 March 2026, 2:00 PM ist", "UTC").tzname(), "IST")

    def test_inline_iana_zone_names(self):
        """Space-separated IANA names work, in any case, including multi-slash and +/- names."""
        for text, key in (("2026-03-10 14:00:00 Asia/Kolkata", "Asia/Kolkata"),
                          ("2026-03-10 14:00:00 asia/kolkata", "Asia/Kolkata"),
                          ("2026-03-10 14:00:00 America/Argentina/Buenos_Aires", "America/Argentina/Buenos_Aires"),
                          ("2026-03-10 14:00:00 Etc/GMT+5", "Etc/GMT+5"),
                          ("10 March 2026, 2:00 PM Asia/Kolkata", "Asia/Kolkata")):
            with self.subTest(text=text):
                dt = parse_datetime_string(text, "UTC")
                self.assertEqual(dt.tzinfo.key, key)
                self.assertEqual(dt.hour, 14)

    def test_inline_unknown_iana_name_reports_unknown_timezone(self):
        with self.assertRaises(ValueError) as ctx:
            parse_datetime_string("2026-03-10 14:00:00 Asia/Nowhere", "UTC")
        self.assertIn("Unknown timezone 'Asia/Nowhere'", str(ctx.exception))

    def test_inline_unknown_zone_with_unparseable_rest_reports_parse_error(self):
        """The zone-specific error is only used when the rest of the string is a valid datetime."""
        with self.assertRaises(ValueError) as ctx:
            parse_datetime_string("not a date XYZ", "UTC")
        self.assertIn("Unable to parse datetime string", str(ctx.exception))

    def test_yearless_date_ending_in_a_month_name_is_not_a_zone(self):
        """'10 March' / '26 Oct' end in a month word, which must not be mistaken for a zone token."""
        for text, month in (("10 March", 3), ("26 Oct", 10), ("5 Jan", 1)):
            with self.subTest(text=text):
                self.assertEqual(parse_datetime_string(text, "UTC").month, month)

    def test_inline_garbage_still_reports_parse_error(self):
        with self.assertRaises(ValueError) as ctx:
            parse_datetime_string("19 March 2026, 2:47 PM tomorrow", "UTC")
        self.assertIn("Unable to parse datetime string", str(ctx.exception))

    def test_z_with_conflicting_inline_zone_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            parse_datetime_string("2026-03-19T14:47:00Z IST", "UTC")
        self.assertIn("ends with 'Z'", str(ctx.exception))

    def test_z_with_inline_utc_allowed(self):
        dt = parse_datetime_string("2026-03-19T14:47:00Z UTC", "UTC")
        self.assertEqual(dt.hour, 14)

    def test_z_with_pipe_zone_rejected(self):
        result = convert_datetime_param("2026-03-19T14:47:00Z|IST", "to")
        self.assertIn("error", result)

    def test_z_with_pipe_utc_aliases_accepted(self):
        for zone in ("UTC", "GMT", "Zulu", "Etc/UTC", "Etc/GMT"):
            with self.subTest(zone=zone):
                result = convert_datetime_param(f"2026-03-19T14:47:00Z|{zone}", "to")
                self.assertNotIn("error", result)
                self.assertEqual(result["value"], 1773931620000)

    def test_is_utc_zone(self):
        for zone in ("Z", "z", "UTC", "gmt", "Zulu", "Etc/UTC", " UTC "):
            self.assertTrue(is_utc_zone(zone), zone)
        for zone in ("IST", "America/New_York", "Bogus"):
            self.assertFalse(is_utc_zone(zone), zone)


class TestConvertToTimestamp(unittest.TestCase):
    """Test convert_to_timestamp function"""

    def test_convert_to_timestamp_success_milliseconds(self):
        """Test successful conversion to milliseconds"""
        result = convert_to_timestamp("10 March 2026, 2:00 PM", "UTC", "milliseconds")
        self.assertIn("success", result)
        self.assertTrue(result["success"])
        self.assertIn("timestamp", result)
        self.assertIsInstance(result["timestamp"], int)
        self.assertEqual(result["unit"], "milliseconds")

    def test_convert_to_timestamp_success_seconds(self):
        """Test successful conversion to seconds"""
        result = convert_to_timestamp("10 March 2026, 2:00 PM", "UTC", "seconds")
        self.assertTrue(result["success"])
        self.assertEqual(result["unit"], "seconds")

    def test_convert_to_timestamp_with_ist(self):
        """Test conversion with IST timezone"""
        result = convert_to_timestamp("10 March 2026, 2:00 PM", "IST", "milliseconds")
        self.assertTrue(result["success"])
        self.assertEqual(result["timezone"], "IST")

    def test_convert_to_timestamp_empty_datetime_str(self):
        """Test with empty datetime string"""
        result = convert_to_timestamp("", "UTC")
        self.assertIn("error", result)
        self.assertIn("cannot be empty", result["error"])

    def test_convert_to_timestamp_whitespace_datetime_str(self):
        """Test with whitespace-only datetime string"""
        result = convert_to_timestamp("   ", "UTC")
        self.assertIn("error", result)

    def test_convert_to_timestamp_empty_timezone(self):
        """Test with empty timezone (should default to UTC)"""
        result = convert_to_timestamp("10 March 2026, 2:00 PM", "")
        self.assertTrue(result["success"])
        self.assertEqual(result["timezone"], "UTC")

    def test_convert_to_timestamp_invalid_output_unit(self):
        """Test with invalid output unit"""
        result = convert_to_timestamp("10 March 2026, 2:00 PM", "UTC", "invalid")
        self.assertIn("error", result)
        self.assertIn("Invalid output_unit", result["error"])

    def test_convert_to_timestamp_invalid_datetime_format(self):
        """Test with invalid datetime format"""
        result = convert_to_timestamp("not a valid date", "UTC")
        self.assertIn("error", result)

    def test_convert_to_timestamp_includes_timezone_offset(self):
        """Test that result includes timezone offset"""
        result = convert_to_timestamp("10 March 2026, 2:00 PM", "IST")
        self.assertIn("timezone_offset", result)
        self.assertIn("parsed_datetime", result)


class TestGetCurrentTimestamp(unittest.TestCase):
    """Test get_current_timestamp function"""

    def test_get_current_timestamp_milliseconds(self):
        """Test getting current timestamp in milliseconds"""
        result = get_current_timestamp("UTC", "milliseconds")
        self.assertTrue(result["success"])
        self.assertIn("timestamp", result)
        self.assertIsInstance(result["timestamp"], int)
        self.assertEqual(result["unit"], "milliseconds")

    def test_get_current_timestamp_seconds(self):
        """Test getting current timestamp in seconds"""
        result = get_current_timestamp("UTC", "seconds")
        self.assertTrue(result["success"])
        self.assertEqual(result["unit"], "seconds")

    def test_get_current_timestamp_with_timezone(self):
        """Test getting current timestamp with specific timezone"""
        result = get_current_timestamp("IST", "milliseconds")
        self.assertTrue(result["success"])
        self.assertEqual(result["timezone"], "IST")

    def test_get_current_timestamp_invalid_unit(self):
        """Test with invalid output unit"""
        result = get_current_timestamp("UTC", "invalid")
        self.assertIn("error", result)
        self.assertIn("Invalid output_unit", result["error"])

    def test_get_current_timestamp_includes_datetime(self):
        """Test that result includes current datetime"""
        result = get_current_timestamp("UTC")
        self.assertIn("current_datetime", result)
        self.assertIn("timezone_offset", result)


class TestConvertDatetimeParam(unittest.TestCase):
    """Test convert_datetime_param function"""

    def test_convert_datetime_param_none_value(self):
        """Test with None value"""
        result = convert_datetime_param(None, "to")
        self.assertIsNone(result["value"])
        self.assertFalse(result["converted"])

    def test_convert_datetime_param_numeric_value(self):
        """Test with numeric value (no conversion)"""
        result = convert_datetime_param(1234567890000, "to")
        self.assertEqual(result["value"], 1234567890000)
        self.assertFalse(result["converted"])

    def test_convert_datetime_param_string_with_timezone(self):
        """Test with datetime string including timezone"""
        result = convert_datetime_param("10 March 2026, 2:00 PM|IST", "to")
        self.assertTrue(result["converted"])
        self.assertEqual(result["timezone"], "IST")
        self.assertIsInstance(result["value"], int)

    def test_convert_datetime_param_string_without_timezone(self):
        """Test with datetime string without timezone (uses default)"""
        result = convert_datetime_param("10 March 2026, 2:00 PM", "to", "UTC")
        self.assertTrue(result["converted"])
        self.assertEqual(result["timezone"], "UTC")

    def test_convert_datetime_param_now(self):
        """'now' resolves to the current epoch milliseconds, case-insensitive"""
        import time
        for value in ("now", " NOW ", "Now|IST"):
            before = int(time.time() * 1000)
            result = convert_datetime_param(value, "start")
            after = int(time.time() * 1000)
            self.assertTrue(result["converted"])
            self.assertNotIn("error", result)
            self.assertGreaterEqual(result["value"], before)
            self.assertLessEqual(result["value"], after)

    def test_convert_datetime_param_now_seconds(self):
        """'now' honours output_unit"""
        import time
        result = convert_datetime_param("now", "start", output_unit="seconds")
        self.assertLessEqual(abs(result["value"] - int(time.time())), 1)

    def test_convert_datetime_param_invalid_datetime(self):
        """Test with invalid datetime string"""
        result = convert_datetime_param("invalid date", "to")
        self.assertIn("error", result)
        self.assertFalse(result["converted"])

    def test_convert_datetime_param_non_string_non_numeric(self):
        """Test with non-string, non-numeric value"""
        result = convert_datetime_param(["list"], "to")
        self.assertEqual(result["value"], ["list"])
        self.assertFalse(result["converted"])

    def test_convert_datetime_param_zero_returns_error(self):
        """0 is 1970-01-01 — must return an error, not a pass-through."""
        result = convert_datetime_param(0, "to")
        self.assertIn("error", result)
        self.assertIsNone(result["value"])
        self.assertFalse(result["converted"])
        self.assertIn("1970-01-01", result["error"])

    def test_convert_datetime_param_negative_returns_error(self):
        """Negative timestamps are invalid."""
        result = convert_datetime_param(-1, "to")
        self.assertIn("error", result)
        self.assertIsNone(result["value"])

    def test_convert_datetime_param_bool_returns_error(self):
        """bool is a subclass of int; True/False must not be treated as timestamps."""
        for val in (True, False):
            with self.subTest(val=val):
                result = convert_datetime_param(val, "to")
                self.assertIn("error", result)
                self.assertIsNone(result["value"])

    def test_convert_datetime_param_valid_numeric_passes_through(self):
        """A plausible 13-digit timestamp passes through unchanged."""
        result = convert_datetime_param(1773151200000, "to")
        self.assertEqual(result["value"], 1773151200000)
        self.assertFalse(result["converted"])
        self.assertNotIn("error", result)

    def test_convert_datetime_param_relative_past(self):
        """'yesterday' and '<N> <unit> ago' resolve relative to the current UTC time."""
        cases = {
            "yesterday": 86_400_000,
            "30 minutes ago": 30 * 60_000,
            "2 hours ago": 2 * 3_600_000,
            "2 days ago": 2 * 86_400_000,
            "1 week ago": 604_800_000,
            "45 secs ago": 45_000,
            "  3 Days AGO ": 3 * 86_400_000,
        }
        for text, offset in cases.items():
            with self.subTest(text=text):
                before = utc_now_ms()
                result = convert_datetime_param(text, "from_time")
                after = utc_now_ms()
                self.assertTrue(result["converted"])
                self.assertEqual(result["timezone"], "UTC")
                self.assertGreaterEqual(result["value"], before - offset)
                self.assertLessEqual(result["value"], after - offset)

    def test_convert_datetime_param_relative_past_seconds_unit(self):
        """output_unit='seconds' yields epoch seconds."""
        before = utc_now_ms() // 1000
        result = convert_datetime_param("1 hour ago", "from_time", output_unit="seconds")
        after = utc_now_ms() // 1000
        self.assertGreaterEqual(result["value"], before - 3600)
        self.assertLessEqual(result["value"], after - 3600)

    def test_convert_datetime_param_relative_past_zero_amount_is_error(self):
        """'0 days ago' is not a recognised relative expression and falls through to parsing."""
        result = convert_datetime_param("0 days ago", "from_time")
        self.assertIn("error", result)


class TestConvertDatetimeParams(unittest.TestCase):
    """Test convert_datetime_params function"""

    def test_convert_datetime_params_multiple_params(self):
        """Test converting multiple parameters"""
        params = {
            "from_time": "10 March 2026, 1:00 PM|IST",
            "to_time": "10 March 2026, 2:00 PM|IST"
        }
        result = convert_datetime_params(params, ["from_time", "to_time"])
        self.assertIn("params", result)
        self.assertIn("conversions", result)
        self.assertTrue(result["conversions"]["from_time"]["converted"])
        self.assertTrue(result["conversions"]["to_time"]["converted"])

    def test_convert_datetime_params_mixed_types(self):
        """Test with mix of string and numeric values"""
        params = {
            "from_time": "10 March 2026, 1:00 PM|IST",
            "to_time": 1234567890000
        }
        result = convert_datetime_params(params, ["from_time", "to_time"])
        self.assertTrue(result["conversions"]["from_time"]["converted"])
        self.assertFalse(result["conversions"]["to_time"]["converted"])

    def test_convert_datetime_params_missing_param(self):
        """Test with parameter not in params dict"""
        params = {"from_time": "10 March 2026, 1:00 PM|IST"}
        result = convert_datetime_params(params, ["from_time", "to_time"])
        self.assertIn("params", result)
        self.assertIn("from_time", result["conversions"])
        self.assertNotIn("to_time", result["conversions"])

    def test_convert_datetime_params_conversion_error(self):
        """Test with invalid datetime causing error"""
        params = {"from_time": "invalid date"}
        result = convert_datetime_params(params, ["from_time"])
        self.assertIn("error", result)
        self.assertIn("param_name", result)

    def test_convert_datetime_params_empty_list(self):
        """Test with empty parameter list"""
        params = {"from_time": "10 March 2026, 1:00 PM|IST"}
        result = convert_datetime_params(params, [])
        self.assertEqual(result["params"], params)
        self.assertEqual(result["conversions"], {})


class TestConvertNestedDatetimeParam(unittest.TestCase):
    """Test convert_nested_datetime_param function"""

    def test_convert_nested_datetime_param_success(self):
        """Test successful nested parameter conversion"""
        params = {
            "time_frame": {
                "to": "10 March 2026, 2:00 PM|IST",
                "windowSize": 3600000
            }
        }
        result = convert_nested_datetime_param(params, "time_frame", "to")
        self.assertTrue(result["converted"])
        self.assertEqual(result["timezone"], "IST")
        self.assertIsInstance(result["params"]["time_frame"]["to"], int)

    def test_conversion_does_not_mutate_input_or_clone_unrelated_values(self):
        """Only the converted branch is copied: the input is untouched and other values are shared, not cloned."""
        class Unclonable:
            def __deepcopy__(self, memo):
                raise AssertionError("params must not be deep-copied")

        context, sibling = Unclonable(), {"keep": "me"}
        params = {"time_frame": {"to": "2026-03-10T14:00:00Z", "windowSize": 3600000},
                  "ctx": context, "other": sibling}
        result = convert_nested_datetime_param(params, "time_frame", "to")
        updated = result["params"]
        self.assertEqual(updated["time_frame"], {"to": 1773151200000, "windowSize": 3600000})
        self.assertEqual(params["time_frame"]["to"], "2026-03-10T14:00:00Z")
        self.assertIsNot(updated, params)
        self.assertIsNot(updated["time_frame"], params["time_frame"])
        self.assertIs(updated["ctx"], context)
        self.assertIs(updated["other"], sibling)

    def test_convert_nested_datetime_param_parent_not_dict(self):
        """Test when parent is not a dictionary"""
        params = {"time_frame": "not a dict"}
        result = convert_nested_datetime_param(params, "time_frame", "to")
        self.assertFalse(result["converted"])

    def test_convert_nested_datetime_param_parent_missing(self):
        """Test when parent key doesn't exist"""
        params = {"other_key": {}}
        result = convert_nested_datetime_param(params, "time_frame", "to")
        self.assertFalse(result["converted"])

    def test_convert_nested_datetime_param_nested_key_missing(self):
        """Test when nested key doesn't exist"""
        params = {"time_frame": {"windowSize": 3600000}}
        result = convert_nested_datetime_param(params, "time_frame", "to")
        self.assertFalse(result["converted"])

    def test_convert_nested_datetime_param_numeric_value(self):
        """Test when nested value is already numeric"""
        params = {"time_frame": {"to": 1234567890000}}
        result = convert_nested_datetime_param(params, "time_frame", "to")
        self.assertFalse(result["converted"])

    def test_convert_nested_datetime_param_conversion_error(self):
        """Test when conversion fails"""
        params = {"time_frame": {"to": "invalid date"}}
        result = convert_nested_datetime_param(params, "time_frame", "to")
        self.assertIn("error", result)
        self.assertFalse(result["converted"])

    def test_convert_nested_datetime_param_zero_drops_key(self):
        """'to': 0 must be dropped so the API defaults to now, not 1970-01-01."""
        params = {"timeFrame": {"to": 0, "windowSize": 3600000}}
        result = convert_nested_datetime_param(params, "timeFrame", "to")
        self.assertTrue(result["converted"])
        self.assertNotIn("to", result["params"]["timeFrame"])
        self.assertEqual(result["params"]["timeFrame"]["windowSize"], 3600000)

    def test_convert_nested_datetime_param_none_drops_key(self):
        """'to': None must also be dropped."""
        params = {"timeFrame": {"to": None, "windowSize": 3600000}}
        result = convert_nested_datetime_param(params, "timeFrame", "to")
        self.assertTrue(result["converted"])
        self.assertNotIn("to", result["params"]["timeFrame"])

    def test_convert_nested_datetime_param_real_value_untouched(self):
        """A real numeric timestamp must NOT be dropped."""
        params = {"timeFrame": {"to": 1773151200000, "windowSize": 3600000}}
        result = convert_nested_datetime_param(params, "timeFrame", "to")
        self.assertNotIn("error", result)
        self.assertEqual(result["params"]["timeFrame"]["to"], 1773151200000)


class TestTimezoneAliases(unittest.TestCase):
    """Test TIMEZONE_ALIASES constant"""

    # alias -> (UTC offset in hours in January 2026, UTC offset in hours in July 2026)
    EXPECTED_OFFSETS = {
        "UTC": (0, 0), "GMT": (0, 0),
        # no DST
        "IST": (5.5, 5.5), "JST": (9, 9), "KST": (9, 9), "SGT": (8, 8), "HKT": (8, 8), "PKT": (5, 5),
        "WIB": (7, 7), "MSK": (3, 3), "SAST": (2, 2), "WAT": (1, 1), "CAT": (2, 2), "EAT": (3, 3),
        # regional names follow local DST (northern and southern hemisphere)
        "ET": (-5, -4), "CT": (-6, -5), "MT": (-7, -6), "PT": (-8, -7),
        "CET": (1, 2), "EET": (2, 3), "WET": (0, 1),
        "AET": (11, 10), "NZT": (13, 12),
        # standard/daylight names are fixed all year
        "EST": (-5, -5), "EDT": (-4, -4), "CST": (-6, -6), "CDT": (-5, -5),
        "MST": (-7, -7), "MDT": (-6, -6), "PST": (-8, -8), "PDT": (-7, -7),
        "AKST": (-9, -9), "AKDT": (-8, -8), "HST": (-10, -10),
        "WEST": (1, 1), "CEST": (2, 2), "EEST": (3, 3),
        "AWST": (8, 8), "AEST": (10, 10), "AEDT": (11, 11), "NZST": (12, 12), "NZDT": (13, 13),
        # legacy spellings
        "EST5": (-5, -5), "PST8": (-8, -8),
    }

    @staticmethod
    def _offset_hours(alias, date_str, form):
        text = f"{date_str} 12:00:00"
        value = f"{text}|{alias}" if form == "pipe" else f"{text} {alias}"
        ms = convert_datetime_param(value, "to")["value"]
        utc_noon = int(datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo("UTC")).timestamp() * 1000)
        return (utc_noon - ms) / 3_600_000

    def test_every_alias_has_an_expected_offset(self):
        """Adding an alias must come with a test row"""
        self.assertEqual(set(TIMEZONE_ALIASES), set(self.EXPECTED_OFFSETS))

    def test_every_alias_resolves_to_correct_offset_in_all_forms(self):
        """Winter and summer, pipe and inline form, upper and lower case"""
        for alias, (winter, summer) in self.EXPECTED_OFFSETS.items():
            for date_str, expected in (("2026-01-15", winter), ("2026-07-15", summer)):
                for form in ("pipe", "inline"):
                    for name in (alias, alias.lower()):
                        with self.subTest(alias=name, date=date_str, form=form):
                            self.assertEqual(self._offset_hours(name, date_str, form), expected)

    def test_aest_is_always_utc_plus_10(self):
        """AEST was mapped to Sydney, which is UTC+11 in southern summer"""
        dt = parse_datetime_string("10 March 2026, 2:00 PM", "AEST")
        self.assertEqual(dt.strftime("%z"), "+1000")

    def test_aet_follows_sydney_dst(self):
        self.assertEqual(parse_datetime_string("10 March 2026, 2:00 PM", "AET").strftime("%z"), "+1100")
        self.assertEqual(parse_datetime_string("10 July 2026, 2:00 PM", "AET").strftime("%z"), "+1000")

    def test_pst_is_accepted(self):
        """PST used to fail with 'Unknown timezone' while EST worked"""
        result = convert_datetime_param("15 July 2026, 2:00 PM PST", "to")
        self.assertNotIn("error", result)
        self.assertEqual(result["value"], int(datetime(2026, 7, 15, 22, 0, tzinfo=ZoneInfo("UTC")).timestamp() * 1000))

    def test_no_zone_defaults_to_utc(self):
        result = convert_datetime_param("15 July 2026, 2:00 PM", "to")
        self.assertEqual(result["timezone"], "UTC")
        self.assertEqual(result["value"], int(datetime(2026, 7, 15, 14, 0, tzinfo=ZoneInfo("UTC")).timestamp() * 1000))

    def test_inline_form_reports_the_zone_actually_used(self):
        self.assertEqual(convert_datetime_param("15 July 2026, 2:00 PM ET", "to")["timezone"], "ET")
        self.assertEqual(convert_datetime_param("15 July 2026, 2:00 PM|ET", "to")["timezone"], "ET")

    def test_z_suffix_conflicts_with_non_utc_alias(self):
        for alias in ("ET", "PST", "AEST", "CET"):
            with self.subTest(alias=alias):
                self.assertIn("error", convert_datetime_param(f"2026-07-15T14:00:00Z|{alias}", "to"))

    def test_z_suffix_accepts_utc_equivalents(self):
        for alias in ("UTC", "GMT"):
            with self.subTest(alias=alias):
                self.assertNotIn("error", convert_datetime_param(f"2026-07-15T14:00:00Z|{alias}", "to"))

    def test_ambiguous_abbreviations_are_not_aliases(self):
        """BST is British or Bangladesh: callers must give an IANA name"""
        result = convert_datetime_param("15 July 2026, 2:00 PM|BST", "to")
        self.assertIn("Unknown timezone 'BST'", result["error"])

    def test_dst_gap_is_rejected(self):
        """2026-03-08 02:30 does not exist in New York (clocks jump 02:00 -> 03:00)"""
        for zone in ("ET", "America/New_York"):
            with self.subTest(zone=zone):
                result = convert_datetime_param(f"2026-03-08 02:30:00|{zone}", "to")
                self.assertIn("does not exist", result["error"])

    def test_dst_overlap_is_rejected(self):
        """2026-11-01 01:30 happens twice in New York"""
        result = convert_datetime_param("2026-11-01 01:30:00|ET", "to")
        self.assertIn("ambiguous", result["error"])

    def test_dst_boundaries_outside_the_transition_hour_work(self):
        # "start" is not a checked end-of-range name, so these fixed dates stay valid as the clock advances
        self.assertNotIn("error", convert_datetime_param("2026-03-08 01:59:00|ET", "start"))
        self.assertNotIn("error", convert_datetime_param("2026-03-08 03:00:00|ET", "start"))
        self.assertNotIn("error", convert_datetime_param("2026-11-01 00:59:00|ET", "start"))
        self.assertNotIn("error", convert_datetime_param("2026-11-01 02:00:00|ET", "start"))

    def test_fixed_offset_aliases_are_never_ambiguous(self):
        """EST/PST have no DST, so the DST-transition wall-clock times are fine"""
        self.assertNotIn("error", convert_datetime_param("2026-03-08 02:30:00|EST", "start"))
        self.assertNotIn("error", convert_datetime_param("2026-11-01 01:30:00|PST", "start"))

    def test_southern_hemisphere_dst_gap(self):
        """Sydney clocks go 02:00 -> 03:00 on the first Sunday of October"""
        result = convert_datetime_param("2026-10-04 02:30:00|AET", "to")
        self.assertIn("does not exist", result["error"])

    def test_timezone_aliases_contains_common_timezones(self):
        """Test that common timezone aliases are defined"""
        self.assertIn("IST", TIMEZONE_ALIASES)
        self.assertIn("UTC", TIMEZONE_ALIASES)
        self.assertIn("ET", TIMEZONE_ALIASES)
        self.assertIn("PT", TIMEZONE_ALIASES)

    def test_timezone_aliases_values_are_valid(self):
        """Test that alias values are valid IANA names"""
        for alias, iana_name in TIMEZONE_ALIASES.items():
            try:
                ZoneInfo(iana_name)
            except Exception:
                self.fail(f"Invalid IANA timezone name for alias {alias}: {iana_name}")


class TestConvertTimeRangeToWindowSize(unittest.TestCase):
    """Test convert_time_range_to_window_size"""

    def test_units(self):
        self.assertEqual(convert_time_range_to_window_size("last 5 minutes"), 5 * MS_PER_MINUTE)
        self.assertEqual(convert_time_range_to_window_size("last 24 hours"), 24 * MS_PER_HOUR)
        self.assertEqual(convert_time_range_to_window_size("last 3 days"), 3 * MS_PER_DAY)
        self.assertEqual(convert_time_range_to_window_size("last 2 weeks"), 2 * MS_PER_WEEK)
        self.assertEqual(convert_time_range_to_window_size("last 1 month"), MS_PER_MONTH)

    def test_singular_and_natural_phrases(self):
        self.assertEqual(convert_time_range_to_window_size("last minute"), 1 * MS_PER_MINUTE)
        self.assertEqual(convert_time_range_to_window_size("past minute"), 1 * MS_PER_MINUTE)
        self.assertEqual(convert_time_range_to_window_size("last hour"), 1 * MS_PER_HOUR)
        self.assertEqual(convert_time_range_to_window_size("past hour"), 1 * MS_PER_HOUR)
        self.assertEqual(convert_time_range_to_window_size("last day"), 1 * MS_PER_DAY)
        self.assertEqual(convert_time_range_to_window_size("past day"), 1 * MS_PER_DAY)
        self.assertEqual(convert_time_range_to_window_size("yesterday"), 1 * MS_PER_DAY)
        self.assertEqual(convert_time_range_to_window_size("last week"), 1 * MS_PER_WEEK)
        self.assertEqual(convert_time_range_to_window_size("past week"), 1 * MS_PER_WEEK)
        self.assertEqual(convert_time_range_to_window_size("last month"), 1 * MS_PER_MONTH)
        self.assertEqual(convert_time_range_to_window_size("past month"), 1 * MS_PER_MONTH)

    def test_case_and_whitespace_insensitive(self):
        self.assertEqual(convert_time_range_to_window_size("  LAST 2 Hours "), 2 * MS_PER_HOUR)

    def test_few_hours_defaults_to_ten_minutes(self):
        self.assertEqual(convert_time_range_to_window_size("last few hours"), 10 * MS_PER_MINUTE)

    def test_unparseable_and_empty_default_to_ten_minutes(self):
        self.assertEqual(convert_time_range_to_window_size("last century"), 10 * MS_PER_MINUTE)
        self.assertEqual(convert_time_range_to_window_size("some random text"), 10 * MS_PER_MINUTE)
        self.assertEqual(convert_time_range_to_window_size(""), 10 * MS_PER_MINUTE)


class TestBuildTimeParams(unittest.TestCase):
    """Test build_time_params, including mixed time_range + one explicit timestamp"""

    NOW = 1_700_000_000_000

    def test_default_ten_minute_window(self):
        r = build_time_params(now_ms=self.NOW)
        self.assertEqual(r["api_params"], {"var_from": self.NOW - 10 * MS_PER_MINUTE, "to": self.NOW})
        self.assertEqual(r["from_time"], self.NOW - 10 * MS_PER_MINUTE)
        self.assertEqual(r["to_time"], self.NOW)

    def test_time_range_only_uses_window_size(self):
        r = build_time_params(time_range="last 2 days", now_ms=self.NOW)
        self.assertEqual(r["api_params"], {"window_size": 2 * MS_PER_DAY})
        self.assertEqual(r["from_time"], self.NOW - 2 * MS_PER_DAY)
        self.assertEqual(r["to_time"], self.NOW)

    def test_both_explicit_ignore_time_range(self):
        r = build_time_params(time_range="last 5 hours", from_time=1000, to_time=2000, now_ms=self.NOW)
        self.assertEqual(r["api_params"], {"var_from": 1000, "to": 2000})
        self.assertEqual((r["from_time"], r["to_time"]), (1000, 2000))

    def test_only_to_time_defaults_to_ten_minute_window(self):
        r = build_time_params(to_time=500_000, now_ms=self.NOW)
        self.assertEqual((r["from_time"], r["to_time"]), (500_000 - 10 * MS_PER_MINUTE, 500_000))
        self.assertEqual(r["api_params"], {"var_from": r["from_time"], "to": 500_000})

    def test_only_from_time_ends_now(self):
        r = build_time_params(from_time=self.NOW - MS_PER_HOUR, now_ms=self.NOW)
        self.assertEqual((r["from_time"], r["to_time"]), (self.NOW - MS_PER_HOUR, self.NOW))

    def test_mixed_time_range_and_to_time(self):
        """time_range sizes the window that ends at the explicit to_time."""
        to_time = self.NOW - MS_PER_DAY
        r = build_time_params(time_range="last 3 hours", to_time=to_time, now_ms=self.NOW)
        self.assertEqual(r["to_time"], to_time)
        self.assertEqual(r["from_time"], to_time - 3 * MS_PER_HOUR)
        self.assertEqual(r["api_params"], {"var_from": r["from_time"], "to": to_time})
        self.assertNotIn("window_size", r["api_params"])

    def test_mixed_time_range_and_from_time(self):
        """time_range sizes the window that starts at the explicit from_time."""
        from_time = self.NOW - MS_PER_DAY
        r = build_time_params(time_range="last 3 hours", from_time=from_time, now_ms=self.NOW)
        self.assertEqual(r["from_time"], from_time)
        self.assertEqual(r["to_time"], from_time + 3 * MS_PER_HOUR)
        self.assertNotIn("window_size", r["api_params"])

    def test_mixed_time_range_and_from_time_capped_at_now(self):
        from_time = self.NOW - MS_PER_HOUR
        r = build_time_params(time_range="last 3 hours", from_time=from_time, now_ms=self.NOW)
        self.assertEqual(r["to_time"], self.NOW)

    def test_mixed_from_time_in_future_never_before_from(self):
        from_time = self.NOW + MS_PER_HOUR
        r = build_time_params(time_range="last 3 hours", from_time=from_time, now_ms=self.NOW)
        self.assertGreaterEqual(r["to_time"], r["from_time"])

    def test_zero_timestamp_is_treated_as_provided(self):
        r = build_time_params(from_time=0, to_time=0, now_ms=self.NOW)
        self.assertEqual((r["from_time"], r["to_time"]), (0, 0))

    def test_now_defaults_to_system_clock(self):
        r = build_time_params(time_range="last 1 hours")
        self.assertGreater(r["to_time"], r["from_time"])
        self.assertEqual(r["to_time"] - r["from_time"], MS_PER_HOUR)


class TestUtcNowIso(unittest.TestCase):
    """Tests for utc_now_iso output format."""

    def test_format_matches_iso_utc(self):
        self.assertRegex(utc_now_iso(), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_is_close_to_current_utc_time(self):
        parsed = datetime.strptime(utc_now_iso(), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=ZoneInfo("UTC"))
        delta = abs((datetime.now(ZoneInfo("UTC")) - parsed).total_seconds())
        self.assertLess(delta, 5)


class TestEpochMsToUtc(unittest.TestCase):
    """Tests for epoch_ms_to_utc bounds validation (ST-3)."""

    # A known valid millisecond timestamp: 2026-03-10 14:00:00 UTC
    VALID_MS = 1773151200000

    def test_valid_ms_returns_correct_datetime(self):
        dt = epoch_ms_to_utc(self.VALID_MS)
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.month, 3)
        self.assertEqual(dt.day, 10)
        self.assertEqual(dt.hour, 14)
        self.assertEqual(dt.minute, 0)
        self.assertIsNotNone(dt.tzinfo)

    def test_zero_raises_value_error(self):
        with self.assertRaises(ValueError):
            epoch_ms_to_utc(0)

    def test_negative_raises_value_error(self):
        with self.assertRaises(ValueError):
            epoch_ms_to_utc(-1)

    def test_seconds_epoch_raises_value_error(self):
        """A second-resolution epoch (10 digits) must be rejected — not silently return 1970-01-xx."""
        with self.assertRaises(ValueError):
            epoch_ms_to_utc(1773151200)  # looks like March 2026 in seconds

    def test_huge_value_raises_value_error(self):
        """An astronomically large value must raise ValueError, not OSError."""
        with self.assertRaises(ValueError):
            epoch_ms_to_utc(10**20)

    def test_bool_raises_value_error(self):
        """bool is a subclass of int; True (==1) and False (==0) must be rejected."""
        with self.assertRaises(ValueError):
            epoch_ms_to_utc(True)
        with self.assertRaises(ValueError):
            epoch_ms_to_utc(False)

    def test_sub_millisecond_precision_preserved(self):
        """Fractional milliseconds are accepted and sub-millisecond precision is preserved."""
        ms_with_fraction = self.VALID_MS + 0.123
        dt = epoch_ms_to_utc(ms_with_fraction)
        self.assertEqual(dt.year, 2026)
        self.assertGreater(dt.microsecond, 0)

    def test_error_message_is_descriptive(self):
        with self.assertRaises(ValueError) as ctx:
            epoch_ms_to_utc(0)
        self.assertIn("13-digit", str(ctx.exception))


class TestUtcNowAndHelpers(unittest.TestCase):
    """Tests for utc_now, utc_now_ms, and default_window helpers."""

    def test_utc_now_returns_aware_utc_datetime(self):
        dt = utc_now()
        self.assertIsNotNone(dt.tzinfo)
        self.assertEqual(dt.utcoffset().total_seconds(), 0)
        delta = abs((datetime.now(timezone.utc) - dt).total_seconds())
        self.assertLess(delta, 5)

    def test_utc_now_ms_returns_int(self):
        ms = utc_now_ms()
        self.assertIsInstance(ms, int)
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        self.assertLess(abs(now_ms - ms), 5000)
        self.assertGreater(ms, 10**12)

    def test_default_window_defaults(self):
        from_ms, to_ms = default_window()
        self.assertEqual(to_ms - from_ms, 3_600_000)
        self.assertLess(abs(to_ms - utc_now_ms()), 5000)

    def test_default_window_custom_window(self):
        from_ms, to_ms = default_window(window_ms=60_000)
        self.assertEqual(to_ms - from_ms, 60_000)

    def test_default_window_custom_to(self):
        fixed_to = 1773151200000
        from_ms, to_ms = default_window(window_ms=1000, to_ms=fixed_to)
        self.assertEqual(to_ms, fixed_to)
        self.assertEqual(from_ms, fixed_to - 1000)


class TestEpochUnitBounds(unittest.TestCase):
    """Numeric timestamps are checked against a plausible range that depends on the unit."""

    def test_implausible_millisecond_values_are_errors(self):
        for value in (5, 1, -1, 0, 0.0, 99_999_999_999, 10**14 + 1, 10**18):
            with self.subTest(value=value):
                result = convert_datetime_param(value, "to")
                self.assertIn("error", result)
                self.assertFalse(result["converted"])
                self.assertIsNone(result["value"])

    def test_non_finite_floats_are_errors(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value):
                self.assertIn("error", convert_datetime_param(value, "to"))

    def test_seconds_epoch_where_milliseconds_expected_names_the_unit(self):
        result = convert_datetime_param(1773151200, "to")
        self.assertIn("seconds", result["error"])
        self.assertIn("milliseconds", result["error"])

    def test_millisecond_epoch_where_seconds_expected_names_the_unit(self):
        result = convert_datetime_param(1773151200000, "ingestionTime", output_unit="seconds")
        self.assertIn("error", result)
        self.assertIn("milliseconds", result["error"])

    def test_valid_epochs_pass_through_in_their_unit(self):
        self.assertEqual(convert_datetime_param(1773151200000, "to")["value"], 1773151200000)
        self.assertEqual(convert_datetime_param(1773151200, "ingestionTime", output_unit="seconds")["value"], 1773151200)
        self.assertEqual(convert_datetime_param(1773151200000.5, "to")["value"], 1773151200000.5)

    def test_range_edges(self):
        # "start" is not subject to the future-time check, so the upper edge is exercised on its own
        self.assertNotIn("error", convert_datetime_param(10**11, "start"))
        self.assertNotIn("error", convert_datetime_param(10**14, "start"))
        self.assertIn("error", convert_datetime_param(10**11 - 1, "start"))
        self.assertIn("error", convert_datetime_param(10**14 + 1, "start"))

    def test_seconds_zero_is_error(self):
        self.assertIn("error", convert_datetime_param(0, "ingestionTime", output_unit="seconds"))

    def test_error_message_for_zero_mentions_1970(self):
        self.assertIn("1970", convert_datetime_param(0, "to")["error"])


class TestDigitStrings(unittest.TestCase):
    """A string of digits is an epoch value that arrived as text and is validated like the number."""

    def test_millisecond_digit_string_is_accepted_as_int(self):
        result = convert_datetime_param("1773151200000", "var_from")
        self.assertEqual(result["value"], 1773151200000)
        self.assertIsInstance(result["value"], int)
        self.assertTrue(result["converted"])

    def test_whitespace_around_digits_is_ignored(self):
        self.assertEqual(convert_datetime_param("  1773151200000 ", "var_from")["value"], 1773151200000)

    def test_bad_digit_strings_are_errors(self):
        for text in ("0", "-5", "5", "1773151200", "99999999999999999"):
            with self.subTest(text=text):
                self.assertIn("error", convert_datetime_param(text, "var_from"))

    def test_digit_string_honours_output_unit(self):
        self.assertEqual(convert_datetime_param("1773151200", "t", output_unit="seconds")["value"], 1773151200)
        self.assertIn("error", convert_datetime_param("1773151200000", "t", output_unit="seconds"))


class TestParseRelativeOffset(unittest.TestCase):
    """parse_relative_offset_ms is the single parser for 'N ago' / 'in N' / 'yesterday'."""

    def test_past_future_and_yesterday(self):
        self.assertEqual(parse_relative_offset_ms("yesterday"), -86_400_000)
        self.assertEqual(parse_relative_offset_ms("30 minutes ago"), -1_800_000)
        self.assertEqual(parse_relative_offset_ms("in 2 hours"), 7_200_000)

    def test_every_unit_in_both_directions(self):
        units = {"second": 1_000, "sec": 1_000, "minute": 60_000, "min": 60_000, "hour": 3_600_000,
                 "hr": 3_600_000, "day": 86_400_000, "week": 604_800_000}
        for unit, ms in units.items():
            for plural in ("", "s"):
                with self.subTest(unit=unit + plural):
                    self.assertEqual(parse_relative_offset_ms(f"3 {unit}{plural} ago"), -3 * ms)
                    self.assertEqual(parse_relative_offset_ms(f"in 3 {unit}{plural}"), 3 * ms)

    def test_case_and_whitespace_are_ignored(self):
        self.assertEqual(parse_relative_offset_ms("  In 2 HOURS "), 7_200_000)
        self.assertEqual(parse_relative_offset_ms("  3 Days AGO "), -3 * 86_400_000)

    def test_zero_amount_and_non_relative_text_return_none(self):
        for text in ("0 days ago", "in 0 hours", "tomorrow", "in two hours", "2 days", "ago 2 days", "", "now"):
            with self.subTest(text=text):
                self.assertIsNone(parse_relative_offset_ms(text))

    def test_oversized_amount_raises(self):
        with self.assertRaises(ValueError):
            parse_relative_offset_ms("1234567890123 days ago")
        self.assertIsNotNone(parse_relative_offset_ms("999999999 seconds ago"))


class TestRelativeTimeBounds(unittest.TestCase):
    """Relative values resolve to a plausible timestamp or fail; they never return a negative number."""

    def test_absurd_past_amounts_are_errors(self):
        for text in ("100000 weeks ago", "5000 weeks ago", "999999999 weeks ago", "1234567890123 days ago"):
            with self.subTest(text=text):
                result = convert_datetime_param(text, "from_time")
                self.assertIn("error", result)
                self.assertIsNone(result["value"])

    def test_absurd_future_amount_is_error(self):
        self.assertIn("error", convert_datetime_param("in 999999999 weeks", "start"))

    def test_in_n_resolves_forward(self):
        before = utc_now_ms()
        result = convert_datetime_param("in 2 hours", "start")
        after = utc_now_ms()
        self.assertTrue(result["converted"])
        self.assertGreaterEqual(result["value"], before + 7_200_000)
        self.assertLessEqual(result["value"], after + 7_200_000)

    def test_in_n_honours_seconds_unit(self):
        result = convert_datetime_param("in 1 hour", "start", output_unit="seconds")
        self.assertLess(abs(result["value"] - (utc_now_ms() // 1000 + 3600)), 5)

    @patch("src.core.timestamp_utils.get_current_timestamp")
    def test_clock_failure_is_reported(self, mock_now):
        mock_now.return_value = {"error": "clock unavailable"}
        result = convert_datetime_param("2 days ago", "from_time")
        self.assertIn("clock unavailable", result["error"])
        self.assertFalse(result["converted"])

    @patch("src.core.timestamp_utils.get_current_timestamp")
    def test_result_is_anchored_to_the_clock(self, mock_now):
        mock_now.return_value = {"timestamp": 1_800_000_000_000}
        self.assertEqual(convert_datetime_param("2 days ago", "t")["value"], 1_800_000_000_000 - 2 * 86_400_000)
        self.assertEqual(convert_datetime_param("yesterday", "t")["value"], 1_800_000_000_000 - 86_400_000)


class TestZeroHandling(unittest.TestCase):
    """0 is an 'omitted' sentinel for nested/default_window and an explicit error for flat parameters."""

    def test_nested_sentinels_are_dropped(self):
        for sentinel in (0, 0.0, None, "", False):
            with self.subTest(sentinel=sentinel):
                result = convert_nested_datetime_param({"tf": {"to": sentinel, "windowSize": 1}}, "tf", "to")
                self.assertEqual(result["params"]["tf"], {"windowSize": 1})
                self.assertTrue(result["converted"])

    def test_nested_drop_does_not_mutate_the_input(self):
        params = {"tf": {"to": 0, "windowSize": 1}}
        convert_nested_datetime_param(params, "tf", "to")
        self.assertEqual(params, {"tf": {"to": 0, "windowSize": 1}})

    def test_nested_true_is_an_error_not_a_sentinel(self):
        self.assertIn("error", convert_nested_datetime_param({"tf": {"to": True}}, "tf", "to"))

    def test_nested_seconds_epoch_is_an_error(self):
        self.assertIn("error", convert_nested_datetime_param({"tf": {"to": 1773151200}}, "tf", "to"))

    def test_nested_relative_string_is_converted(self):
        result = convert_nested_datetime_param({"tf": {"to": "2 hours ago"}}, "tf", "to")
        self.assertTrue(result["converted"])
        self.assertGreater(result["params"]["tf"]["to"], 10**12)

    def test_flat_zero_is_an_error(self):
        self.assertIn("error", convert_datetime_param(0, "to"))

    def test_default_window_treats_zero_and_negative_as_omitted(self):
        for to_ms in (None, 0, -5):
            with self.subTest(to_ms=to_ms):
                from_ms, end = default_window(to_ms=to_ms)
                self.assertGreater(end, 10**12)
                self.assertEqual(end - from_ms, 3_600_000)

    def test_default_window_keeps_an_explicit_end(self):
        self.assertEqual(default_window(window_ms=1000, to_ms=1773151200000), (1773151199000, 1773151200000))


class TestIsoForms(unittest.TestCase):
    """ISO-8601 forms that LLMs and JavaScript emit are accepted."""

    NOON = 1773151200000  # 2026-03-10T14:00:00Z

    def test_utc_forms_that_agree(self):
        for text in (
            "2026-03-10T14:00:00Z", "2026-03-10T14:00:00.000Z", "2026-03-10T14:00Z",
            "2026-03-10T14:00:00", "2026-03-10 14:00:00", "2026-03-10 14:00", "2026-03-10T14:00",
            "2026-03-10T14:00:00+00:00", "2026-03-10T14:00:00+0000",
        ):
            with self.subTest(text=text):
                self.assertEqual(convert_datetime_param(text, "to")["value"], self.NOON)

    def test_fractional_seconds_are_kept(self):
        self.assertEqual(convert_datetime_param("2026-03-10T14:00:00.250Z", "to")["value"], self.NOON + 250)
        self.assertEqual(convert_datetime_param("2026-03-10 14:00:00.5", "to")["value"], self.NOON + 500)

    def test_numeric_offsets(self):
        self.assertEqual(convert_datetime_param("2026-03-10T14:00:00+05:30", "to")["value"], self.NOON - 19_800_000)
        self.assertEqual(convert_datetime_param("2026-03-10T14:00:00-0800", "to")["value"], self.NOON + 8 * 3_600_000)
        self.assertEqual(convert_datetime_param("2026-03-10 14:00:00+05:30", "to")["value"], self.NOON - 19_800_000)

    def test_date_only_is_midnight_in_the_given_zone(self):
        self.assertEqual(convert_datetime_param("2026-03-10", "to")["value"], 1773100800000)
        self.assertEqual(convert_datetime_param("2026-03-10|IST", "to")["value"], 1773100800000 - 19_800_000)

    def test_offset_that_matches_the_explicit_zone_is_accepted(self):
        self.assertEqual(
            convert_datetime_param("2026-03-10T14:00:00+05:30|Asia/Kolkata", "to")["value"], self.NOON - 19_800_000
        )
        self.assertEqual(convert_datetime_param("2026-03-10T14:00:00+05:30|IST", "to")["value"], self.NOON - 19_800_000)

    def test_offset_that_contradicts_the_explicit_zone_is_an_error(self):
        for text in ("2026-03-10T14:00:00+05:30|UTC", "2026-03-10T14:00:00-05:00|America/New_York"):
            with self.subTest(text=text):
                self.assertIn("differs", convert_datetime_param(text, "to")["error"])

    def test_z_with_non_utc_zone_is_still_an_error(self):
        self.assertIn("ends with 'Z'", convert_datetime_param("2026-03-10T14:00:00Z|IST", "to")["error"])

    def test_garbage_after_an_offset_is_an_error(self):
        for text in ("2026-03-10T14:00:00+99:99", "2026-13-40", "2026-03-10T25:00:00Z"):
            with self.subTest(text=text):
                self.assertIn("error", convert_datetime_param(text, "to"))

    def test_error_message_lists_the_new_forms(self):
        message = convert_datetime_param("not a date", "to")["error"]
        self.assertIn("+05:30", message)
        self.assertIn(".000Z", message)


class TestNoNaiveDatetimeNowInSource(unittest.TestCase):
    """Regression test: verify no naive datetime.now() calls exist in src/."""

    def test_no_naive_datetime_now_in_src(self):
        import ast
        from pathlib import Path

        src_dir = Path(__file__).resolve().parents[2] / "src"
        violations = []

        for py_path in src_dir.rglob("*.py"):
            with open(py_path, "r", encoding="utf-8") as f:
                tree = ast.parse(f.read(), filename=str(py_path))

            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    is_now_call = False
                    if isinstance(node.func, ast.Attribute) and node.func.attr == "now":
                        if (isinstance(node.func.value, ast.Name) and node.func.value.id == "datetime") or (
                            isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "datetime"
                        ):
                            is_now_call = True

                    if is_now_call:
                        has_tz_arg = len(node.args) > 0 or any(kw.arg == "tz" for kw in node.keywords)
                        if not has_tz_arg:
                            violations.append(f"{py_path.relative_to(src_dir.parent)}:{node.lineno}")

        self.assertEqual(
            violations,
            [],
            f"Found naive datetime.now() call(s) without timezone in src/: {violations}. "
            f"Use utc_now(), utc_now_ms(), or datetime.now(timezone.utc) / datetime.now(tz) instead."
        )


if __name__ == '__main__':
    unittest.main()



class TestFutureEndTime(unittest.TestCase):
    """Query end-of-range parameters ('to', 'to_time', 'timeFrame.to') must not be in the future."""

    HOUR = 3_600_000

    def test_future_end_params_are_errors(self):
        future = utc_now_ms() + 24 * self.HOUR
        for name in ("to", "to_time", "timeFrame.to", "time_frame.to"):
            with self.subTest(name=name):
                result = convert_datetime_param(future, name)
                self.assertIn("in the future", result["error"])
                self.assertIsNone(result["value"])
                self.assertFalse(result["converted"])

    def test_future_datetime_string_and_relative_are_errors(self):
        self.assertIn("error", convert_datetime_param("2099-01-01 00:00:00", "to"))
        self.assertIn("error", convert_datetime_param("in 2 hours", "to_time"))

    def test_past_now_and_small_skew_are_accepted(self):
        self.assertNotIn("error", convert_datetime_param(utc_now_ms() - self.HOUR, "to"))
        self.assertNotIn("error", convert_datetime_param("now", "to"))
        self.assertNotIn("error", convert_datetime_param("2 hours ago", "to_time"))
        self.assertNotIn("error", convert_datetime_param(utc_now_ms() + 10_000, "to"))

    def test_none_is_still_allowed(self):
        self.assertEqual(convert_datetime_param(None, "to")["value"], None)

    def test_seconds_unit_is_compared_in_the_right_unit(self):
        self.assertIn("error", convert_datetime_param(utc_now_ms() // 1000 + 86_400, "to", output_unit="seconds"))
        self.assertNotIn("error", convert_datetime_param(utc_now_ms() // 1000 - 60, "to", output_unit="seconds"))

    def test_scheduled_parameters_may_be_in_the_future(self):
        """Maintenance window start/end, SLO correction startTime, release start and from_time are not end-of-range."""
        future = utc_now_ms() + 24 * self.HOUR
        for name in ("start", "start_time", "end_time", "startTime", "from_time", "var_from", "ingestionTime"):
            with self.subTest(name=name):
                self.assertNotIn("error", convert_datetime_param(future, name))
        self.assertNotIn("error", convert_datetime_param("in 2 hours", "start_time"))

    def test_nested_and_plural_helpers_apply_the_check(self):
        future = utc_now_ms() + 24 * self.HOUR
        self.assertIn("error", convert_nested_datetime_param({"timeFrame": {"to": future}}, "timeFrame", "to"))
        self.assertIn("error", convert_datetime_params({"to_time": future}, ["to_time"]))
        self.assertNotIn("error", convert_datetime_params({"from_time": future}, ["from_time"]))

    def test_allow_future_skips_the_check(self):
        future = utc_now_ms() + 24 * self.HOUR
        for name in ("to", "to_time", "timeFrame.to"):
            with self.subTest(name=name):
                result = convert_datetime_param(future, name, allow_future=True)
                self.assertNotIn("error", result)
                self.assertEqual(result["value"], future)
        self.assertNotIn("error", convert_datetime_param("in 2 hours", "to_time", allow_future=True))
        self.assertIn("error", convert_datetime_param("in 2 hours", "to_time"))

    def test_allow_future_still_validates_the_value(self):
        self.assertIn("error", convert_datetime_param(-5, "to_time", allow_future=True))
        self.assertIn("error", convert_datetime_param("not a date", "to_time", allow_future=True))

    def test_plural_helper_forwards_allow_future(self):
        future = utc_now_ms() + 24 * self.HOUR
        result = convert_datetime_params({"to_time": future}, ["to_time"], allow_future=True)
        self.assertNotIn("error", result)
        self.assertEqual(result["params"]["to_time"], future)


class TestCheckTimeOrder(unittest.TestCase):
    """check_time_order: the start of a range must be earlier than its end."""

    def _msg(self, message):
        self.assertIsNotNone(message)
        return message or ""

    def test_valid_order(self):
        self.assertIsNone(check_time_order(1_773_151_000_000, 1_773_151_200_000))

    def test_equal_or_reversed_is_an_error(self):
        self.assertIn("must be earlier", self._msg(check_time_order(1_773_151_200_000, 1_773_151_200_000)))
        self.assertIn("must be earlier", self._msg(check_time_order(1_773_151_300_000, 1_773_151_200_000)))

    def test_missing_end_means_now(self):
        self.assertIsNone(check_time_order(utc_now_ms() - 3_600_000, None))
        self.assertIn("now", self._msg(check_time_order(utc_now_ms() + 3_600_000, None)))

    def test_missing_end_uses_the_unit_of_the_start(self):
        self.assertIsNone(check_time_order(utc_now_ms() // 1000 - 3600, None))
        self.assertIn("now", self._msg(check_time_order(utc_now_ms() // 1000 + 3600, None)))

    def test_missing_or_non_numeric_start_is_skipped(self):
        self.assertIsNone(check_time_order(None, 1_773_151_200_000))
        self.assertIsNone(check_time_order("x", 1_773_151_200_000))
        self.assertIsNone(check_time_order(1_773_151_200_000, "x"))

    def test_names_appear_in_the_message(self):
        message = self._msg(check_time_order(5, 1, from_name="var_from", to_name="to"))
        self.assertIn("var_from", message)
        self.assertIn("'to'", message)
