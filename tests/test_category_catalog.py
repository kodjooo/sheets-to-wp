"""Формат Антонио не меняется: проверяем выбор существующей группы и её иерархию."""
import json
from unittest.mock import Mock
import pytest
import category_catalog as catalog
import trilingual_import as tri
from test_trilingual_import import workflow

ROOTS={'en':17,'pt':129,'es':10508}


def node(id,name,lang,parent,translations):
    return {'id':id,'name':name,'lang':lang,'parent':parent,'translations':translations}


def records():
    group={'en':29,'pt':247,'es':10523};duplicate={'en':12088,'pt':12090,'es':12089}
    return [node(i,n,l,0,ROOTS) for l,i,n in [('en',17,'Running'),('pt',129,'Corrida'),('es',10508,'Carreras')]]+[
        node(29,'Ultra Marathons','en',17,group),node(247,'Ultra Maratonas','pt',129,group),node(10523,'Ultramaratones','es',10508,group),
        node(12088,'Ultra Marathon','en',17,duplicate),node(12090,'Ultra Marathon','pt',0,duplicate),node(12089,'Ultra Maratón','es',10508,duplicate)]


@pytest.mark.parametrize('label',['Ultra marathon','Ultra Marathon','Ultra Marathons','Ultra Maratona','Ultramaratón'])
def test_existing_canonical_group_wins_over_duplicate_for_all_aliases(label):
    chosen,names=catalog.select_category(records(),'Running',label,ROOTS)
    assert chosen['id']==29 and names['en']=='Ultra Marathons'


def test_missing_english_mtb_uses_existing_portuguese_spanish_group():
    group={'pt':188,'es':10529};data=[node(188,'Mountain Biking (MTB / Off-Road)','pt',130,group),node(10529,'Mountain Bike (MTB)','es',10510,group)]
    chosen,names=catalog.select_category(data,'Cycling','MTB',{'en':36,'pt':130,'es':10510})
    assert chosen['id']==188 and names=={'en':'MTB','pt':'BTT','es':'MTB'}


def test_wrong_parent_and_ambiguous_categories_are_not_guessed():
    with pytest.raises(ValueError):catalog.select_category([node(1,'Ultra Marathons','en',0,{})],'Running','Ultra marathon',ROOTS)
    with pytest.raises(ValueError):catalog.select_category(records()+[node(99,'Ultra Marathons','en',17,{'en':99})],'Running','Ultra marathon',ROOTS)


@pytest.mark.parametrize('title',['Tróia Swimrun 2027','Lagoa SWIM-RUN 2027'])
def test_legacy_swimming_running_uses_explicit_swimrun_title(title):
    roots={'en':48,'pt':141,'es':15051};group={'en':3610,'pt':3612,'es':15483}
    data=[node(3610,'Swimrun','en',48,group),node(49,'Aquathlon','en',48,{'en':49})]
    chosen,names=catalog.select_category(data,'Duathlon','Swimming + Running',roots,event_title=title)
    assert chosen['id']==3610 and names is None


@pytest.mark.parametrize('title',['Aquathlon Algarve 2027','Swimming and Running 2027','Swimrunner 2027'])
def test_generic_swimming_running_does_not_guess_swimrun(title):
    data=[node(3610,'Swimrun','en',48,{'en':3610}),node(49,'Aquathlon','en',48,{'en':49})]
    with pytest.raises(ValueError):
        catalog.select_category(data,'Duathlon','Swimming + Running',{'en':48},event_title=title)


def test_explicit_swimrun_does_not_fall_back_to_aquathlon():
    with pytest.raises(ValueError):
        catalog.select_category([node(49,'Aquathlon','en',48,{'en':49})],
            'Duathlon','Swimming + Running',{'en':48},event_title='Tróia Swimrun 2027')


