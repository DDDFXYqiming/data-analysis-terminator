"""Prepare the three local demo indices. Run from the repository root.

python scripts/gen_mock_samples.py

June comes from the checked-in workbooks. May reuses the first 2,000
fictional rows shifted back one month. Existing rows are never replaced.
"""
from datetime import datetime
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import openpyxl
import yaml

ROOT = Path(__file__).resolve().parents[1] / 'profiles'
DEMOS = {'mock_library': 'mock_library_loans', 'mock_cafe': 'mock_cafe_orders',
         'mock_gameops': 'mock_gameops_events'}


def request(path, method='GET', body=None):
    bulk = isinstance(body, bytes)
    payload = body if bulk or body is None else json.dumps(body).encode()
    req = Request(os.environ.get('ES_URL', 'http://127.0.0.1:9200').rstrip('/') + '/' + path, data=payload, method=method,
                  headers={'Content-Type': 'application/x-ndjson' if bulk else 'application/json'})
    with urlopen(req, timeout=30) as response:
        return json.load(response)


def weekday(stamp):
    return '周' + '一二三四五六日'[datetime.fromisoformat(stamp).weekday()]


def send(index, ops):
    for start in range(0, len(ops), 400):
        data = ''.join(json.dumps(line, ensure_ascii=False) + '\n' for line in ops[start:start + 400])
        result = request(index + '/_bulk?refresh=true', 'POST', data.encode())
        if result['errors']:
            raise RuntimeError(next(item for item in result['items'] if 'error' in next(iter(item.values()))))


def prepare(profile, index):
    cfg = yaml.safe_load((ROOT / profile / 'data.yaml').read_text(encoding='utf-8'))
    if cfg['es_index'] != index:
        raise ValueError('Only dedicated mock indices are allowed')
    library = profile == 'mock_library'
    from terminator.data.importer import build_es_mapping

    mapping = build_es_mapping(cfg['field_types'], cfg.get('keyword_subfields'))
    if not mapping:
        raise ValueError(f'{profile}: empty field mapping')
    props = mapping['mappings']['properties']
    source, = (ROOT / '_mock_assets' / profile).glob('*_202606.xlsx')
    book = openpyxl.load_workbook(source, read_only=True, data_only=True)
    try:
        values = book.active.values
        header = next(values)
        rows = [dict(zip(header, row)) for row in values]
    finally:
        book.close()
    date = cfg['date_field']
    time = date.replace('_date', '_time')
    month = cfg['month_field']
    if len(rows) != 2400 or set(header) != set(props) or any(not r[date].startswith('2026-06-') for r in rows):
        raise ValueError(f'{profile}: unexpected workbook')
    try:
        current = request(index + '/_mapping')
    except HTTPError as exc:
        if exc.code != 404:
            raise
        request(index, 'PUT', {'settings': {'number_of_replicas': 0}, 'mappings': {'properties': props}})
        current = request(index + '/_mapping')
    if list(current) != [index]:
        raise ValueError('Index aliases are not supported')
    existing = current[index]['mappings'].get('properties', {})
    for key, spec in props.items():
        if key in existing and existing[key]['type'] != spec['type']:
            raise ValueError(f'{index}: incompatible {key}')
        if key in existing and 'fields' in spec and existing[key].get('fields', {}).get('keyword', {}).get('type') != 'keyword':
            raise ValueError(f'{index}: missing {key}.keyword, use a fresh demo index')
    missing = {key: val for key, val in props.items() if key not in existing}
    if missing:
        request(index + '/_mapping', 'PUT', {'properties': missing})
    for m, count in ((6, 2400), (5, 2000)):
        period = f'2026-{m:02}' if library else f'2026{m:02}'
        hits = request(index + '/_search', 'POST', {'size': count, 'track_total_hits': True,
                       '_source': [date, 'weekday_name'], 'query': {'term': {month: period}}})['hits']
        total = hits['total']['value']
        ops = []
        if total:
            if total != count:
                raise ValueError(f'{index}: {period} already has {total} rows, refusing to mix samples')
            for hit in hits['hits']:
                row = hit['_source']
                if not row.get('weekday_name'):
                    ops.extend([{'update': {'_id': hit['_id']}}, {'doc': {'weekday_name': weekday(row[date])}}])
        else:
            for i, original in enumerate(rows[:count]):
                row = dict(original)
                for field in (date, time):
                    row[field] = datetime.fromisoformat(row[field]).replace(month=m).isoformat(' ')
                row[month] = period
                row['weekday_name'] = weekday(row[date])
                ops.extend([{'create': {'_id': f'demo-{period}-{i}'}}, row])
        send(index, ops)
        print(index, period, 'existing', total, 'added weekday' if total else 'created', len(ops) // 2)


if __name__ == '__main__':
    sys.path.insert(0, str(ROOT.parent / 'src'))
    for name, target in DEMOS.items():
        prepare(name, target)
