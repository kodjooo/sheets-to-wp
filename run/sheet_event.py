"""Проверка исходного блока и привязка записей к ячейкам на время импорта."""
from contextvars import ContextVar
from contextlib import contextmanager
import fcntl
import json
from decimal import Decimal, InvalidOperation
import os
import uuid
import time
import logging
import re
from import_identity import identity_key

ACTIVE = ContextVar('sheet_event', default=None)
ROW_KEY = 'rf_import_row_uuid_v1'
ROW_COLUMN = 'IMPORT ROW UUID'
NOTE_PREFIX = '[RaceFinder row identity v1: '
NOTE_KEY = re.compile(r'^\[RaceFinder row identity v1: ([a-f0-9]{32})\]$', re.MULTILINE)


def note_identity(note):
    keys = NOTE_KEY.findall(note or '')
    if len(keys) > 1 or ((NOTE_PREFIX in (note or '')) and not keys):
        raise ValueError('Spreadsheet row identity note is ambiguous or damaged')
    return keys[0] if keys else None


def identity_note(note, key):
    if not re.fullmatch(r'[a-f0-9]{32}', key):
        raise ValueError('Invalid spreadsheet row identity')
    note = note or ''
    note_identity(note)
    marker = NOTE_PREFIX + key + ']'
    return NOTE_KEY.sub(lambda _: marker, note) if NOTE_KEY.search(note) else note + ('\n' if note else '') + marker


def column_identity(value):
    text = str(value or '').strip()
    if text and not re.fullmatch(r'[a-f0-9]{32}', text):
        raise ValueError('Spreadsheet row identity column is damaged')
    return text or None


def without_identity_note(note):
    note_identity(note)
    match = NOTE_KEY.search(note or '')
    if not match:
        return note or ''
    start, end = match.span()
    if end < len(note) and note[end] == '\n':
        end += 1
    elif start and note[start - 1] == '\n':
        start -= 1
    return note[:start] + note[end:]


def column_letters(index):
    result = ''
    while index >= 0:
        index, rest = divmod(index, 26)
        result = chr(65 + rest) + result
        index -= 1
    return result


def canonical(value):
    if value is None:
        return ''
    text = str(value).strip()
    try:
        return str(Decimal(text).normalize()) if text and not any(c in text for c in '/:') else text
    except InvalidOperation:
        return text


def retry_sheet(operation):
    for attempt in range(7):
        try:
            return operation()
        except Exception as error:
            response = getattr(error, 'response', None)
            status = getattr(response, 'status_code', None)
            if status not in (429, 500, 502, 503, 504) or attempt == 6:
                raise
            delay = min(60, 2 ** (attempt + 1))
            if status == 429:
                delay = max(30, delay)
            logging.warning('Google Sheets temporarily unavailable; retry in %ss', delay)
            time.sleep(delay)


