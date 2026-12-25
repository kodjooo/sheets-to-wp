"""Сохранённые варианты восстанавливают родителей до любых операций создания."""
from unittest.mock import Mock
import pytest
import legacy_import_safety as safety
import trilingual_import as tri


def record(id,kind,language,parent=0,group=10,status='draft'):
    return {'id':id,'type':kind,'language':language,'parent_id':parent,'translation_group':group,'status':status}


def setup(monkeypatch, changes=None):
    row={'ID':'3019','WP VARIATION ID PT':'11','WP VARIATION ID EN':'21','PRICE':'','DISTANCE':'10 km'}
    records={1:record(1,'product','pt'),2:record(2,'product','en'),
             11:record(11,'product_variation','pt',1,status='publish'),21:record(21,'product_variation','en',2,status='publish')}
    if changes:changes(records,row)
    read=Mock(return_value=records);monkeypatch.setattr(safety,'read_saved_records',read)
    link=Mock();monkeypatch.setattr(tri,'link_variations',link)
    return row,records,read,link


def test_exact_variation_parents_restore_blank_product_ids(monkeypatch):
    row,records,read,link=setup(monkeypatch);write=Mock();before=dict(row)
    safety.prepare_legacy({},2,row,[],write)
    write.assert_called_once_with({'WP PRODUCT ID PT':1,'WP PRODUCT ID EN':2})
    assert all(row[k]==v for k,v in before.items())
    link.assert_called_once_with({},11,21,'en')
    # Повтор сохраняет прежние ID и не записывает их повторно.
    write.reset_mock();safety.prepare_legacy({},2,row,[],write);write.assert_not_called()


@pytest.mark.parametrize('bad',['foreign_parent','wrong_language','different_group','trashed','duplicate_variation'])
def test_bad_saved_ids_fail_before_writes_or_linking(monkeypatch,bad):
    def change(records,row):
        if bad=='foreign_parent':row['WP PRODUCT ID PT']='99';records[99]=record(99,'product','pt')
        elif bad=='wrong_language':records[21]['language']='pt'
        elif bad=='different_group':records[2]['translation_group']=20
        elif bad=='trashed':records[1]['status']='trash'
    row,records,read,link=setup(monkeypatch,change);write=Mock();following=[]
    if bad=='duplicate_variation':following=[(3,{'DISTANCE':'20 km','WP VARIATION ID PT':'11'})]
    with pytest.raises(ValueError):safety.prepare_legacy({},2,row,following,write)
    write.assert_not_called();link.assert_not_called()


def test_no_saved_ids_does_not_require_new_customer_fields(monkeypatch):
    row={'ID':'new','DISTANCE':'NO VALUE','PRICE':''};write=Mock()
    monkeypatch.setattr(safety,'read_saved_records',lambda config,ids:{})
    monkeypatch.setattr(tri,'link_variations',Mock())
    assert safety.prepare_legacy({},2,row,[],write)==[(2,row)]
    write.assert_not_called()


def test_identity_recovers_primary_after_lost_create_response(monkeypatch):
    row={'ID':'new','DISTANCE':'5 km','_RF_IMPORT_SCOPE':'scope'};write=Mock()
    monkeypatch.setattr(safety,'read_saved_records',lambda config,ids:{})
    identity=Mock(side_effect=[101,None]);monkeypatch.setattr(safety,'identity_request',identity)
    safety.prepare_legacy({},2,row,[],write)
    assert row['WP PRODUCT ID PT']==101 and row['_RF_IMPORT_KEY']
    write.assert_called_once_with({'WP PRODUCT ID PT':101})


def test_english_creation_is_idempotent_and_keeps_two_language_scheme(monkeypatch):
    ensure=Mock(return_value=2);monkeypatch.setattr(tri,'ensure_translation',ensure);write=Mock();row={}
    assert safety.ensure_legacy_english({},row,1,write)==2
    assert safety.ensure_legacy_english({},row,1,write)==2
    assert ensure.call_args_list[0].kwargs=={'scheme':'LEGACY'}
    assert ensure.call_args_list[1].args==({},1,'en',2)


@pytest.mark.parametrize('lang',['pt','en','es'])
def test_legacy_empty_price_keeps_saved_price_and_commission(monkeypatch,lang):
    import _6_create_variations as variations
    previous=[{'id':11,'regular_price':'25','attributes':[{'id':1,'option':'old'}],
               'meta_data':[{'key':'_event_administration_fee','value':'2.50'}]}]
    monkeypatch.setattr(variations,'_build_product_attr_map',lambda pid:{'Distance':1})
    monkeypatch.setattr(variations,'_load_all_variations',lambda *a,**k:previous)
    response=Mock();response.json.return_value={};request=Mock(return_value=response)
    monkeypatch.setattr(variations,'_wcapi_request_with_retry',request)
    entries=[{'row_index':2,'existing_variation_id':11,'regular_price':'','_RF_KEEP_EMPTY_PRICE':True,
              'attributes':[{'name':'Distance','id':1,'option':'new'}]}]
    assert variations.sync_variations_by_ids(1,entries,lang)=={2:11}
    assert request.call_args.args[2]['regular_price']=='25'
    assert 'meta_data' not in request.call_args.args[2]
