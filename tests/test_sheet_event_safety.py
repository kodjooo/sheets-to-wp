"""Сдвиг ячеек не переносит контрольные ID на другое событие."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from sheet_event import EventSheet


class FakeSheet:
    id=7
    title='QA'
    spreadsheet_id='qa'
    def __init__(self):
        self.headers=['ID','STATUS','PRICE','WP PRODUCT ID PT']
        self.values=[['QA','Revised (complete)','12',''],['','','20','']]
        self.metadata={'sheets':[{'properties':{'sheetId':7},'developerMetadata':[]}],'namedRanges':[]}
        self.writes=[]
        self.client=SimpleNamespace(fetch_sheet_metadata=lambda sid:deepcopy(self.metadata),batch_update=self.batch,values_batch_update=self.write,values_batch_get=lambda *a,**k: {'valueRanges':[{'values':[self.headers]},{'values':self.values}]},request=lambda *a,**k: SimpleNamespace(json=lambda:{'matchedDeveloperMetadata':[{'developerMetadata':m} for m in deepcopy(self.metadata['sheets'][0]['developerMetadata'])]}))
    def col_values(self,n):return [self.headers[n-1]] + [r[n-1] for r in self.values]
    def row_values(self,n):return self.headers if n==1 else self.values[n-2]
    def get(self,range):return self.values
    def batch(self,sid,body):
        for item in body['requests']:
            if 'createDeveloperMetadata' in item:
                self.metadata['sheets'][0]['developerMetadata'].append(deepcopy(item['createDeveloperMetadata']['developerMetadata']))
            if 'addNamedRange' in item:
                r=deepcopy(item['addNamedRange']['namedRange']);r['namedRangeId']=r['name'];self.metadata['namedRanges'].append(r)
            if 'deleteNamedRange' in item:
                self.metadata['namedRanges']=[r for r in self.metadata['namedRanges'] if r['namedRangeId']!=item['deleteNamedRange']['namedRangeId']]
    def write(self,sid,body):
        self.writes.append(body)
        for item in body['data']:
            grid=next(r['range'] for r in self.metadata['namedRanges'] if r['name']==item['range'])
            self.values[grid['startRowIndex']-1][grid.get('startColumnIndex',0)]=item['values'][0][0]


def session(sheet):
    row=dict(zip(sheet.headers,sheet.values[0]));child=dict(zip(sheet.headers,sheet.values[1]))
    return EventSheet(sheet,2,row,[(3,child)],sheet.headers,'https://dev.example.test')


def test_column_move_follows_named_cells(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=FakeSheet();s=session(sheet);s.begin()
    sheet.headers[2],sheet.headers[3]=sheet.headers[3],sheet.headers[2]
    for row in sheet.values:row[2],row[3]=row[3],row[2]
    for named in sheet.metadata['namedRanges']:
        grid=named['range'];col=grid['startColumnIndex']
        if col in (2,3):grid.update(startColumnIndex=5-col,endColumnIndex=6-col)
    s.write(2,{'WP PRODUCT ID PT':88});assert sheet.values[0][2]==88 and sheet.values[0][3]=='12'
    s.close();assert not sheet.metadata['namedRanges']


@pytest.mark.parametrize('change',['sort','edit','missing_anchor','insert_inside'])
def test_concurrent_change_aborts_without_write(tmp_path,monkeypatch,change):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=FakeSheet();s=session(sheet);s.begin()
    if change=='sort':sheet.values.reverse()
    if change=='edit':sheet.values[0][2]='99'
    if change=='missing_anchor':sheet.metadata['namedRanges'].pop()
    if change=='insert_inside':
        for named in sheet.metadata['namedRanges']:
            if named['range']['startRowIndex']==2:
                named['range']['startRowIndex']+=1;named['range']['endRowIndex']+=1
    with pytest.raises(ValueError):s.write(2,{'WP PRODUCT ID PT':88})
    assert not sheet.writes;s.close()


def test_blank_id_uses_one_persisted_bootstrap_identity(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=FakeSheet();sheet.values[0][0]=''
    first=session(sheet);second=session(sheet)
    first.begin()
    with pytest.raises(RuntimeError,match='already'):
        second.begin()
    assert first.scope==second.scope
    second.close();first.close()


def test_sheets_rate_limit_is_retried(monkeypatch):
    from sheet_event import retry_sheet
    from unittest.mock import Mock
    class Limited(Exception):response=SimpleNamespace(status_code=429)
    call=Mock(side_effect=[Limited(),42]);sleep=Mock();monkeypatch.setattr('sheet_event.time.sleep',sleep)
    assert retry_sheet(call)==42
    assert call.call_count==2 and sleep.call_args.args[0]>=30


class ZeroGridSheet(FakeSheet):
    # Google не возвращает нулевой sheetId у диапазонов основной вкладки.
    id = 0
    def __init__(self):
        super().__init__()
        self.metadata['sheets'][0]['properties']['sheetId'] = 0
    def batch(self, sid, body):
        super().batch(sid, body)
        for item in self.metadata['sheets'][0]['developerMetadata']:
            dimension = item.get('location', {}).get('dimensionRange', {})
            if dimension.get('sheetId') == 0:
                del dimension['sheetId']
        for named in self.metadata['namedRanges']:
            grid = named['range']
            for key in ('sheetId', 'startRowIndex', 'startColumnIndex'):
                if grid.get(key) == 0:
                    del grid[key]


def test_implicit_zero_sheet_and_column_indices_allow_verified_write(tmp_path, monkeypatch):
    monkeypatch.setenv('LOG_FILE', str(tmp_path/'test.log'))
    sheet = ZeroGridSheet(); s = session(sheet)
    try:
        s.begin(); s.write(2, {'ID': 'QA', 'WP PRODUCT ID PT': 88})
        assert sheet.values[0][3] == 88
    finally:
        s.close()


def test_implicit_zero_sheet_still_rejects_another_sheet(tmp_path, monkeypatch):
    monkeypatch.setenv('LOG_FILE', str(tmp_path/'test.log'))
    sheet = ZeroGridSheet(); s = session(sheet)
    try:
        s.begin(); sheet.metadata['namedRanges'][0]['range']['sheetId'] = 7
        with pytest.raises(ValueError, match='structure changed'):
            s.write(2, {'WP PRODUCT ID PT': 88})
        assert not sheet.writes
    finally:
        s.close()


def test_implicit_zero_sheet_reuses_existing_row_uuid_on_repeat(tmp_path, monkeypatch):
    monkeypatch.setenv('LOG_FILE', str(tmp_path/'test.log'))
    sheet = ZeroGridSheet(); first = session(sheet)
    try:
        first.begin(); key = first.event_rows[0][1]['_RF_ROW_UUID']
    finally:
        first.close()
    count = len(sheet.metadata['sheets'][0]['developerMetadata'])
    second = session(sheet)
    try:
        second.begin()
        assert second.event_rows[0][1]['_RF_ROW_UUID'] == key
        assert len(sheet.metadata['sheets'][0]['developerMetadata']) == count
    finally:
        second.close()