def test_swimrun_resolver_keeps_source_cells_and_existing_translations(monkeypatch):
    import _3_create_product as products
    roots={'en':48,'pt':141,'es':15051};ids={'en':3610,'pt':3612,'es':15483}
    data=[node(i,'Duathlon' if l=='en' else 'Duatlo',l,0,roots) for l,i in roots.items()]
    data.extend(node(i,'Swimrun',l,roots[l],ids) for l,i in ids.items())
    monkeypatch.setattr(products,'get_jwt_token',lambda:'jwt')
    monkeypatch.setenv('CATEGORY_ROOT_MAP_JSON',json.dumps({'Duathlon':{l+'_parent_id':i for l,i in roots.items()}}))
    get=Mock();get.json.return_value=data;monkeypatch.setattr(catalog.requests,'get',Mock(return_value=get))
    response=Mock();response.json.return_value={'trid':99439,'categories':{l:{'id':i,'lang':l,'parent':roots[l]} for l,i in ids.items()}}
    post=Mock(return_value=response);monkeypatch.setattr(catalog.requests,'post',post)
    row={'RACE NAME':'Tróia Swimrun 2027','CATEGORY':'Duathlon','SUBCATEGORY':'Swimming + Running'};before=dict(row)
    plan=catalog.resolve_categories({'wp_url':'https://example.test'},row,[(2,row)])
    assert row==before and plan['ids']=={l:[roots[l],ids[l]] for l in roots}
    assert post.call_args.kwargs['json']['names']==dict.fromkeys(roots,'Swimrun')


def test_all_variation_categories_and_comma_separated_subcategories_preserved():
    row={'CATEGORY':'Running','SUBCATEGORY':'Ultra marathon'}
    block=[(2,row),(3,{'CATEGORY':'Running','SUBCATEGORY':'Trail Run, Walking'}),(4,{'CATEGORY':'Cycling','SUBCATEGORY':'MTB'})]
    assert catalog.category_pairs(row,block)==[('Running','Ultra marathon'),('Running','Trail Run'),('Running','Walking'),('Cycling','MTB')]
    assert row['SUBCATEGORY']=='Ultra marathon'


@pytest.mark.parametrize('bad_parent',[False,True])
def test_resolver_uses_existing_ids_and_rejects_misplaced_translation(monkeypatch,bad_parent):
    import _3_create_product as products
    monkeypatch.setattr(products,'get_jwt_token',lambda:'jwt')
    monkeypatch.setenv('CATEGORY_ROOT_MAP_JSON',json.dumps({'Running':{l+'_parent_id':i for l,i in ROOTS.items()}}))
    get=Mock();get.json.return_value=records();monkeypatch.setattr(catalog.requests,'get',Mock(return_value=get))
    group={'trid':651,'roots':ROOTS,'categories':{l:{'id':i,'lang':l,'parent':0 if bad_parent and l=='pt' else ROOTS[l]} for l,i in {'en':29,'pt':247,'es':10523}.items()}}
    response=Mock();response.json.return_value=group
    post=Mock(return_value=response);monkeypatch.setattr(catalog.requests,'post',post)
    cfg={'wp_url':'https://example.test','consumer_key':'ck','consumer_secret':'cs'};row={'CATEGORY':'Running','SUBCATEGORY':'Ultra marathon'}
    if bad_parent:
        with pytest.raises(ValueError,match='родителя'):catalog.resolve_categories(cfg,row,[(2,row)])
    else:
        plan=catalog.resolve_categories(cfg,row,[(2,row)])
        assert plan['ids']=={'en':[17,29],'pt':[129,247],'es':[10508,10523]}
        assert post.call_args.kwargs['json']['source_id']==29
        assert post.call_args.kwargs['headers']['Authorization']=='Bearer jwt'


def test_category_validation_failure_is_incomplete_and_retry_reuses_ids(workflow,monkeypatch):
    w=workflow;check=Mock(side_effect=ValueError('Wrong category parent'))
    monkeypatch.setattr(tri,'verify_categories',check)
    with pytest.raises(ValueError):w.run()
    assert w.row['STATUS']=='Revised (complete)'
    saved={l:w.row['WP PRODUCT ID '+l.upper()] for l in tri.LANGUAGES}
    monkeypatch.setattr(tri,'verify_categories',Mock());w.run()
    assert w.row['STATUS']=='Published' and saved=={l:w.row['WP PRODUCT ID '+l.upper()] for l in tri.LANGUAGES}
    assert len(w.created)==1


def test_each_language_receives_its_own_category_plan(workflow):
    w=workflow;w.run()
    for context,payload in zip(w.contexts,w.payloads):
        assert payload['CATEGORY_IDS_PT']==[{'id':{'pt':1,'es':2,'en':3}[context[2]]}]


