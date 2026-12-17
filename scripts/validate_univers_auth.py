from datetime import datetime

from app.user_auth import _univers_access_day


assert _univers_access_day(datetime(2026, 11, 6, 10, 0))
assert not _univers_access_day(datetime(2026, 11, 7, 10, 0))
assert not _univers_access_day(datetime(2026, 11, 8, 10, 0))
assert _univers_access_day(datetime(2026, 11, 9, 10, 0))
print('UNIVERS_WEEKDAYS_OK')
