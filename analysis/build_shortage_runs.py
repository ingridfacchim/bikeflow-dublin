"""Build June persistence evidence from the verified cleaned archives.

Run from the repository root with the cleaned archive directory as argument.
Compare sampled counts with the existing historical summary before writing.
"""
import csv
import gzip
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
DUBLIN = ZoneInfo('Europe/Dublin')
ELIGIBLE = ('installed', 'renting', 'returning')
ONE_HOUR = timedelta(hours=1)


def longest_run(points):
    longest = current = 0
    previous = None
    for stamp, value in points:
        if value == 0:
            current = current + 1 if previous is not None and stamp - previous == ONE_HOUR else 1
            longest = max(longest, current)
            previous = stamp
        else:
            current, previous = 0, None
    return longest


def build(archive_dir):
    with (ROOT / 'backend/history.csv').open(encoding='utf-8-sig', newline='') as source:
        expected = {(r['year'], r['station_id'], r['day_type']): r for r in csv.DictReader(source)
                    if r['scope'] == 'common_june_1_16' and r['time_band'] == 'all'
                    and r['clock'] == 'Europe/Dublin'}
    stations = {key[1] for key in expected}
    groups = defaultdict(list)
    for year in sorted({key[0] for key in expected}):
        seen = {}
        archive = Path(archive_dir) / f'archive-{year}-06.clean.csv.gz'
        with gzip.open(archive, 'rt', encoding='utf-8-sig', newline='') as source:
            for row in csv.DictReader(source):
                sid = row['station_id']
                if sid not in stations or not all(row[k] == 'true' for k in ELIGIBLE):
                    continue
                utc = datetime.fromisoformat(row['recorded_at']).replace(tzinfo=timezone.utc)
                local = utc.astimezone(DUBLIN)
                if local.month != 6 or local.day > 16 or not 7 <= local.hour < 19 or local.minute:
                    continue
                key = sid, local.replace(second=0, microsecond=0)
                value = int(row['bikes']), int(row['free_docks'])
                if key not in seen:
                    seen[key] = value
                elif seen[key] != value:
                    seen[key] = None
        for (sid, stamp), value in seen.items():
            if value is not None:
                day = 'weekend' if stamp.weekday() >= 5 else 'weekday'
                groups[year, sid, day].append((stamp, *value))

    records = []
    for key, reference in sorted(expected.items()):
        points = sorted(groups[key])
        counts = len(points), sum(b == 0 for _, b, _ in points), sum(d == 0 for _, _, d in points)
        fields = 'valid_hours', 'zero_bike_hours', 'zero_dock_hours'
        if counts != tuple(int(reference[field]) for field in fields):
            raise ValueError(f'Historical denominator or shortage mismatch for {key}: {counts}')
        year, sid, day = key
        record = dict(year=year, station_id=sid, day_type=day)
        for side, index in [('bike', 1), ('dock', 2)]:
            samples = [(point[0], point[index]) for point in points]
            record[f'zero_{side}_days'] = len({stamp.date() for stamp, count in samples if count == 0})
            record[f'longest_zero_{side}_run'] = longest_run(samples)
        records.append(record)
    return records


if __name__ == '__main__':
    rows = build(sys.argv[1])
    with (ROOT / 'backend/shortage-runs.csv').open('w', encoding='utf-8', newline='') as output:
        writer = csv.DictWriter(output, fieldnames=rows[0], lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    print(f'Wrote {len(rows)} station/year/day-type summaries with counts reconciled to history.csv.')
