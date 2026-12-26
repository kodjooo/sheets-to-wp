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
        self.notes={}
        self.requests=[]
        self.client=SimpleNamespace(fetch_sheet_metadata=self.fetch_metadata,batch_update=self.batch,values_batch_update=self.write,values_batch_get=lambda *a,**k: {'valueRanges':[{'values':[self.headers]},{'values':self.values}]},request=lambda *a,**k: SimpleNamespace(json=lambda:{'matchedDeveloperMetadata':[{'developerMetadata':m} for m in deepcopy(self.metadata['sheets'][0]['developerMetadata'])]}))
    def fetch_metadata(self,sid,params=None):
        if not params:return deepcopy(self.metadata)
        import re
        area=params['ranges'].split('!')[1]
        a,b,end=re.fullmatch(r'([A-Z]+)(\d+):[A-Z]+(\d+)',area).groups()
        col=0
        for letter in a:col=col*26+ord(letter)-64
        return {'sheets':[{'properties':{'sheetId':self.id},'data':[{'startRow':int(b)-1,'startColumn':col-1,
            'rowData':[{'values':[dict(note=self.notes.get((n,col-1),''), **({'userEnteredValue':{'stringValue':str(self.values[n-2][col-1])}} if 0<=n-2<len(self.values) and col<=len(self.values[n-2]) and self.values[n-2][col-1]!='' else {}))]} for n in range(int(b),int(end)+1)]}]}]}
    def col_values(self,n):return [self.headers[n-1]] + [r[n-1] for r in self.values]
    def row_values(self,n):return self.headers if n==1 else self.values[n-2]
    def get(self,range):return self.values
    def batch(self,sid,body):
        self.requests.extend(deepcopy(body['requests']))
        for item in body['requests']:
            if 'createDeveloperMetadata' in item:
                self.metadata['sheets'][0]['developerMetadata'].append(deepcopy(item['createDeveloperMetadata']['developerMetadata']))
            if 'addNamedRange' in item:
                r=deepcopy(item['addNamedRange']['namedRange']);r['namedRangeId']=r['name'];self.metadata['namedRanges'].append(r)
            if 'deleteNamedRange' in item:
                self.metadata['namedRanges']=[r for r in self.metadata['namedRanges'] if r['namedRangeId']!=item['deleteNamedRange']['namedRangeId']]
            if 'updateCells' in item:
                change=item['updateCells'];start=change['start']
                cell=change['rows'][0]['values'][0]
                if change['fields']=='note':
                    self.notes[start['rowIndex']+1,start['columnIndex']]=cell['note']
                else:
                    assert change['fields']=='userEnteredValue'
                    self.values[start['rowIndex']-1][start['columnIndex']]=cell['userEnteredValue']['stringValue']
            if 'updateDeveloperMetadata' in item:
                change=item['updateDeveloperMetadata'];mid=change['dataFilters'][0]['developerMetadataLookup']['metadataId']
                next(m for m in self.metadata['sheets'][0]['developerMetadata'] if m['metadataId']==mid)['metadataValue']=change['developerMetadata']['metadataValue']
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


def test_full_legacy_quota_does_not_create_more_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'))
    sheet=FakeSheet();original=sheet.batch
    def capped(sid,body):
        assert not any('createDeveloperMetadata' in item for item in body['requests'])
        return original(sid,body)
    sheet.client.batch_update=capped
    sheet.notes[2,0]='Customer note: keep unchanged'
    first=session(sheet)
    try:
        first.begin();key=first.event_rows[0][1]['_RF_ROW_UUID'];first.write(2,{'WP PRODUCT ID PT':88})
    finally:first.close()
    second=session(sheet)
    try:
        second.begin();assert second.event_rows[0][1]['_RF_ROW_UUID']==key
        assert sheet.notes[2,0].startswith('Customer note: keep unchanged\n')
        assert sheet.values[0][2:] == ['12',88]
    finally:second.close()
    assert not sheet.metadata['namedRanges']


