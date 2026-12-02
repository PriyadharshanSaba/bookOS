"""bookOS Notes: exact values from a note's text, in code (a small model mangles
numbers and dates; these are deterministic and tested in linux/tests).

  amount(text)      -> rupees (int) or None
  due(text, now)    -> datetime.date or None
"""
import calendar
import datetime as dt
import re

ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}
SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100000, "lakhs": 100000, "crore": 10000000, "crores": 10000000}
NUMBER_WORDS = set(ONES) | set(TENS) | set(SCALES)
CURRENCY = r"(?:rupees?|rs\.?|₹|inr|bucks)"


def _words_value(run):
    """['two','hundred','fifty'] -> 250; Indian short form ['six','fifty'] -> 650."""
    nums = [w for w in run if w != "and"]
    if len(nums) == 2 and nums[0] in ONES and 0 < ONES[nums[0]] < 20 and nums[1] in TENS:
        return ONES[nums[0]] * 100 + TENS[nums[1]]
    total = current = 0
    for w in nums:
        if w in ONES:
            current += ONES[w]
        elif w in TENS:
            current += TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        else:                                   # thousand / lakh / crore
            total += (current or 1) * SCALES[w]
            current = 0
    return total + current


def _word_runs(low):
    """Yield (start_index, words) for each run of number words ('and' may join them)."""
    toks = re.findall(r"[a-z]+|\S", low)
    i = 0
    while i < len(toks):
        if toks[i] in NUMBER_WORDS:
            j = i
            while j + 1 < len(toks) and (toks[j + 1] in NUMBER_WORDS or
                                         (toks[j + 1] == "and" and j + 2 < len(toks) and toks[j + 2] in NUMBER_WORDS)):
                j += 1
            yield i, toks[i:j + 1], toks[j + 1] if j + 1 < len(toks) else ""
            i = j + 1
        else:
            i += 1


def amount(text):
    low = text.lower()
    digits = re.sub(r"(?<=\d),(?=\d{2,3}\b)", "", low)      # 1,200 -> 1200 ; 1,20,000 -> 120000
    m = re.search(r"(?:rs\.?|₹|inr)\s*(\d+)", digits) or re.search(r"(\d+)\s*" + CURRENCY, digits)
    if m:
        return int(m.group(1))
    for _, run, after in _word_runs(low):
        nums = [w for w in run if w != "and"]
        has_scale = any(w in SCALES for w in nums)
        short = len(nums) == 2 and nums[0] in ONES and nums[1] in TENS
        if has_scale or short or re.match(CURRENCY + r"\b", after):
            return _words_value(run)
    m = re.search(r"(?<!\bat )\b(\d{2,})\b(?!\s*(?:st|nd|rd|th|am|pm|o'?clock)\b)", digits)
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- dates
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
ORDINALS = ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth "
            "thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth").split()
ORDINAL_DAY = {w: i + 1 for i, w in enumerate(ORDINALS)}
ORDINAL_DAY.update({"twenty " + w: 20 + i + 1 for i, w in enumerate(ORDINALS[:9])})
ORDINAL_DAY.update({"twenty-" + w: 20 + i + 1 for i, w in enumerate(ORDINALS[:9])})
ORDINAL_DAY.update({"thirtieth": 30, "thirty first": 31, "thirty-first": 31})


def _day_of_month(today, day):
    """The next date (today included) that falls on `day` of a month."""
    y, m = today.year, today.month
    for _ in range(13):
        if day <= calendar.monthrange(y, m)[1]:
            d = dt.date(y, m, day)
            if d >= today:
                return d
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return None


def due(text, now):
    low = text.lower()
    today = now.date()
    found = []                                       # (position in text, date)
    for word, delta in (("today", 0), ("tonight", 0), ("tomorrow", 1)):
        m = re.search(r"\b%s\b" % word, low)
        if m:
            found.append((m.start(), today + dt.timedelta(days=delta)))
    for i, name in enumerate(WEEKDAYS):
        m = re.search(r"\b%s\b" % name, low)
        if m:
            ahead = (i - today.weekday()) % 7 or 7
            found.append((m.start(), today + dt.timedelta(days=ahead)))
    for m in re.finditer(r"\bthe\s+(\d{1,2})(?:st|nd|rd|th)\b|\b(\d{1,2})(?:st|nd|rd|th)\b", low):
        d = _day_of_month(today, int(m.group(1) or m.group(2)))
        if d:
            found.append((m.start(), d))
    for words in sorted(ORDINAL_DAY, key=len, reverse=True):
        m = re.search(r"\bthe\s+%s\b" % re.escape(words), low)
        if m:
            d = _day_of_month(today, ORDINAL_DAY[words])
            if d:
                found.append((m.start(), d))
            break
    return min(found)[1] if found else None
