"""Проверки границы старых строк, возобновления и независимости страны от языка."""
from types import SimpleNamespace
from unittest.mock import Mock
import json
import pytest
import main as m
import trilingual_import as tri
from country_profile import PT, ES, CountryProfile, activate_profile, reset_profile, active_profile, primary_metadata


@pytest.mark.parametrize('lang', tri.LANGUAGES)
def test_existing_product_is_never_automatically_expanded(monkeypatch, lang):
    monkeypatch.setenv('NEW_EVENT_LANGUAGES', 'pt,es,en')
    assert tri.language_scheme({'WP PRODUCT ID ' + lang.upper(): '19'}) == 'LEGACY'


def test_existing_link_without_ids_is_legacy(monkeypatch):
    monkeypatch.setenv('NEW_EVENT_LANGUAGES', 'pt,es,en')
    assert tri.language_scheme({'LINK RACEFINDER': 'https://example.test/event/race'}) == 'LEGACY'


def test_new_defaults_and_partial_resume_keep_three_languages(monkeypatch):
    monkeypatch.delenv('NEW_EVENT_LANGUAGES', raising=False)
    assert tri.language_scheme({}) == tri.SCHEME
    monkeypatch.setenv('NEW_EVENT_LANGUAGES', 'legacy')
    assert tri.language_scheme({'LANGUAGE SCHEME': tri.SCHEME, 'WP PRODUCT ID PT': 123}) == tri.SCHEME
    with pytest.raises(ValueError):tri.language_scheme({'LANGUAGE SCHEME': 'surprise'})


def test_portuguese_event_in_spanish_stays_portuguese():
    profile = CountryProfile('pt', 'portugal', 'es')
    token = activate_profile(profile)
    try:
        assert primary_metadata({'RF_MUNICIPALITY_NAME': 'Lisboa'}) == [{'key':'_rf_location_municipality_name','value':'Lisboa'}]
        assert profile.column('WP PRODUCT ID PT') == 'WP PRODUCT ID ES'
    finally:reset_profile(token)