def test_roots_from_different_sports_fail_even_without_subcategory(monkeypatch):
    import _3_create_product as products
    monkeypatch.setattr(products,'get_jwt_token',lambda:'jwt')
    monkeypatch.setenv('CATEGORY_ROOT_MAP_JSON',json.dumps({'Running':{l+'_parent_id':i for l,i in ROOTS.items()}}))
    data=records();data[0]['translations']={'en':17,'pt':130,'es':10508}
    response=Mock();response.json.return_value=data;monkeypatch.setattr(catalog.requests,'get',Mock(return_value=response))
    row={'CATEGORY':'Running','SUBCATEGORY':''}
    with pytest.raises(ValueError,match='одной группе'):catalog.resolve_categories({'wp_url':'https://example.test'},row,[(2,row)])


def test_empty_deadline_preserves_previous_value_without_changing_public_status(monkeypatch):
    import _3_create_product as products
    monkeypatch.setattr(products,'_collect_category_ids',lambda row:[])
    monkeypatch.setattr(products,'_build_acf_fields_partial',lambda row:{})
    response=Mock(ok=True);put=Mock(return_value=response);monkeypatch.setattr(products.requests,'put',put)
    assert products.create_or_update_product({'RACE NAME (PT)':'Race','RF_REGISTRATION_DEADLINE':''},existing_product_id=42)==42
    payload=json.loads(put.call_args.kwargs['data'])
    assert 'miss_events' not in payload
    assert 'status' not in payload


def test_cross_country_keeps_original_input_and_supplies_missing_spanish_name():
    from category_catalog import vocabulary
    for value in ['Cross country', 'Cross-country', 'Corta-mato', 'Campo a través']:
        labels, aliases = vocabulary('Running', value)
        assert labels == {'en': 'Cross country', 'pt': 'Corta-mato', 'es': 'Campo a través'}


@pytest.mark.parametrize('scheme,force_variable',[('PT_ES_EN',True),('LEGACY',False)])
def test_trilingual_update_keeps_variable_type_without_changing_status(monkeypatch,scheme,force_variable):
    import _3_create_product as products
    monkeypatch.setattr(products,'_collect_category_ids',lambda row:[])
    monkeypatch.setattr(products,'_build_acf_fields_partial',lambda row:{})
    put=Mock(return_value=Mock(ok=True));monkeypatch.setattr(products.requests,'put',put)
    products.create_or_update_product({'RACE NAME (PT)':'Race','LANGUAGE SCHEME':scheme},existing_product_id=42)
    payload=json.loads(put.call_args.kwargs['data'])
    assert ('type' in payload)==force_variable
    if force_variable:assert payload['type']=='variable'
    assert 'status' not in payload


def test_missing_category_uses_legacy_creation_then_links_languages_and_retries(monkeypatch):
    import _3_create_product as products
    roots={'en':48,'pt':141,'es':15051};ids={'en':901,'pt':902,'es':903}
    data=[node(i,'Duathlon' if l=='en' else 'Duatlo',l,0,roots) for l,i in roots.items()]
    # Одноимённая категория другого вида спорта не должна переиспользоваться.
    data.append(node(31,'Super Sprint','en',99,{'en':31}))
    created=[];translated=[];posts=[]
    monkeypatch.setattr(products,'get_jwt_token',lambda:'jwt')
    monkeypatch.setenv('CATEGORY_ROOT_MAP_JSON',json.dumps({'Duathlon':{l+'_parent_id':i for l,i in roots.items()}}))
    def translate(name,target_lang):
        translated.append(target_lang);return name
    monkeypatch.setattr(products,'_translate_category_name_to_pt',translate)
    def create(name,parent_id,lang):
        assert (name,parent_id,lang)==('Super Sprint',48,'en')
        created.append(name);data.append(node(901,name,'en',48,{'en':901}));return 901
    monkeypatch.setattr(products,'get_category_id_by_name',create)
    def get(*args,**kwargs):
        response=Mock();response.json.return_value=list(data);return response
    monkeypatch.setattr(catalog.requests,'get',get)
    def post(*args,**kwargs):
        payload=kwargs['json'];assert payload['source_id']==901
        posts.append(payload)
        for lang,i in ids.items():
            record=node(i,'Super Sprint',lang,roots[lang],ids)
            data[:]=[c for c in data if c['id']!=i]+[record]
        response=Mock();response.json.return_value={'trid':999,'categories':{l:next(c for c in data if c['id']==i) for l,i in ids.items()}}
        return response
    monkeypatch.setattr(catalog.requests,'post',post)
    row={'CATEGORY':'Duathlon','SUBCATEGORY':'Super Sprint'};before=dict(row)
    first=catalog.resolve_categories({'wp_url':'https://example.test'},row,[(2,row)])
    second=catalog.resolve_categories({'wp_url':'https://example.test'},row,[(2,row)])
    assert first['ids']==second['ids']=={l:[roots[l],ids[l]] for l in roots}
    assert len(created)==1 and translated==['pt','es'] and len(data)==7
    assert row==before and len(posts)==2