def test_legacy_identity_is_preserved_without_note_migration(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=ZeroGridSheet()
    legacy={'metadataId':1,'metadataKey':'rf_import_row_uuid_v1','metadataValue':'b'*32,
            'location':{'dimensionRange':{'dimension':'ROWS','startIndex':1,'endIndex':2}}}
    sheet.metadata['sheets'][0]['developerMetadata']=[deepcopy(legacy)]
    s=session(sheet)
    try:
        s.begin();assert s.event_rows[0][1]['_RF_ROW_UUID']=='b'*32
        assert sheet.metadata['sheets'][0]['developerMetadata']==[legacy]
        assert (2,0) not in sheet.notes
    finally:s.close()


def test_identity_note_can_restore_wordpress_uuid(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=FakeSheet();s=session(sheet)
    try:
        s.begin();s.set_row_uuid(2,'c'*32)
        assert s.event_rows[0][1]['_RF_ROW_UUID']=='c'*32
        from sheet_event import note_identity
        assert note_identity(sheet.notes[2,0])=='c'*32
        assert not sheet.metadata['sheets'][0]['developerMetadata']
    finally:s.close()


def test_changed_identity_note_is_rejected(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=FakeSheet();s=session(sheet)
    try:
        s.begin();sheet.notes[2,0]='[RaceFinder row identity v1: '+'d'*32+']'
        with pytest.raises(ValueError,match='identity changed'):s.check(identities=True)
    finally:s.close()


def test_conflicting_note_does_not_override_legacy_uuid(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=FakeSheet();s=session(sheet)
    sheet.metadata['sheets'][0]['developerMetadata']=[{'metadataId':1,'metadataKey':'rf_import_row_uuid_v1','metadataValue':'e'*32,
        'location':{'dimensionRange':{'sheetId':7,'dimension':'ROWS','startIndex':1,'endIndex':2}}}]
    sheet.notes[2,0]='[RaceFinder row identity v1: '+'f'*32+']'
    try:
        with pytest.raises(ValueError,match='conflicts'):s.begin()
        assert not sheet.writes
    finally:s.close()


def test_child_notes_survive_repeat_without_new_metadata(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=FakeSheet()
    sheet.headers.append('DISTANCE');sheet.values[0].append('10 km');sheet.values[1].append('5 km')
    first=session(sheet)
    try:
        first.begin();keys=[r['_RF_ROW_UUID'] for _,r in first.event_rows]
        assert len(keys)==2 and len(set(keys))==2
    finally:first.close()
    second=session(sheet)
    try:
        second.begin();assert [r['_RF_ROW_UUID'] for _,r in second.event_rows]==keys
        assert not any('createDeveloperMetadata' in r for r in sheet.requests)
    finally:second.close()


def test_id_column_move_keeps_persistent_identity(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=FakeSheet();s=session(sheet)
    try:
        s.begin();key=s.event_rows[0][1]['_RF_ROW_UUID']
        sheet.headers[0],sheet.headers[3]=sheet.headers[3],sheet.headers[0]
        for row in sheet.values:row[0],row[3]=row[3],row[0]
        sheet.notes={(n,3 if col==0 else 0 if col==3 else col):value for (n,col),value in sheet.notes.items()}
        for named in sheet.metadata['namedRanges']:
            grid=named['range'];col=grid.get('startColumnIndex',0)
            if col in (0,3):grid.update(startColumnIndex=3-col,endColumnIndex=4-col)
        s.check(identities=True);s.write(2,{'WP PRODUCT ID PT':88})
        assert sheet.values[0][0]==88 and sheet.values[0][3]=='QA'
        from sheet_event import note_identity
        assert note_identity(sheet.notes[2,3])==key
    finally:s.close()


def test_copied_child_identity_is_rejected_before_any_write(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=FakeSheet()
    sheet.headers.append('DISTANCE');sheet.values[0].append('10 km');sheet.values[1].append('10 km')
    marker='[RaceFinder row identity v1: '+'a'*32+']'
    sheet.notes[2,0]=marker;sheet.notes[3,0]=marker;s=session(sheet)
    try:
        with pytest.raises(ValueError,match='Duplicate spreadsheet row identities'):s.begin()
        assert not sheet.requests and not sheet.writes
        assert sheet.notes[2,0]==sheet.notes[3,0]==marker
    finally:s.close()


def test_restored_identity_cannot_merge_two_variant_rows(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=FakeSheet()
    sheet.headers.append('DISTANCE');sheet.values[0].append('10 km');sheet.values[1].append('10 km');s=session(sheet)
    try:
        s.begin();notes=deepcopy(sheet.notes);count=len(sheet.requests)
        with pytest.raises(ValueError,match='belongs to another event row'):
            s.set_row_uuid(3,s.event_rows[0][1]['_RF_ROW_UUID'])
        assert sheet.notes==notes and len(sheet.requests)==count
    finally:s.close()


def column_sheet():
    from sheet_event import ROW_COLUMN
    sheet=FakeSheet();sheet.headers.extend(['DISTANCE',ROW_COLUMN])
    sheet.values[0].extend(['10 km','']);sheet.values[1].extend(['5 km',''])
    return sheet


def test_column_storage_keeps_ids_on_repeat_without_notes(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=column_sheet();first=session(sheet)
    try:
        first.begin();keys=[r['_RF_ROW_UUID'] for _,r in first.event_rows]
        assert [r[-1] for r in sheet.values]==keys
        first.write(2,{'WP PRODUCT ID PT':88})
    finally:first.close()
    second=session(sheet)
    try:
        second.begin();assert [r['_RF_ROW_UUID'] for _,r in second.event_rows]==keys
        assert not any(sheet.notes.values())
        assert not any('createDeveloperMetadata' in r for r in sheet.requests)
    finally:second.close()


def test_note_migrates_atomically_to_column_and_keeps_customer_text(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=column_sheet();key='b'*32
    sheet.notes[2,0]='Customer note\n[RaceFinder row identity v1: '+key+']';s=session(sheet)
    try:
        s.begin();assert sheet.values[0][-1]==key and sheet.notes[2,0]=='Customer note'
        assert s.event_rows[0][1]['_RF_ROW_UUID']==key
    finally:s.close()


def test_legacy_metadata_copied_to_column_without_replacing_id(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=column_sheet();key='c'*32
    legacy={'metadataId':1,'metadataKey':'rf_import_row_uuid_v1','metadataValue':key,
            'location':{'dimensionRange':{'sheetId':7,'dimension':'ROWS','startIndex':1,'endIndex':2}}}
    sheet.metadata['sheets'][0]['developerMetadata']=[deepcopy(legacy)];s=session(sheet)
    try:
        s.begin();assert sheet.values[0][-1]==key
        assert sheet.metadata['sheets'][0]['developerMetadata']==[legacy]
    finally:s.close()


@pytest.mark.parametrize('storage',['note','metadata'])
def test_conflicting_column_never_overrides_existing_identity(tmp_path,monkeypatch,storage):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=column_sheet();sheet.values[0][-1]='a'*32
    if storage=='note':sheet.notes[2,0]='[RaceFinder row identity v1: '+'b'*32+']'
    else:sheet.metadata['sheets'][0]['developerMetadata']=[{'metadataId':1,'metadataKey':'rf_import_row_uuid_v1','metadataValue':'b'*32,'location':{'dimensionRange':{'sheetId':7,'dimension':'ROWS','startIndex':1,'endIndex':2}}}]
    s=session(sheet)
    try:
        with pytest.raises(ValueError,match='conflicts'):s.begin()
        assert not sheet.requests and sheet.values[0][-1]=='a'*32
    finally:s.close()


def test_copied_uuid_column_aborts_before_mutation(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=column_sheet()
    for r in sheet.values:r[-1]='a'*32
    s=session(sheet)
    try:
        with pytest.raises(ValueError,match='Duplicate spreadsheet row identities'):s.begin()
        assert not sheet.requests
    finally:s.close()


def test_backend_uuid_restore_updates_column_and_checkpoint(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=column_sheet();s=session(sheet)
    try:
        s.begin();s.set_row_uuid(2,'d'*32);s.check(identities=True)
        assert sheet.values[0][-1]=='d'*32
        assert not any(sheet.notes.values())
    finally:s.close()


def test_identity_column_move_follows_named_cells(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=column_sheet();s=session(sheet)
    try:
        s.begin();key=sheet.values[0][-1]
        sheet.headers[2],sheet.headers[5]=sheet.headers[5],sheet.headers[2]
        for r in sheet.values:r[2],r[5]=r[5],r[2]
        for named in sheet.metadata['namedRanges']:
            g=named['range'];col=g.get('startColumnIndex',0)
            if col in (2,5):g.update(startColumnIndex=7-col,endColumnIndex=8-col)
        s.check(identities=True);s.write(2,{'WP PRODUCT ID PT':88})
        assert sheet.values[0][2]==key and sheet.values[0][5]=='12'
    finally:s.close()


def test_changed_identity_cell_aborts_without_business_write(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_FILE',str(tmp_path/'test.log'));sheet=column_sheet();s=session(sheet)
    try:
        s.begin();sheet.values[0][-1]='e'*32
        with pytest.raises(ValueError):s.write(2,{'WP PRODUCT ID PT':88})
        assert not sheet.writes
    finally:s.close()


@pytest.mark.parametrize('text,expected',[
    ('[RaceFinder row identity v1: '+'a'*32+']',''),
    ('User text\n[RaceFinder row identity v1: '+'a'*32+']','User text'),
    ('User text\n\n[RaceFinder row identity v1: '+'a'*32+']','User text\n'),
    ('[RaceFinder row identity v1: '+'a'*32+']\nUser text','User text'),
    ('First\n[RaceFinder row identity v1: '+'a'*32+']\nLast','First\nLast'),
    ('Unrelated note','Unrelated note'),
])
def test_remove_only_service_note_line(text,expected):
    from sheet_event import without_identity_note
    assert without_identity_note(text)==expected