@pytest.fixture
def workflow(monkeypatch):
    from contextlib import nullcontext
    import sheet_event
    monkeypatch.setattr(sheet_event, 'event_sheet', lambda *a, **k: nullcontext())
    monkeypatch.setattr(tri, 'preflight_dictionary', lambda *args: None)
    native_result={'summary':'English summary','org_info':'English info','benefits':'Water','faq':'Q: Time?\nA: Morning.',
        'summary_pt':'Native summary','org_info_pt':'Native info','benefits_pt':'Agua','faq_pt':'Q: Time?\nA: Morning.',
        'title':'English race','title_pt':'Corrida','title_es':'Carrera',
        'summary_es':'Resumen español','org_info_es':'Información española','benefits_es':'Agua','faq_es':'Q: Time?\nA: Morning.',
        'cancellation_source':'Confirmed cancellation terms','cancellation_es':'Condiciones','cancellation':'Terms EN','cancellation_pt':'Terms native','organizer_name':'Organizer','organizer_email':'contact@example.test'}
    row={'ID':'TEST-TRI','STATUS':'Revised (complete)','COUNTRY':'Portugal','RACE NAME (PT)':'Corrida',
         'RACE NAME (ES)':'Carrera','CATEGORY':'Running','LOCATION':'38.72, -9.14','LOCATION (CITY)':'Lisboa',
         'WEBSITE':'https://example.test/race','REGULATIONS':'','EVENT START DATE':'20/06/2027',
         'EVENT END DATE':'20/06/2027','DISTANCE':'5 km','PRICE':'12'}
    child={'DISTANCE':'10 km','PRICE':'20','STATUS':''}
    for lang in tri.LANGUAGES:
        for key in ('title', *tri.FIELDS):row.setdefault(tri.column(key,lang),'')
        row['WP PRODUCT ID '+lang.upper()]='';row['WP VARIATION ID '+lang.upper()]=''
    row.update({'LANGUAGE SCHEME':'','NOTE':''})
    headers={key:i+1 for i,key in enumerate(row)}
    saved={2:row,3:child};writes=[];created=[];targets={};contexts=[];payloads=[]
    def write(index,updates,columns):saved[index].update(updates);writes.append((index,dict(updates)))
    def create(data,existing_product_id=None,on_created=None):
        profile=active_profile();contexts.append((profile.code,profile.country,profile.language));payloads.append(dict(data))
        if existing_product_id:return int(existing_product_id)
        pid=100+len(created);created.append(pid)
        if on_created:on_created(pid)
        return pid
    def ensure(cfg,origin,lang,existing=None):
        key=(origin,lang)
        targets.setdefault(key,200+len(targets))
        assert not existing or int(existing)==targets[key]
        return targets[key]
    monkeypatch.setenv('CATEGORY_ROOT_MAP_JSON',json.dumps({'Running':{'pt_parent_id':1,'es_parent_id':2,'en_parent_id':3}, 'Cycling':{'pt_parent_id':4,'es_parent_id':5,'en_parent_id':6}}))
    monkeypatch.setenv('ENABLE_SPAIN','true');monkeypatch.setenv('SPAIN_WP_HOST','example.test')
    monkeypatch.setattr(m,'SKIP_AI',False);monkeypatch.setattr(m,'SKIP_IMAGE',True)
    monkeypatch.setattr(m,'_batch_update_cells',write)
    monkeypatch.setattr(m,'extract_text_from_url',Mock(return_value=('Verified source text',None)))
    monkeypatch.setattr(m,'validate_source_texts',Mock(return_value=[]))
    monkeypatch.setattr(m,'translate_title_to_en',Mock(side_effect=AssertionError('Separate title translation must not run')))
    monkeypatch.setattr(m,'call_openai_assistant',Mock(return_value=dict(native_result)))
    monkeypatch.setattr(m,'call_second_openai_assistant',Mock(return_value=native_result))
    monkeypatch.setattr(m,'get_coordinates_with_city_fallback',Mock(return_value=(38.72,-9.14)))
    monkeypatch.setattr(m,'resolve_municipality',lambda value:'Lisboa')
    monkeypatch.setattr(m,'_build_pt_category_ids_from_en',lambda row:[{'id':1}])
    monkeypatch.setattr(m,'create_product_pt_primary',create)
    monkeypatch.setattr(m,'assign_attributes_to_product',Mock())
    monkeypatch.setattr(m,'sync_variations_by_ids',Mock(side_effect=lambda pid,entries,lang=None:{e['row_index']:pid*10+i for i,e in enumerate(entries)}))
    monkeypatch.setattr(m,'reapply_price_schedules',Mock())
    monkeypatch.setattr(tri,'write_content',Mock())
    monkeypatch.setattr(tri,'link_variations',Mock())
    monkeypatch.setattr(tri,'auth_token',Mock(return_value='test-jwt'))
    monkeypatch.setattr(tri,'attribute_id',lambda name: {'Distance':1,'Team':2,'Running':3}.get(name,4))
    monkeypatch.setattr(tri,'ensure_terms',lambda cfg,specs,ids:{(name,value):{lang:{'id':1,'name':labels[lang]} for lang in tri.LANGUAGES} for name,value,labels in specs})
    monkeypatch.setattr(tri,'verify_publication',Mock())
    monkeypatch.setattr(tri,'finalize_prices',Mock())
    monkeypatch.setattr(tri,'read_imported_products',Mock(return_value={lang:{'permalink':'https://example.test/event/test'} for lang in tri.LANGUAGES}))
    monkeypatch.setattr(tri,'apply_options',Mock())
    monkeypatch.setattr(tri,'resolve_categories',Mock(return_value={'ids':{'pt':[1],'es':[2],'en':[3]},'groups':[]}))
    monkeypatch.setattr(tri,'verify_categories',Mock())
    monkeypatch.setattr(tri,'ensure_translation',Mock(side_effect=ensure))
    response=Mock();response.json.return_value={'permalink':'https://example.test/event/test'}
    monkeypatch.setattr(tri.requests,'get',Mock(return_value=response))
    def run(profile=PT):
        token=activate_profile(profile)
        try:tri.process_trilingual(m,2,dict(row),[(3,dict(child))],headers)
        finally:reset_profile(token)
    return SimpleNamespace(row=row,child=child,headers=headers,run=run,created=created,targets=targets,writes=writes,contexts=contexts,payloads=payloads,create=create)