class EventSheet:
    def __init__(self, sheet, index, row, following, headers, wp_url):
        self.sheet, self.index = sheet, index
        self.headers = list(headers)
        self.rows = [(index, row)]
        self.event_rows = [(index, row)]
        boundary = None
        for number, child in following:
            self.rows.append((number, child))
            if any(canonical(child.get(k)) for k in ('ID', 'STATUS', 'RACE NAME', 'RACE NAME (PT)', 'RACE NAME (ES)')):
                boundary = number
                self.boundary = number
                break
            if child.get('DISTANCE') or child.get('ATTRIBUTE'):
                self.event_rows.append((number, child))
        if boundary is None:
            self.rows.append((self.rows[-1][0] + 1, {}))
        self.event_indices = {n for n, _ in self.event_rows}
        self.offsets = [n - index for n, _ in self.rows]
        self.expected = {n: {h: canonical(r.get(h)) for h in self.headers} for n, r in self.rows}
        self.names = {}
        self.identity_notes = {}
        self.identity_values = {}
        self.identity_column = self.headers.index(ROW_COLUMN) if ROW_COLUMN in self.headers else None
        self.note_column = self.headers.index('ID')
        event_id = canonical(row.get('ID'))
        self.parent_uuid = None
        self.scope_seed = (wp_url.rstrip('/'), sheet.spreadsheet_id, sheet.id)
        self.scope = identity_key(*self.scope_seed, event_id)
        self.owner_prefix = 'rf_import_' + self.scope + '_'
        self.prefix = self.owner_prefix + uuid.uuid4().hex
        self.closed = False

    def _metadata(self, identities=False):
        metadata = retry_sheet(lambda: self.sheet.client.fetch_sheet_metadata(self.sheet.spreadsheet_id))
        if not identities:
            return metadata
        # Метаданные строк не входят в Sheet.developerMetadata в spreadsheets.get.
        response = retry_sheet(lambda: self.sheet.client.request('post',
            'https://sheets.googleapis.com/v4/spreadsheets/' + self.sheet.spreadsheet_id + '/developerMetadata:search',
            json={'dataFilters': [{'developerMetadataLookup': {'metadataKey': ROW_KEY}}]}))
        items = [item['developerMetadata'] for item in response.json().get('matchedDeveloperMetadata', [])]
        for sheet in metadata['sheets']:
            sid = sheet['properties']['sheetId']
            sheet['developerMetadata'] = [item for item in items if item.get('location', {}).get('dimensionRange', {}).get('sheetId', 0) == sid]
        # Читаем старые UUID без изменения; при наличии служебной колонки она проверяется ниже.
        # Примечания остаются только для совместимости ещё не перенесённых листов.
        anchors = {r['name']: r['range'] for r in metadata.get('namedRanges', [])}
        grids = [anchors[self.names[n, 'ID']] for n, _ in self.rows
                 if self.names.get((n, 'ID')) in anchors]
        columns = {g.get('startColumnIndex', 0) for g in grids}
        if len(columns) > 1:
            raise ValueError('Spreadsheet identity column changed during import')
        self.note_column = next(iter(columns)) if columns else self.headers.index('ID')
        numbers = [g.get('startRowIndex', 0) + 1 for g in grids] or [n for n, _ in self.rows]
        col = column_letters(self.note_column)
        area = "'" + self.sheet.title.replace("'", "''") + "'!" + col + str(min(numbers)) + ':' + col + str(max(numbers))
        notes = retry_sheet(lambda: self.sheet.client.fetch_sheet_metadata(self.sheet.spreadsheet_id, params={
            'ranges': area, 'includeGridData': True,
            'fields': 'sheets(properties(sheetId),data(startRow,startColumn,rowData(values(note))))'}))
        self.identity_notes = {}
        own = next(s for s in metadata['sheets'] if s['properties']['sheetId'] == self.sheet.id)
        for sheet in notes.get('sheets', []):
            if sheet.get('properties', {}).get('sheetId', 0) != self.sheet.id:
                continue
            for grid in sheet.get('data', []):
                for offset, row in enumerate(grid.get('rowData', [])):
                    number = grid.get('startRow', 0) + offset + 1
                    cells = row.get('values', [])
                    note = cells[0].get('note', '') if cells else ''
                    self.identity_notes[number] = note
                    key = note_identity(note)
                    if not key:
                        continue
                    old = [m for m in own['developerMetadata']
                           if m.get('location', {}).get('dimensionRange', {}).get('startIndex') == number - 1]
                    if old:
                        if len(old) != 1 or old[0].get('metadataValue') != key:
                            raise ValueError('Spreadsheet row identity note conflicts with legacy identity')
                    else:
                        own['developerMetadata'].append({'metadataKey': ROW_KEY, 'metadataValue': key,
                            '_note_identity': True, 'location': {'dimensionRange': {
                                'sheetId': self.sheet.id, 'dimension': 'ROWS',
                                'startIndex': number - 1, 'endIndex': number}}})
        self.identity_values = {}
        if ROW_COLUMN in self.headers:
            # Читаем заголовок заново: технический столбец тоже можно переносить.
            live_headers = retry_sheet(lambda: self.sheet.row_values(1))
            if live_headers.count(ROW_COLUMN) != 1:
                raise ValueError('Spreadsheet row identity column is missing or duplicated')
            self.identity_column = live_headers.index(ROW_COLUMN)
            col = column_letters(self.identity_column)
            area = "'" + self.sheet.title.replace("'", "''") + "'!" + col + str(min(numbers)) + ':' + col + str(max(numbers))
            cells = retry_sheet(lambda: self.sheet.client.fetch_sheet_metadata(self.sheet.spreadsheet_id, params={
                'ranges': area, 'includeGridData': True,
                'fields': 'sheets(properties(sheetId),data(startRow,startColumn,rowData(values(userEnteredValue))))'}))
            for sheet in cells.get('sheets', []):
                if sheet.get('properties', {}).get('sheetId', 0) != self.sheet.id:
                    continue
                for grid in sheet.get('data', []):
                    for offset, row in enumerate(grid.get('rowData', [])):
                        number = grid.get('startRow', 0) + offset + 1
                        values = row.get('values', [])
                        raw = values[0].get('userEnteredValue', {}) if values else {}
                        if 'formulaValue' in raw or 'numberValue' in raw or 'boolValue' in raw:
                            raise ValueError('Spreadsheet row identity must be plain text')
                        key = column_identity(raw.get('stringValue', ''))
                        self.identity_values[number] = key
                        if not key:
                            continue
                        old = [m for m in own['developerMetadata']
                               if m.get('location', {}).get('dimensionRange', {}).get('startIndex') == number - 1]
                        if old:
                            if len(old) != 1 or old[0].get('metadataValue') != key:
                                raise ValueError('Spreadsheet row identity column conflicts with the previous identity')
                            old[0]['_column_identity'] = True
                        else:
                            own['developerMetadata'].append({'metadataKey': ROW_KEY, 'metadataValue': key,
                                '_column_identity': True, 'location': {'dimensionRange': {
                                    'sheetId': self.sheet.id, 'dimension': 'ROWS',
                                    'startIndex': number - 1, 'endIndex': number}}})
        return metadata

    def _identity_request(self, number, key):
        if not column_identity(key):
            raise ValueError('Invalid spreadsheet row identity')
        if self.identity_column is None:
            return self._note_request(number, key)
        return {'updateCells': {'start': {'sheetId': self.sheet.id,
            'rowIndex': number - 1, 'columnIndex': self.identity_column},
            'rows': [{'values': [{'userEnteredValue': {'stringValue': key}}]}],
            'fields': 'userEnteredValue'}}

    def _clear_note_request(self, number):
        return {'updateCells': {'start': {'sheetId': self.sheet.id,
            'rowIndex': number - 1, 'columnIndex': self.note_column},
            'rows': [{'values': [{'note': without_identity_note(self.identity_notes.get(number, ''))}]}],
            'fields': 'note'}}

    def _note_request(self, number, key):
        return {'updateCells': {'start': {'sheetId': self.sheet.id,
            'rowIndex': number - 1, 'columnIndex': self.note_column},
            'rows': [{'values': [{'note': identity_note(self.identity_notes.get(number, ''), key)}]}],
            'fields': 'note'}}

    def _batch(self, requests):
        return self.sheet.client.batch_update(self.sheet.spreadsheet_id, {'requests': requests})

    def begin(self):
        # Блокируем повтор этого события в другом процессе того же рабочего каталога.
        directory = os.path.dirname(os.getenv('LOG_FILE', '/tmp/rf-import.log')) or '/tmp'
        if not self.expected[self.index].get('ID'):
            bootstrap = identity_key(*self.scope_seed, 'anonymous-row-bootstrap')
            self.bootstrap_lock = open(os.path.join(directory, 'rf-import-' + bootstrap + '.lock'), 'a')
            fcntl.flock(self.bootstrap_lock, fcntl.LOCK_EX)
            metadata = self._metadata(identities=True)
            own = next(s for s in metadata['sheets'] if s['properties']['sheetId'] == self.sheet.id)
            ids = [m['metadataValue'] for m in own.get('developerMetadata', [])
                   if m.get('metadataKey') == 'rf_import_row_uuid_v1' and m.get('location', {}).get('dimensionRange', {}).get('startIndex') == self.index - 1]
            if len(ids) > 1:
                raise ValueError('Multiple import row identities exist')
            self.parent_uuid = ids[0] if ids else uuid.uuid4().hex
            self.scope = identity_key(*self.scope_seed, self.parent_uuid)
            self.owner_prefix = 'rf_import_' + self.scope + '_'
            self.prefix = self.owner_prefix + uuid.uuid4().hex
        self.lock = open(os.path.join(directory, 'rf-import-' + self.scope + '.lock'), 'a')
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('The event is already being imported') from error
        metadata = self._metadata(identities=True)
        orphans = [r['namedRangeId'] for r in metadata.get('namedRanges', []) if r['name'].startswith(self.owner_prefix)]
        if orphans:
            self._batch([{'deleteNamedRange': {'namedRangeId': identifier}} for identifier in orphans])
        sheet = next(s for s in metadata['sheets'] if s['properties']['sheetId'] == self.sheet.id)
        row_keys = {}
        for item in sheet.get('developerMetadata', []):
            if item.get('metadataKey') == 'rf_import_row_uuid_v1':
                location = item.get('location', {}).get('dimensionRange', {})
                if location.get('dimension') == 'ROWS':
                    n = location['startIndex'] + 1
                    if n in row_keys:
                        raise ValueError('Multiple import row identities exist; administrator review is required')
                    row_keys[n] = item['metadataValue']
        event_keys = [row_keys[n] for n in self.event_indices if n in row_keys]
        if len(event_keys) != len(set(event_keys)):
            raise ValueError('Duplicate spreadsheet row identities; copied ID notes must be reviewed')
        event_id = self.expected[self.index].get('ID')
        if event_id:
            ids = retry_sheet(lambda: self.sheet.col_values(self.headers.index('ID') + 1))
            if sum(canonical(value) == event_id for value in ids[1:]) != 1:
                raise ValueError('The event ID is duplicated in the spreadsheet')
        requests = []
        needed = self.rows[-1][0] - getattr(self.sheet, 'row_count', self.rows[-1][0])
        if needed > 0:
            requests.append({'appendDimension': {'sheetId': self.sheet.id, 'dimension': 'ROWS', 'length': needed}})
        for n, row in self.rows:
            key = row_keys.get(n) or (self.parent_uuid if n == self.index and self.parent_uuid else uuid.uuid4().hex)
            if n in self.event_indices:
                if self.identity_column is not None:
                    if self.identity_values.get(n) != key:
                        requests.append(self._identity_request(n, key))
                    self.expected[n][ROW_COLUMN] = canonical(key)
                    row[ROW_COLUMN] = key
                    if note_identity(self.identity_notes.get(n, '')):
                        requests.append(self._clear_note_request(n))
                elif n not in row_keys:
                    # Совместимость с ещё не перенесёнными рабочими листами.
                    requests.append(self._note_request(n, key))
            if n in self.event_indices:
                row['_RF_ROW_UUID'] = key
                row['_RF_IMPORT_SCOPE'] = self.scope
            for col, header in enumerate(self.headers):
                name = self.prefix + '_' + str(n) + '_' + str(col)
                self.names[n, header] = name
                requests.append({'addNamedRange': {'namedRange': {'name': name, 'range': {
                    'sheetId': self.sheet.id, 'startRowIndex': n - 1, 'endRowIndex': n,
                    'startColumnIndex': col, 'endColumnIndex': col + 1}}}})
        # UUID и контрольные диапазоны записываются атомарно, до первого действия WP.
        try:
            self._batch(requests)
        except Exception:
            # Потерянный ответ batchUpdate проверяем чтением, не создаём metadata повторно.
            present = {r['name'] for r in self._metadata().get('namedRanges', [])}
            if not set(self.names.values()).issubset(present):
                raise
        self.check(identities=True)
        if hasattr(self, 'bootstrap_lock'):
            self.bootstrap_lock.close()
        return self

    def check(self, identities=False):
        metadata = self._metadata(identities=identities)
        ranges = {x['name']: x['range'] for x in metadata.get('namedRanges', [])}
        positions = {}
        for (n, header), name in self.names.items():
            grid = ranges.get(name)
            if not grid or grid.get('sheetId', 0) != self.sheet.id or grid['endRowIndex'] - grid.get('startRowIndex', 0) != 1 or grid['endColumnIndex'] - grid.get('startColumnIndex', 0) != 1:
                raise ValueError('The spreadsheet structure changed during import; retry this event')
            positions.setdefault(n, set()).add(grid.get('startRowIndex', 0) + 1)
        if any(len(p) != 1 for p in positions.values()):
            raise ValueError('Event rows changed during import; retry this event')
        actual_rows = [next(iter(positions[n])) for n, _ in self.rows]
        if [n - actual_rows[0] for n in actual_rows] != self.offsets:
            raise ValueError('Event rows were inserted, removed or sorted during import; retry this event')
        if identities:
            sheet_meta = next(s for s in metadata['sheets'] if s['properties']['sheetId'] == self.sheet.id)
            row_ids = {}
            for item in sheet_meta.get('developerMetadata', []):
                location = item.get('location', {}).get('dimensionRange', {})
                if item.get('metadataKey') == 'rf_import_row_uuid_v1' and location.get('dimension') == 'ROWS':
                    row_ids.setdefault(location['startIndex'] + 1, []).append(item['metadataValue'])
            for offset, (n, row) in enumerate(self.rows):
                if n in self.event_indices and row_ids.get(actual_rows[offset]) != [row['_RF_ROW_UUID']]:
                    raise ValueError('Spreadsheet row identity changed during import; retry this event')
        quoted = "'" + self.sheet.title.replace("'", "''") + "'!"
        result = retry_sheet(lambda: self.sheet.client.values_batch_get(self.sheet.spreadsheet_id,
            ranges=[quoted + '1:1', quoted + 'A' + str(actual_rows[0]) + ':ZZ' + str(actual_rows[-1])]))
        batches = result.get('valueRanges', [])
        if len(batches) != 2 or not batches[0].get('values'):
            raise ValueError('Spreadsheet checkpoint could not be verified')
        live_headers = batches[0]['values'][0]
        values = batches[1].get('values', [])
        for (n, header), name in self.names.items():
            col = ranges[name].get('startColumnIndex', 0)
            if col >= len(live_headers) or live_headers[col] != header:
                raise ValueError('Spreadsheet headers changed during import; retry this event')
        for offset, (n, _) in enumerate(self.rows):
            offset = actual_rows[offset] - actual_rows[0]
            cells = values[offset] if offset < len(values) else []
            for header in self.headers:
                if n == getattr(self, 'boundary', None) and header != 'ID':
                    continue
                col = live_headers.index(header)
                value = cells[col] if col < len(cells) else ''
                if canonical(value) != self.expected[n][header]:
                    raise ValueError('Spreadsheet data changed during import; retry this event')

    def set_row_uuid(self, n, value):
        self.check()
        if any(number != n and row.get('_RF_ROW_UUID') == value for number, row in self.event_rows):
            raise ValueError('WordPress row identity belongs to another event row')
        metadata = self._metadata(identities=True)
        anchors = {r['name']: r['range'] for r in metadata.get('namedRanges', [])}
        live_row = anchors[self.names[n, 'ID']]['startRowIndex']
        sheet = next(s for s in metadata['sheets'] if s['properties']['sheetId'] == self.sheet.id)
        items = [m for m in sheet.get('developerMetadata', []) if m.get('metadataKey') == 'rf_import_row_uuid_v1' and m.get('location', {}).get('dimensionRange', {}).get('startIndex') == live_row]
        if len(items) != 1:
            raise ValueError('Spreadsheet row identity cannot be verified')
        requests = []
        if items[0].get('metadataId') is not None:
            requests.append({'updateDeveloperMetadata': {'dataFilters': [{'developerMetadataLookup': {'metadataId': items[0]['metadataId']}}],
                'developerMetadata': {'metadataValue': value}, 'fields': 'metadataValue'}})
        if self.identity_column is not None:
            requests.append(self._identity_request(live_row + 1, value))
            self.expected[n][ROW_COLUMN] = canonical(value)
            next(row for number, row in self.event_rows if number == n)[ROW_COLUMN] = value
            if note_identity(self.identity_notes.get(live_row + 1, '')):
                requests.append(self._clear_note_request(live_row + 1))
        elif items[0].get('_note_identity') or note_identity(self.identity_notes.get(live_row + 1, '')):
            requests.append(self._note_request(live_row + 1, value))
        self._batch(requests)
        next(row for number, row in self.event_rows if number == n)['_RF_ROW_UUID'] = value
        self.check(identities=True)

    def write(self, n, updates):
        self.check()
        data = [{'range': self.names[n, h], 'values': [[v]]} for h, v in updates.items()]
        # Имена следуют за переносом колонок и вставкой строк даже после проверки.
        retry_sheet(lambda: self.sheet.client.values_batch_update(self.sheet.spreadsheet_id, {'valueInputOption': 'RAW', 'data': data}))
        for h, v in updates.items():
            self.expected[n][h] = canonical(v)
        self.check()

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            metadata = self._metadata()
            ids = [r['namedRangeId'] for r in metadata.get('namedRanges', []) if r['name'].startswith(self.prefix)]
            if ids:
                self._batch([{'deleteNamedRange': {'namedRangeId': i}} for i in ids])
        finally:
            if hasattr(self, 'lock'):
                self.lock.close()
            if hasattr(self, 'bootstrap_lock'):
                self.bootstrap_lock.close()


@contextmanager
def event_sheet(index, row, following, headers, wp_url):
    from _1_google_loader import _get_sheet_with_retry
    session = EventSheet(_get_sheet_with_retry(), index, row, following, headers, wp_url)
    token = ACTIVE.set(session)
    try:
        session.begin()
        yield session
    finally:
        ACTIVE.reset(token)
        session.close()


def assert_current():
    session = ACTIVE.get()
    if session:
        session.check()
