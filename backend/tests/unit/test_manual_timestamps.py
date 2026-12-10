import unittest

from src.manual_timestamps import build_manual_segments, parse_manual_ranges


class ManualTimestampsTest(unittest.TestCase):
    def test_twenty_ranges(self):
        _, _, ranges = parse_manual_ranges("DAX EXACT\n" + "\n".join(
            f"{i:02}:00 - {i:02}:20 | Clip {i}" for i in range(20)))
        self.assertEqual(len(ranges), 20)

    def test_exact_preserves_fractional_range(self):
        s = build_manual_segments("DAX EXACT\n00:01.250 - 00:03.750", None, 10)[0]
        self.assertEqual(s["keep_ranges"], [[1.25, 3.75]])
        self.assertTrue(s["planned"])
        self.assertEqual(s["output_offsets"], [0.0])

    def test_guided_prefers_complete_sentence(self):
        words = {"words": [
            {"start": 1000, "end": 1600, "text": "Hello"},
            {"start": 1700, "end": 2200, "text": "world."},
            {"start": 3000, "end": 3600, "text": "New"},
            {"start": 3700, "end": 4200, "text": "sentence."},
        ]}
        s = build_manual_segments("DAX GUIDED 1\n00:01.300 - 00:02.100", words, 10)[0]
        self.assertEqual(s["keep_ranges"], [[1.0, 2.2]])
        self.assertEqual(s["text"], "Hello world.")

    def test_guided_sentence_alignment(self):
        words = {"words": [
            {"start": 9500, "end": 10300, "text": "Previous."},
            {"start": 10400, "end": 11000, "text": "Start"},
            {"start": 69000, "end": 69600, "text": "end."},
            {"start": 69800, "end": 70200, "text": "Next"},
        ]}
        segment = build_manual_segments("DAX GUIDED 3\n00:10 - 01:10", words, 90)[0]
        self.assertEqual(segment["keep_ranges"], [[10.4,69.6]])
        self.assertLessEqual(sum(b-a for a,b in segment["keep_ranges"]),60)

    def test_guided_no_safe_pair_retains_requested_range(self):
        words = {"words":[{"start":0,"end":100000,"text":"Overlap"}]}
        segment = build_manual_segments("DAX GUIDED 1\n00:10 - 00:20", words, 100)[0]
        self.assertEqual(segment["keep_ranges"],[[10,20]])

    def test_guided_joined_ranges_fit_budget(self):
        words = {"words":[{"start":0,"end":1000,"text":"Start."},
                          {"start":29000,"end":31000,"text":"End."},
                          {"start":40000,"end":41000,"text":"Next."},
                          {"start":69000,"end":71000,"text":"Finish."}]}
        segment = build_manual_segments("DAX GUIDED 3\n00:00 - 00:30 + 00:40 - 01:10",words,90)[0]
        ranges=segment["keep_ranges"]
        self.assertLessEqual(sum(b-a for a,b in ranges),180)
        self.assertLessEqual(ranges[0][1],ranges[1][0])

    def test_missing_words_and_out_of_bounds_fail(self):
        with self.assertRaises(ValueError):
            build_manual_segments("DAX GUIDED\n00:01 - 00:05", None, 10)
        with self.assertRaises(ValueError):
            build_manual_segments("DAX EXACT\n00:01 - 00:11", None, 10)

    def test_invalid_ranges(self):
        for value in ("00:05 - 00:01", "00:00 - 03:00.001", "00:60 - 01:01"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_manual_ranges("DAX EXACT\n" + value)

    def test_joined_ranges(self):
        s = build_manual_segments("DAX EXACT\n07:35 - 07:54 + 08:20 - 08:43 | Comparison", None, 600)[0]
        self.assertEqual(s["keep_ranges"], [[455, 474], [500, 523]])
        self.assertEqual(s["output_offsets"], [0, 19])
        self.assertEqual(s["range_groups"], [0, 1])
        self.assertEqual(s["reasoning"], "Comparison")

    def test_invalid_joined_ranges(self):
        for value in ("00:00 - 02:00 + 03:00 - 04:01", "00:10 - 00:20 + 00:15 - 00:25", "00:10 - 00:20 +"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_manual_ranges("DAX EXACT\n" + value)

    def test_three_minutes(self):
        s = build_manual_segments('DAX EXACT\n00:00 - 03:00 | Tutorial', None, 200)[0]
        self.assertEqual(s['max_seconds'], 180)
        self.assertEqual(s['keep_ranges'], [[0, 180]])

    def test_maximum_count(self):
        with self.assertRaises(ValueError):
            parse_manual_ranges("DAX EXACT\n" + "\n".join(["00:01 - 00:05"] * 21))


if __name__ == "__main__":
    unittest.main()