@pytest.mark.parametrize('profile', [PT,ES])
def test_three_languages_share_country_prices_and_stable_ids(workflow,profile):
    w=workflow
    if profile==ES:w.row.update({'COUNTRY':'Spain','LOCATION (CITY)':'Badalona, Barcelona'})
    w.run(profile)
    first={key:value for key,value in w.row.items() if ' ID ' in key}
    assert w.row['STATUS']=='Published' and w.row['LANGUAGE SCHEME']==tri.SCHEME
    assert len(w.created)==1 and len(w.targets)==2
    assert {context[1] for context in w.contexts}=={profile.country}
    assert {context[2] for context in w.contexts}==set(tri.LANGUAGES)
    assert all(w.row['WP PRODUCT ID '+lang.upper()] for lang in tri.LANGUAGES)
    assert all(w.child['WP VARIATION ID '+lang.upper()] for lang in tri.LANGUAGES)
    for call in m.sync_variations_by_ids.call_args_list:
        assert [entry['regular_price'] for entry in call.args[1]]==['12','20']
    w.row['STATUS']='Revised (complete)';w.run(profile)
    assert first=={key:value for key,value in w.row.items() if ' ID ' in key}
    assert len(w.created)==1
    assert m.call_openai_assistant.call_count==2 and m.call_second_openai_assistant.call_count==2
    assert active_profile()==PT


def test_missing_third_language_does_not_checkpoint_partial_pair(workflow,monkeypatch):
    w=workflow
    good=dict(m.call_second_openai_assistant.return_value)
    m.call_second_openai_assistant.return_value['org_info_es']=''
    with pytest.raises(ValueError):w.run()
    assert w.row['STATUS']=='Revised (complete)'
    assert not w.created
    m.call_second_openai_assistant.return_value=good
    w.run()
    assert m.call_openai_assistant.call_count==2
    m.translate_title_to_en.assert_not_called()
    assert w.row['STATUS']=='Published'


def test_wp_failure_after_primary_creation_reuses_id_and_regenerates_text(workflow,monkeypatch):
    w=workflow
    def fail_after_create(*args,**kwargs):
        w.create(*args,**kwargs)
        raise RuntimeError('Lost response after create')
    monkeypatch.setattr(m,'create_product_pt_primary',fail_after_create)
    with pytest.raises(RuntimeError):w.run()
    assert w.row['WP PRODUCT ID PT']==100 and w.row['STATUS']=='Revised (complete)'
    monkeypatch.setattr(m,'create_product_pt_primary',w.create);w.run()
    assert len(w.created)==1 and w.row['STATUS']=='Published'
    assert m.call_openai_assistant.call_count==2 and m.call_second_openai_assistant.call_count==2


def test_missing_headers_stop_before_generation_or_writes(workflow):
    del workflow.headers['LANGUAGE SCHEME']
    with pytest.raises(ValueError,match='LANGUAGE SCHEME'):workflow.run()
    assert not workflow.writes
    m.call_openai_assistant.assert_not_called()


def test_revised_input_change_regenerates_text_and_keeps_ids(workflow):
    w=workflow;w.run();w.row['PRICE']='15';w.row['STATUS']='Revised (complete)';w.run()
    assert m.call_openai_assistant.call_count==2
    assert m.call_second_openai_assistant.call_count==2
    assert len(w.created)==1


def test_blank_or_wrong_shape_translation_is_rejected():
    source={key:'Value' for key in ('title',*tri.FIELDS)}
    with pytest.raises(ValueError):tri.validate_translation({**source,'summary':''},source)
    with pytest.raises(ValueError):tri.validate_translation({**source,'benefits':[]},source)


