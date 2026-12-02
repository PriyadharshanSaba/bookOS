"""bookOS Notes AC7: exact values come from code, never from a model.

Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

NOW = dt.datetime(2026, 12, 1, 9, 0)          # a Tuesday


class AmountTest(unittest.TestCase):
    def setUp(self):
        from notes_extract import amount
        self.amount = amount

    def test_words_with_rupees(self):
        self.assertEqual(self.amount("Paid two hundred and fifty rupees for the auto"), 250)

    def test_indian_short_form(self):
        # "six fifty" = 650, the way people say prices
        self.assertEqual(self.amount("movie tickets cost me six fifty"), 650)

    def test_digits_with_comma(self):
        self.assertEqual(self.amount("bought a new phone cover for 1,200"), 1200)

    def test_rs_prefix(self):
        self.assertEqual(self.amount("rs 120 for parking at the mall"), 120)

    def test_thousands_in_words(self):
        self.assertEqual(self.amount("Groceries at the supermarket, one thousand two hundred rupees."), 1200)

    def test_lakh(self):
        self.assertEqual(self.amount("Paid two lakh for the car"), 200000)

    def test_dates_and_times_are_not_money(self):
        self.assertIsNone(self.amount("Priya's birthday is on the ninth of March"))
        self.assertIsNone(self.amount("pick up Meera from school at four"))


class DueTest(unittest.TestCase):
    def setUp(self):
        from notes_extract import due
        self.due = due

    def test_today_and_tonight(self):
        self.assertEqual(self.due("call amma today", NOW), dt.date(2026, 12, 1))
        self.assertEqual(self.due("finish the onboarding screen tonight", NOW), dt.date(2026, 12, 1))

    def test_tomorrow(self):
        self.assertEqual(self.due("Book the gas cylinder tomorrow morning.", NOW), dt.date(2026, 12, 2))

    def test_weekday_is_the_next_one(self):
        self.assertEqual(self.due("Call the CA about the GST filing on Thursday.", NOW), dt.date(2026, 12, 3))

    def test_by_weekday(self):
        self.assertEqual(self.due("Send the Toodex invoice to Suresh by Friday.", NOW), dt.date(2026, 12, 4))

    def test_ordinal_day_this_month(self):
        self.assertEqual(self.due("renew the bike insurance before the fifteenth", NOW), dt.date(2026, 12, 15))
        self.assertEqual(self.due("pay rent before the fifth", NOW), dt.date(2026, 12, 5))

    def test_ordinal_day_already_past_rolls_to_next_month(self):
        late = dt.datetime(2026, 12, 20, 9, 0)
        self.assertEqual(self.due("pay rent before the fifth", late), dt.date(2027, 1, 5))

    def test_no_date(self):
        self.assertIsNone(self.due("email the landlord about the leaking tap", NOW))


if __name__ == "__main__":
    unittest.main()
