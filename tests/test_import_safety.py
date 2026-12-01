"""Регрессии независимого аудита: ID остаётся личностью, а не ценовым ключом."""
from unittest.mock import Mock
import pytest
import _6_create_variations as v

@pytest.mark.parametrize('lang',['pt','en','es'])
def test_price_change_of_identical_options_keeps_ids_and_fees(monkeypatch,lang):
    existing=[{'id':11,'regular_price':'10','attributes':[{'id':1,'option':'5 km'}],'meta_data':[{'key':'_event_administration_fee','value':'2.35'}]},
              {'id':12,'regular_price':'20','attributes':[{'id':1,'option':'5 km'}],'meta_data':[{'key':'_event_administration_fee','value':'1.00'}]}]
    monkeypatch.setattr(v,'_build_product_attr_map',lambda pid:{'Distance':1})
    monkeypatch.setattr(v,'_load_all_variations',lambda *a,**k:existing)
    response=Mock();response.json.return_value={};request=Mock(return_value=response)
    monkeypatch.setattr(v,'_wcapi_request_with_retry',request)
    entries=[{'row_index':2,'existing_variation_id':11,'regular_price':'20','attributes':[{'name':'Distance','id':1,'option':'5 km'}]},
             {'row_index':3,'existing_variation_id':12,'regular_price':'30','attributes':[{'name':'Distance','id':1,'option':'5 km'}]}]
    assert v.sync_variations_by_ids(1,entries,lang)=={2:11,3:12}
    assert [c.args[0] for c in request.call_args_list]==['PUT','PUT']
    assert all('meta_data' not in c.args[2] for c in request.call_args_list)
    assert [x['meta_data'][0]['value'] for x in existing]==['2.35','1.00']

@pytest.mark.parametrize('ids',[[11,11],[11,999]])
def test_bad_ids_fail_before_mutation(monkeypatch,ids):
    monkeypatch.setattr(v,'_build_product_attr_map',lambda pid:{'Distance':1})
    monkeypatch.setattr(v,'_load_all_variations',lambda *a,**k:[{'id':11}])
    request=Mock();monkeypatch.setattr(v,'_wcapi_request_with_retry',request)
    with pytest.raises(ValueError):
        v.sync_variations_by_ids(1,[{'row_index':i,'existing_variation_id':vid} for i,vid in enumerate(ids)],'pt')
    request.assert_not_called()