def test_only_language_scheme_is_required_as_processing_metadata(workflow):
    w=workflow;w.run()
    forbidden={'LANGUAGE STATE','INPUT FINGERPRINT','CONTENT FINGERPRINT','THIRD LANGUAGE FINGERPRINT','ATTRIBUTE TRANSLATIONS'}
    assert not forbidden.intersection(tri.schema_columns())
    assert all(not forbidden.intersection(updates) for _,updates in w.writes)


def test_sheet_preparation_protects_old_rows_and_does_not_rebaseline_new_rows():
    from prepare_trilingual_sheet import preparation
    values=[['ID','STATUS'],['old-no-wp-id','Revised (complete)'],['variant','']]
    headers,updates,count=preparation(values)
    assert count==1 and updates[1]['values']==[['LEGACY'],['']]
    # Повторная подготовка колонок не переводит новые строки в старый режим.
    _,again,count=preparation([headers,['fresh','Revised (complete)']])
    assert count==0 and len(again)==1


def test_main_dispatches_new_event_and_skips_published_repeat(workflow,monkeypatch):
    w=workflow
    monkeypatch.setenv('NEW_EVENT_LANGUAGES','pt,es,en')
    monkeypatch.setattr(m,'log_network_diagnostics',lambda:None)
    monkeypatch.setattr(m,'load_all_rows',lambda:([(2,dict(w.row)),(3,dict(w.child))],w.headers))
    m.run_automation()
    assert w.row['STATUS']=='Published' and len(w.created)==1
    m.run_automation()
    assert m.call_openai_assistant.call_count==1 and m.call_second_openai_assistant.call_count==1


def test_acf_failure_is_not_reported_as_published_and_retry_keeps_id(workflow,monkeypatch):
    w=workflow
    monkeypatch.setattr(tri,'write_content',Mock(side_effect=RuntimeError('ACF failed')))
    with pytest.raises(RuntimeError):w.run()
    assert w.row['STATUS']=='Revised (complete)' and len(w.created)==1
    monkeypatch.setattr(tri,'write_content',Mock());w.run()
    assert w.row['STATUS']=='Published' and len(w.created)==1
    assert m.call_openai_assistant.call_count==2


def test_translated_faq_must_preserve_machine_readable_question_answer_pairs():
    source={'title':'Race','summary':'Summary','org_info':'Info','benefits':'Water','faq':'Q: Where?\nA: Here.'}
    with pytest.raises(ValueError,match='FAQ'):tri.validate_translation({**source,'faq':'P: Onde?\nR: Aqui.'},source)


def test_retry_requires_fresh_source_and_keeps_saved_ids(workflow,monkeypatch):
    w=workflow
    monkeypatch.setattr(tri,'write_content',Mock(side_effect=ValueError('Temporary WP failure')))
    with pytest.raises(ValueError):w.run()
    pid=w.row['WP PRODUCT ID PT']
    monkeypatch.setattr(tri,'write_content',Mock())
    monkeypatch.setattr(m,'extract_text_from_url',Mock(side_effect=RuntimeError('Source unavailable')))
    with pytest.raises(RuntimeError,match='Source unavailable'):w.run()
    assert w.row['STATUS']=='Revised (complete)' and w.row['WP PRODUCT ID PT']==pid
    assert len(w.created)==1 and m.call_openai_assistant.call_count==1


def test_preview_requires_trilingual_columns_before_promising_readiness(workflow,monkeypatch):
    from preview_country_import import preview
    w=workflow;monkeypatch.setenv('NEW_EVENT_LANGUAGES','pt,es,en')
    result=preview([w.row],w.headers,'https://example.test')[0]
    assert result['ready'] and set(result['languages'])==set(tri.LANGUAGES)
    del w.headers['LANGUAGE SCHEME']
    result=preview([w.row],w.headers,'https://example.test')[0]
    assert not result['ready'] and 'LANGUAGE SCHEME' in result['error']


