"""Dates, times and sizes as people read them, in the language of the app.

What goes to files, logs and other devices keeps the form 2026-12-19 21:05, which is the same everywhere.
"""

import time

from .text import say

ISO = "%Y-%m-%d %H:%M"


def clock(seconds):
    return time.strftime("%H:%M", time.localtime(seconds))


def day(seconds, now=None):
    """Return "19 Dec", or "19 Dec 2025" if that is another year than this one."""
    then = time.localtime(seconds)
    words = {"day": then.tm_mday, "month": say("formats.months").split()[then.tm_mon - 1], "year": then.tm_year}
    return say("formats.day", **words) if then.tm_year == time.localtime(now).tm_year else \
        say("formats.day_and_year", **words)


def full(seconds, now=None):
    """Return "19 Dec 21:05", for the middle of a sentence."""
    return say("formats.day_and_time", day=day(seconds, now), time=clock(seconds))


def when(seconds, now=None):
    """Return "Today 13:21", "Yesterday 23:48" or "19 Dec 21:05"."""
    now = time.time() if now is None else now
    date, today = time.localtime(seconds)[:3], time.localtime(now)
    if date == today[:3]:
        return say("formats.today", time=clock(seconds))
    if date == time.localtime(time.mktime((*today[:2], today[2] - 1, 12, 0, 0, 0, 0, -1)))[:3]:
        return say("formats.yesterday", time=clock(seconds))
    return full(seconds, now)


def seconds(text):
    """Return the time that a text in the form ISO stands for, or None. It can come from another device."""
    try:
        return time.mktime(time.strptime(text, ISO))
    except (ValueError, OverflowError):
        return None


def shown(text):
    """Return when() for a time in the form ISO. Other texts stay."""
    found = seconds(text)
    return text if found is None else when(found)


def size(number):
    """Return "12.4 GB", "84 MB" or "6 KB"."""
    if number >= 1e9 or number >= 999.5e6:
        return "%.1f GB" % (number / 1e9)
    if number >= 999.5e3:
        return "%.*f MB" % (number < 9.95e6, number / 1e6)
    if number >= 1e3:
        return "%.0f KB" % (number / 1e3)
    return say("storage.bytes", size=number)