def test_ambiguous_category_never_calls_legacy_creator(monkeypatch):
    import _3_create_product as products
    monkeypatch.setattr(products,'get_jwt_token',lambda:'jwt')
    creator=Mock();monkeypatch.setattr(products,'get_category_id_by_name',creator)
    monkeypatch.setenv('CATEGORY_ROOT_MAP_JSON',json.dumps({'Running':{l+'_parent_id':i for l,i in ROOTS.items()}}))
    response=Mock();response.json.return_value=records()+[node(999,'Ultra Marathons','en',17,{'en':999})]
    monkeypatch.setattr(catalog.requests,'get',Mock(return_value=response))
    post=Mock();monkeypatch.setattr(catalog.requests,'post',post)
    row={'CATEGORY':'Running','SUBCATEGORY':'Ultra Marathon'}
    with pytest.raises(ValueError,match='Неоднозначная'):
        catalog.resolve_categories({'wp_url':'https://example.test'},row,[(2,row)])
    creator.assert_not_called();post.assert_not_called()


def test_creation_rejects_wrong_language_or_parent_returned_by_legacy_api(monkeypatch):
    import _3_create_product as products
    monkeypatch.setattr(products,'get_jwt_token',lambda:'jwt')
    monkeypatch.setattr(products,'get_category_id_by_name',Mock(return_value=999))
    monkeypatch.setattr(products,'_translate_category_name_to_pt',lambda name,target_lang:name)
    monkeypatch.setenv('CATEGORY_ROOT_MAP_JSON',json.dumps({'Running':{l+'_parent_id':i for l,i in ROOTS.items()}}))
    before=Mock();before.json.return_value=records()
    after=Mock();after.json.return_value=records()+[node(999,'New race type','pt',129,{'pt':999})]
    monkeypatch.setattr(catalog.requests,'get',Mock(side_effect=[before,after]))
    post=Mock();monkeypatch.setattr(catalog.requests,'post',post)
    row={'CATEGORY':'Running','SUBCATEGORY':'New race type'}
    with pytest.raises(ValueError,match='не подтверждена'):
        catalog.resolve_categories({'wp_url':'https://example.test'},row,[(2,row)])
    post.assert_not_called()


def test_retry_after_source_creation_resumes_same_english_group(monkeypatch):
    import _3_create_product as products
    monkeypatch.setattr(products,'get_jwt_token',lambda:'jwt')
    creator=Mock();monkeypatch.setattr(products,'get_category_id_by_name',creator)
    monkeypatch.setattr(products,'_translate_category_name_to_pt',lambda name,target_lang:name)
    monkeypatch.setenv('CATEGORY_ROOT_MAP_JSON',json.dumps({'Running':{l+'_parent_id':i for l,i in ROOTS.items()}}))
    response=Mock();response.json.return_value=records()+[node(999,'New race type','en',17,{'en':999})]
    monkeypatch.setattr(catalog.requests,'get',Mock(return_value=response))
    result=Mock();result.json.return_value={'trid':999,'categories':{l:node(i,'New race type',l,ROOTS[l],{'en':999,'pt':1000,'es':1001}) for l,i in {'en':999,'pt':1000,'es':1001}.items()}}
    post=Mock(return_value=result);monkeypatch.setattr(catalog.requests,'post',post)
    row={'CATEGORY':'Running','SUBCATEGORY':'New race type'}
    catalog.resolve_categories({'wp_url':'https://example.test'},row,[(2,row)])
    creator.assert_not_called()
    assert post.call_args.kwargs['json']['source_id']==999