def test_variation_categories_are_preserved_for_each_language(workflow):
    w=workflow;w.child.update(CATEGORY='Cycling',SUBCATEGORY='MTB');w.run()
    assert len(w.payloads)==3
    assert all(('Cycling','MTB') in data['extra_categories'] for data in w.payloads)


def test_variations_are_linked_in_same_event_after_sync(workflow):
    w=workflow;w.run()
    calls=tri.link_variations.call_args_list
    assert len(calls)==4
    for call in calls:
        assert call.args[1] in (1000,1001)
        assert call.args[3] in ('en','es')
        assert call.args[1] % 10 == call.args[2] % 10


def test_variation_link_failure_stays_incomplete_and_resumes_before_parent_save(workflow,monkeypatch):
    w=workflow
    monkeypatch.setattr(tri,'link_variations',Mock(side_effect=RuntimeError('Variation link failed')))
    with pytest.raises(RuntimeError):w.run()
    assert w.row['STATUS']=='Revised (complete)'
    assert all(w.row['WP PRODUCT ID '+lang.upper()] for lang in tri.LANGUAGES)
    linked=Mock();monkeypatch.setattr(tri,'link_variations',linked);w.run()
    assert w.row['STATUS']=='Published' and len(w.created)==1
    assert linked.call_args_list[0].kwargs=={'allow_missing':True}
    assert m.call_openai_assistant.call_count==2


def test_unavailable_cover_reports_clear_error_before_product_creation(workflow, monkeypatch):
    monkeypatch.setattr(m, 'SKIP_IMAGE', False)
    monkeypatch.setattr(m, 'generate_image', Mock(return_value=None))
    m.call_second_openai_assistant.return_value['image_prompt'] = 'Race cover'
    with pytest.raises(ValueError, match='обложку'):
        workflow.run()
    assert not workflow.created
    assert 'Cover generation failed' in workflow.row['NOTE']


def test_readback_failure_keeps_row_retryable_with_saved_ids(workflow,monkeypatch):
    w=workflow
    monkeypatch.setattr(tri,'read_imported_products',Mock(side_effect=ValueError('Wrong product ID')))
    with pytest.raises(ValueError,match='Wrong product ID'):w.run()
    assert w.row['STATUS']=='Revised (complete)'
    assert w.row['WP PRODUCT ID PT'] and w.row['WP PRODUCT ID ES'] and w.row['WP PRODUCT ID EN']
    monkeypatch.setattr(tri,'read_imported_products',Mock(return_value={lang:{'permalink':'https://example.test/event/race'} for lang in tri.LANGUAGES}))
    w.run()
    assert w.row['STATUS']=='Published' and len(w.created)==1
    assert m.call_openai_assistant.call_count==2


def test_joint_generation_uses_only_existing_two_steps_for_both_countries(workflow):
    w=workflow;w.run()
    m.call_openai_assistant.assert_called_once()
    assert m.call_openai_assistant.call_args.kwargs['trilingual'] is True
    m.call_second_openai_assistant.assert_called_once()
    assert m.call_second_openai_assistant.call_args.kwargs['trilingual'] is True
    m.translate_title_to_en.assert_not_called()
    assert all(w.row[tri.column(key,lang)] for lang in tri.LANGUAGES for key in ('title','summary','org_info'))


@pytest.mark.parametrize('title,is_test',[('TEST Antonio Marathon Alcarria 2026',True),('TEST TRIATHLON 2026',True),('Testing Marathon 2026',False)])
def test_joint_titles_preserve_test_marker_without_separate_translation(workflow,title,is_test):
    w=workflow;w.row['RACE NAME (PT)']=title;w.run()
    assert w.row['RACE NAME (PT)']==('TEST Corrida' if is_test else 'Corrida')
    assert w.row['RACE NAME'].startswith('TEST ')==is_test
    assert w.row['RACE NAME (ES)'].startswith('TEST ')==is_test
    assert title in m.call_openai_assistant.call_args.args[0]
    m.translate_title_to_en.assert_not_called()


