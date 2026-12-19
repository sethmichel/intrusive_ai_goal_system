from datetime import datetime, time as dtime

from Config import FREE_TIME_FROM_HOUR, FREE_TIME_FROM_HOUR_ON

'''
the freedom cutoff (v1.8; v2.0: it can differ per weekday): the one place that says when a day's free time starts.
Before it games are blocked (Games.py), YouTube is limited (YouTube.py) and you're pushed to enter work mode
(Work_Push.py). The hours are in Config: FREE_TIME_FROM_HOUR (2 PM), and FREE_TIME_FROM_HOUR_ON for the weekdays
with their own (Saturday: 5 AM).
'''

DAY_NAMES = ("Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays")


def clock(moment):
    return f"{moment.hour % 12 or 12}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def hour_text(hour):
    return f"{hour % 12 or 12} {'AM' if hour < 12 else 'PM'}"


def cutoff(day):
    """When free time starts on `day` (a date)."""
    return datetime.combine(day, dtime(FREE_TIME_FROM_HOUR_ON.get(day.weekday(), FREE_TIME_FROM_HOUR)))


def cutoff_rule():
    """Every day's cutoff in words: "2 PM (5 AM on Saturdays)"."""
    special = ", ".join(f"{hour_text(hour)} on {DAY_NAMES[weekday]}"
                        for weekday, hour in sorted(FREE_TIME_FROM_HOUR_ON.items()) if hour != FREE_TIME_FROM_HOUR)
    return hour_text(FREE_TIME_FROM_HOUR) + (f" ({special})" if special else "")
