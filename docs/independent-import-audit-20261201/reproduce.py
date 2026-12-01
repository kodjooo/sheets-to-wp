import json
from unittest.mock import Mock
from pytest import MonkeyPatch
import main as m
from test_trilingual_import import workflow
from test_joint_content import sample
from joint_content import validate_joint_result

p=MonkeyPatch();w=workflow.__wrapped__(p);normal=m._batch_update_cells
failed=[False]
def write(index,updates,headers):
    if 'WP PRODUCT ID PT' in updates and not failed[0]:
        failed[0]=True
        raise RuntimeError('simulated exhausted Sheets retries')
    return normal(index,updates,headers)
p.setattr(m,'_batch_update_cells',write)
try:w.run()
except RuntimeError:pass
first=list(w.created);first_id=w.row.get('WP PRODUCT ID PT')
p.setattr(m,'_batch_update_cells',normal);w.run()
print('CHECKPOINT_FAILURE',json.dumps({'created_before_retry':first,'persisted_id_before_retry':first_id,'created_after_retry':w.created}))
p.undo()

import _6_create_variations as v
p=MonkeyPatch();p.setattr(v,'_build_product_attr_map',lambda pid:{'Distance':1})
p.setattr(v,'_load_all_variations',lambda *a,**k:[
    {'id':11,'regular_price':'10','attributes':[{'id':1,'option':'5 km'}],'meta_data':[{'key':'_event_administration_fee','value':'2.35'}]},
    {'id':12,'regular_price':'20','attributes':[{'id':1,'option':'5 km'}],'meta_data':[{'key':'_event_administration_fee','value':'1.00'}]}])
calls=[]
def request(method,endpoint,payload=None):
    calls.append([method,endpoint,payload]);r=Mock();r.json.return_value={'id':13};return r
p.setattr(v,'_wcapi_request_with_retry',request)
entries=[{'row_index':2,'existing_variation_id':11,'regular_price':'20','attributes':[{'id':1,'name':'Distance','option':'5 km'}]},
         {'row_index':3,'existing_variation_id':12,'regular_price':'30','attributes':[{'id':1,'name':'Distance','option':'5 km'}]}]
result=v.sync_variations_by_ids(1,entries,lang='pt')
print('PRICE_CHANGE_ID_SWAP',json.dumps({'mapping':result,'calls':calls,'deleted_variation_fee':'2.35'}))
p.undo()

p=MonkeyPatch();w=workflow.__wrapped__(p);p.setattr(m,'get_coordinates_with_city_fallback',lambda *a:(None,None))
try:w.run()
except ValueError as e:
    print('GEOCODER_OUTAGE',str(e),'AI_calls',m.call_openai_assistant.call_count,m.call_second_openai_assistant.call_count,'created',w.created)
p.undo()

a=sample();a['cancellation']='No cancellation policy is provided.'
try:validate_joint_result(a)
except ValueError as e:print('ABSENCE_SYNONYM_BLOCKS',str(e))