def test_targeted_run_does_not_touch_other_revised_events(workflow,monkeypatch):
    w=workflow;other=dict(w.row,ID='UNRELATED')
    monkeypatch.setenv('NEW_EVENT_LANGUAGES','pt,es,en')
    monkeypatch.setattr(m,'log_network_diagnostics',lambda:None)
    monkeypatch.setattr(m,'load_all_rows',lambda:([(2,dict(w.row)),(3,dict(w.child)),(4,other)],w.headers))
    m.run_automation(event_id=w.row['ID'])
    assert w.row['STATUS']=='Published' and len(w.created)==1
    assert other['STATUS']=='Revised (complete)'
    assert all(index in (2,3) for index,_ in w.writes)
    assert m.call_openai_assistant.call_count==1


@pytest.mark.parametrize('duplicate',[False,True])
def test_targeted_run_rejects_missing_or_ambiguous_id_before_writes(workflow,monkeypatch,duplicate):
    w=workflow;items=[(2,dict(w.row))]
    if duplicate:items.append((4,dict(w.row)))
    monkeypatch.setattr(m,'log_network_diagnostics',lambda:None)
    monkeypatch.setattr(m,'load_all_rows',lambda:(items,w.headers))
    with pytest.raises(ValueError,match='ровно одну строку'):
        m.run_automation(event_id=w.row['ID'] if duplicate else 'MISSING')
    assert not w.writes and not w.created
    m.call_openai_assistant.assert_not_called()


def test_targeted_run_rejects_blank_id_instead_of_running_entire_queue(workflow,monkeypatch):
    w=workflow
    monkeypatch.setattr(m,'log_network_diagnostics',lambda:None)
    monkeypatch.setattr(m,'load_all_rows',lambda:([(2,dict(w.row))],w.headers))
    with pytest.raises(ValueError,match='непустой ID'):m.run_automation(event_id=' ')
    assert not w.writes and not w.created


@pytest.mark.parametrize('profile', [PT, ES])
def test_historic_title_input_returns_all_three_generated_titles(workflow, profile):
    w = workflow
    w.row.update({'RACE NAME (PT)': 'Original supplied race', 'RACE NAME (ES)': '', 'RACE NAME': ''})
    if profile == ES:
        w.row.update({'COUNTRY': 'Spain', 'LOCATION (CITY)': 'Badalona, Barcelona'})
    w.run(profile)
    assert 'Original supplied race' in m.call_openai_assistant.call_args.args[0]
    assert w.row['RACE NAME (PT)'] == 'Corrida'
    assert w.row['RACE NAME (ES)'] == 'Carrera'
    assert w.row['RACE NAME'] == 'English race'
    ids = {k: v for k, v in w.row.items() if ' ID ' in k}
    w.row['STATUS'] = 'Revised (complete)'
    w.run(profile)
    assert ids == {k: v for k, v in w.row.items() if ' ID ' in k}
    assert len(w.created) == 1


@pytest.mark.parametrize('row,expected', [
    ({'RACE NAME (PT)': ' PT input ', 'RACE NAME (ES)': 'ES output'}, 'PT input'),
    ({'RACE NAME (PT)': '', 'RACE NAME (ES)': 'ES input'}, 'ES input'),
    ({'RACE NAME': 'EN input'}, 'EN input'),
])
def test_source_title_compatible_fallbacks(row, expected):
    assert tri.source_title(row) == expected


def test_empty_title_fails_before_creation(workflow):
    w = workflow
    w.row.update({k: '' for k in ('RACE NAME', 'RACE NAME (PT)', 'RACE NAME (ES)')})
    with pytest.raises(ValueError, match='RACE NAME'):
        w.run()
    assert not w.created
    m.call_openai_assistant.assert_not_called()


def test_identical_source_variations_keep_both_row_mappings_and_ids(workflow):
    import main as m
    w=workflow;w.child.update(DISTANCE=w.row['DISTANCE'],PRICE=w.row['PRICE'])
    w.run()
    assert w.row['STATUS']=='Published'
    for call in m.sync_variations_by_ids.call_args_list:
        assert [entry['row_index'] for entry in call.args[1]]==[2,3]
    ids={k:v for k,v in w.row.items() if ' ID ' in k}
    w.run()
    assert ids=={k:v for k,v in w.row.items() if ' ID ' in k}
    assert len(w.created)==1


