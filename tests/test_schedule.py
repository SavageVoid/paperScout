import unittest
from datetime import datetime, timezone

from docpulse.ingest.schedule import freshness, latest_announced_cutoff

UTC = timezone.utc


def z(*a):
    return datetime(*a, tzinfo=UTC)


class CutoffTests(unittest.TestCase):
    def test_midweek_afternoon(self):
        # Wed 4 Nov 2026 (no skips): Tue 20:00 EST announcement has happened, Wed 20:00 has not
        self.assertEqual(latest_announced_cutoff(z(2026, 11, 4, 18, 24)), z(2026, 11, 3, 19, 0))

    def test_skipped_announcement_day_is_ignored(self):
        self.assertEqual(latest_announced_cutoff(z(2026, 10, 29, 18, 24)), z(2026, 10, 27, 18, 0))
        self.assertEqual(
            latest_announced_cutoff(z(2026, 10, 29, 18, 24), skipped=frozenset()), z(2026, 10, 28, 18, 0)
        )

    def test_just_before_and_after_an_announcement(self):
        self.assertEqual(
            latest_announced_cutoff(z(2026, 10, 29, 23, 59)), z(2026, 10, 27, 18, 0)
        )  # Wed skipped
        self.assertEqual(latest_announced_cutoff(z(2026, 10, 30, 0, 0)), z(2026, 10, 29, 18, 0))

    def test_weekend_still_points_at_thursday_cutoff(self):
        # Sat 08:00 EDT: no announcements Fri/Sat, so the newest is Thursday's cutoff
        self.assertEqual(latest_announced_cutoff(z(2026, 10, 31, 12, 0)), z(2026, 10, 29, 18, 0))

    def test_sunday_announcement_covers_friday_cutoff_across_dst_change(self):
        # DST ends Sun 1 Nov 2026. Sun 20:00 EST = Mon 01:00 UTC.
        self.assertEqual(latest_announced_cutoff(z(2026, 11, 1, 23, 59)), z(2026, 10, 29, 18, 0))
        self.assertEqual(
            latest_announced_cutoff(z(2026, 11, 2, 1, 0)), z(2026, 10, 30, 18, 0)
        )  # Fri 14:00 EDT

    def test_monday_announcement_in_winter_time(self):
        # Mon 20:00 EST = Tue 01:00 UTC; Monday cutoff 14:00 EST = 19:00 UTC
        self.assertEqual(latest_announced_cutoff(z(2026, 11, 3, 1, 0)), z(2026, 11, 2, 19, 0))


class FreshnessTests(unittest.TestCase):
    def test_announced_maintenance_skip_is_not_flagged(self):
        # Real observation: Thu 2026-10-29 18:24Z, newest entry 2026-10-27T17:59:59Z. arXiv had announced
        # no announcement on Wed Oct 28, so Tuesday's cutoff was exactly right.
        f = freshness(z(2026, 10, 27, 17, 59, 59), z(2026, 10, 29, 18, 24))
        self.assertFalse(f["behind_schedule"])
        self.assertEqual(f["expected_newest_cutoff"], "2026-10-27T18:00:00Z")

    def test_same_observation_without_the_skip_list_is_a_false_alarm(self):
        f = freshness(z(2026, 10, 27, 17, 59, 59), z(2026, 10, 29, 18, 24), skipped=frozenset())
        self.assertTrue(f["behind_schedule"])

    def test_feed_must_catch_up_after_the_deferred_announcement(self):
        # Thu Oct 29 20:00 EDT = Oct 30 00:00Z. Four hours later (past the 3 h grace) the Tue-cutoff data is stale.
        stale = freshness(z(2026, 10, 27, 17, 59, 59), z(2026, 10, 30, 4, 0))
        self.assertTrue(stale["behind_schedule"])
        self.assertEqual(stale["expected_newest_cutoff"], "2026-10-29T18:00:00Z")
        caught_up = freshness(z(2026, 10, 29, 17, 59, 59), z(2026, 10, 30, 4, 0))
        self.assertFalse(caught_up["behind_schedule"])

    def test_healthy_feed_is_not_flagged(self):
        f = freshness(z(2026, 11, 3, 18, 59, 59), z(2026, 11, 4, 18, 24))
        self.assertFalse(f["behind_schedule"])

    def test_long_weekend_gap_is_normal(self):
        # Sunday 18:00 EST, just before the Sunday announcement: newest is still Thursday's cutoff,
        # 77 h stale, and that is exactly as scheduled (the longest normal gap)
        f = freshness(z(2026, 10, 29, 17, 59, 59), z(2026, 11, 1, 23, 0))
        self.assertFalse(f["behind_schedule"])
        self.assertGreater(f["staleness_hours"], 76)

    def test_api_grace_period_right_after_an_announcement(self):
        # 01:00Z Fri, one hour after Thu's announcement: previous cycle is still acceptable
        f = freshness(
            z(2026, 10, 27, 17, 59, 59), z(2026, 10, 30, 1, 0)
        )  # 1 h after the deferred announcement
        self.assertFalse(f["behind_schedule"])

    def test_no_entries_is_behind(self):
        self.assertTrue(freshness(None, z(2026, 10, 29, 18, 24))["behind_schedule"])


if __name__ == "__main__":
    unittest.main()