def test_blank_summary_passes_full_workflow_without_dropping_language_guards(workflow,monkeypatch):
    import main as m
    from copy import deepcopy
    w=workflow;result=deepcopy(m.call_openai_assistant.return_value)
    for suffix in ('','_pt','_es'):result['summary'+suffix]=''
    monkeypatch.setattr(m,'call_openai_assistant',Mock(return_value=result))
    monkeypatch.setattr(m,'call_second_openai_assistant',Mock(return_value=result))
    w.run()
    assert w.row['STATUS']=='Published'
    assert all(w.row[tri.column('summary',lang)]=='' for lang in tri.LANGUAGES)

@pytest.mark.parametrize('profile', [PT, ES])
def test_distance_is_last_after_custom_attributes_in_all_languages(workflow, profile):
    w = workflow
    if profile == ES:
        w.row.update({'COUNTRY': 'Spain', 'LOCATION (CITY)': 'Badalona, Barcelona'})
    for row in (w.row, w.child):
        row.update({'TEAM': 'Pairs', 'ATTRIBUTE': 'Running', 'VALUE': 'Trail Run'})
    w.run(profile)
    for call in m.sync_variations_by_ids.call_args_list:
        for entry in call.args[1]:
            assert [a['name'] for a in entry['attributes']] == ['Team', 'Running', 'Distance']
    first = {key: value for key, value in w.row.items() if ' ID ' in key}
    w.row['STATUS'] = 'Revised (complete)'
    w.run(profile)
    assert first == {key: value for key, value in w.row.items() if ' ID ' in key}


def test_dictionary_preflight_is_read_only_and_scoped(monkeypatch):
    import importlib
    module = importlib.import_module('_5_taxonomy_and_attributes')
    monkeypatch.setattr(module, '_list_all_attributes', lambda: [{'name':'Running','id':5}])
    monkeypatch.setattr(tri, 'auth_token', lambda cfg: 'test-token')
    posted=[]
    class Response:
        status_code=200
        def json(self):return {'verified':True}
    monkeypatch.setattr(tri.requests,'post',lambda url,**kwargs: posted.append(kwargs['json']) or Response())
    tri.preflight_dictionary({'wp_url':'https://example.test'}, [(2,{'ATTRIBUTE':'Running','VALUE':'Trail Run'})])
    assert posted==[{'items':[{'attribute_id':5,'labels':{'en':'Trail Run','pt':'Trail Run','es':'Carrera de montaña'}}],'verify_only':True}]


def test_dictionary_failure_stops_before_generation_and_wp_creation(workflow, monkeypatch):
    failure = Mock(side_effect=ValueError('Изменена используемая языковая группа'))
    monkeypatch.setattr(tri, 'preflight_dictionary', failure)
    with pytest.raises(ValueError, match='языковая группа'):
        workflow.run()
    m.call_openai_assistant.assert_not_called()
    tri.resolve_categories.assert_not_called()
    assert not workflow.created
    assert workflow.row['STATUS'] == 'Revised (complete)'


def test_no_value_time_is_absent_from_all_languages_without_editing_input(workflow):
    workflow.row['RACE START TIME'] = 'NO VALUE'
    workflow.child['RACE START TIME'] = 'no value'
    workflow.run()
    assert workflow.row['RACE START TIME'] == 'NO VALUE'
    assert workflow.child['RACE START TIME'] == 'no value'
    assert m.sync_variations_by_ids.call_count == 3
    for call in m.sync_variations_by_ids.call_args_list:
        assert all(a['name'] != 'Race Start Time' for entry in call.args[1] for a in entry['attributes'])


def test_incomplete_first_reply_retries_before_creating_cards(workflow):
    good=dict(m.call_openai_assistant.return_value)
    bad=dict(good,cancellation_es='')
    m.call_openai_assistant.side_effect=[bad,good]
    workflow.run()
    assert m.call_openai_assistant.call_count==2
    assert m.call_second_openai_assistant.call_count==1
    assert len(workflow.created)==1 and workflow.row['STATUS']=='Published'


def test_first_reply_retry_limit_keeps_language_guard(workflow,monkeypatch):
    monkeypatch.setattr(m,'PT_RETRY_ATTEMPTS',1)
    m.call_openai_assistant.return_value=dict(m.call_openai_assistant.return_value,cancellation_es='')
    with pytest.raises(ValueError,match='cancellation'):
        workflow.run()
    assert m.call_openai_assistant.call_count==2
    m.call_second_openai_assistant.assert_not_called()
    assert not workflow.created and workflow.row['STATUS']=='Revised (complete)'
    assert 'Content is missing in one or more languages: cancellation' in workflow.row['NOTE']


def test_missing_policy_placeholder_completes_without_requiring_policy_translation(workflow):
    result=dict(m.call_openai_assistant.return_value,cancellation_source=None,cancellation='No cancellation or refund policy is specified in the available information.',cancellation_pt='',cancellation_es='')
    m.call_openai_assistant.return_value=result
    m.call_second_openai_assistant.return_value=dict(result,cancellation='')
    workflow.run()
    assert workflow.row['STATUS']=='Published'
    assert m.call_openai_assistant.call_count==1
    assert all(m.call_second_openai_assistant.call_args.args[0]['cancellation'+s]=='' for s in ('','_pt','_es'))


def test_geocoder_outage_keeps_draft_creation_optional(workflow,monkeypatch):
    monkeypatch.setattr(m,'get_coordinates_with_city_fallback',Mock(return_value=(None,None)))
    workflow.run()
    assert workflow.row['STATUS']=='Published'
    assert 'could not be geocoded' in workflow.row['NOTE']
    assert len(workflow.created)==1
    assert all(not p['_RF_CLEAR_COORDINATES'] for p in workflow.payloads)


def test_policy_repair_keeps_generated_content(workflow,monkeypatch):
    w=workflow;good=dict(m.call_openai_assistant.return_value);broken=dict(good,cancellation_es='')
    repair={k:good[k] for k in ('cancellation_source','cancellation','cancellation_pt','cancellation_es')}
    m.call_openai_assistant.side_effect=[broken,repair]
    m.call_second_openai_assistant.side_effect=lambda result,**kwargs:dict(result)
    w.run()
    assert m.call_openai_assistant.call_count==2
    assert m.call_openai_assistant.call_args_list[1].kwargs['repair_policy'] is True
    assert w.row['SUMMARY (ES)']==good['summary_es']


def test_preview_accepts_historic_title_column_for_spain(workflow,monkeypatch):
    from preview_country_import import preview
    monkeypatch.setenv('NEW_EVENT_LANGUAGES','pt,es,en')
    workflow.row.update(COUNTRY='Spain',**{'RACE NAME (ES)':'','LOCATION (CITY)':'Unlisted QA municipality'})
    result=preview([workflow.row],workflow.headers,'https://example.test')[0]
    assert result['ready'] and result['title']==workflow.row['RACE NAME (PT)']


def test_two_pdf_sources_keep_their_own_content(workflow,monkeypatch,tmp_path):
    from types import SimpleNamespace
    path=tmp_path/'shared.pdf';uploaded=[]
    def extract(url):
        path.write_bytes(b'%PDF website' if 'example.test/race' in url else b'%PDF regulations')
        return '',str(path)
    def upload(file,purpose):
        uploaded.append(file[1] if isinstance(file,tuple) else file.read())
        return SimpleNamespace(id='file-'+str(len(uploaded)))
    workflow.row['REGULATIONS']='https://example.test/rules.pdf'
    monkeypatch.setattr(m,'extract_text_from_url',extract)
    monkeypatch.setattr(m.openai,'files',SimpleNamespace(create=upload))
    workflow.run()
    assert uploaded==[b'%PDF website',b'%PDF regulations']
