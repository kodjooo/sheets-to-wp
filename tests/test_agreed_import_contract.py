"""Согласованный контракт: качественные переводы без новых требований к заполнению."""
from unittest.mock import Mock
import json
import pytest
import trilingual_import as tri
import _2_content_generation as generation
from joint_content import validate_joint_result
from country_profile import ES, activate_profile, reset_profile, primary_metadata

@pytest.mark.parametrize('website,regulations,pdf',[('Website','',None),('', 'Rules',None),('', '', '/tmp/rules.pdf')])
def test_one_readable_source_is_enough(website,regulations,pdf):
    assert generation.validate_source_texts('https://site.test',website,'https://rules.test',regulations,pdf)==[]
    missing=generation.source_parse_failures('https://site.test',website,'https://rules.test',regulations,pdf)
    assert len(missing)==1


def test_no_material_is_rejected_even_when_urls_exist():
    assert len(generation.validate_source_texts('https://site.test','','https://rules.test','',None))==2
    assert generation.validate_source_texts('','','','',None)


def test_unused_category_does_not_block(monkeypatch):
    monkeypatch.setenv('CATEGORY_ROOT_MAP_JSON',json.dumps({'running':{'en_parent_id':1,'pt_parent_id':2,'es_parent_id':3},'swimming':{'es_parent_id':0}}))
    tri.validate_roots({'CATEGORY':'Running'},[(2,{'CATEGORY':'Running','DISTANCE':'10 km'})])
    with pytest.raises(ValueError):
        tri.validate_roots({'CATEGORY':'Swimming'},[(2,{'CATEGORY':'Swimming','DISTANCE':'1 km'})])


def test_bad_spanish_city_does_not_create_fake_province():
    token=activate_profile(ES)
    try:assert primary_metadata({'LOCATION (CITY)':'RF unknown municipality'})==[{'key':'_rf_location_country','value':'es'}]
    finally:reset_profile(token)


def test_empty_update_does_not_clear_existing_acf(monkeypatch):
    import _3_create_product as products
    send=Mock(return_value=Mock())
    monkeypatch.setattr(products,'send_acf_data',send);monkeypatch.setattr(products,'get_jwt_token',lambda:'test')
    tri.write_content(10,{'SUMMARY (PT)':'','ORG INFO (PT)':'','BENEFITS (PT)':'','FAQ (PT)':''})
    fields=send.call_args.args[1]['fields']
    assert all(key not in fields for key in ['event_short_description','organizer_description','race_benefits','event_faq_items','event_faq_headline'])


def test_existing_content_is_returned_to_the_right_sheet_columns(monkeypatch):
    row={'WP PRODUCT ID '+lang.upper():i+1 for i,lang in enumerate(tri.LANGUAGES)}
    generated={key+suffix:'' for suffix in ('','_pt','_es') for key in ('summary','org_info','benefits','faq','cancellation')}
    products={lang:{'meta_data':[{'key':k,'value':v} for k,v in {'event_short_description':'Summary '+lang,'organizer_description':'Info '+lang,'race_benefits':'Benefit '+lang,'event_faq_items':'1','event_faq_items_0_item_title':'Question '+lang,'event_faq_items_0_item_description':'Answer '+lang}.items()]} for lang in tri.LANGUAGES}
    monkeypatch.setattr(tri,'read_imported_products',lambda cfg,ids:products)
    updates={};tri.retain_existing_content({},row,updates,generated)
    for lang in tri.LANGUAGES:
        assert updates[tri.column('summary',lang)]=='Summary '+lang
        assert updates[tri.column('benefits',lang)]=='Benefit '+lang
        assert updates[tri.column('faq',lang)]=='Q: Question '+lang+'\nA: Answer '+lang
    assert row['_RF_IMPORT_WARNINGS']


def test_new_generated_text_still_updates_existing_text(monkeypatch):
    products={lang:{'meta_data':[{'key':'event_short_description','value':'Old'}]} for lang in tri.LANGUAGES}
    monkeypatch.setattr(tri,'read_imported_products',lambda cfg,ids:products)
    row={'WP PRODUCT ID '+lang.upper():i+1 for i,lang in enumerate(tri.LANGUAGES)}
    generated={key+suffix:'New' for suffix in ('','_pt','_es') for key in ('summary','org_info','benefits','faq','cancellation')}
    updates={tri.column('summary',lang):'New' for lang in tri.LANGUAGES}
    tri.retain_existing_content({},row,updates,generated)
    assert all(updates[tri.column('summary',lang)]=='New' for lang in tri.LANGUAGES)


def test_retained_faq_is_not_reserialized_into_wordpress(monkeypatch):
    import _3_create_product as products
    data={'FAQ (PT)':'Q: Old question\nA: Line one\nLine two', '_RF_PRESERVED_ACF_FIELDS':['event_faq_headline','event_faq_items']}
    fields=products._build_acf_fields_partial(data)
    assert 'event_faq_items' not in fields and 'event_faq_headline' not in fields


def test_geocoding_outage_does_not_move_existing_map_to_new_city():
    import _3_create_product as products
    fields=products._build_acf_fields_partial({'LOCATION (CITY)':'Unverified new place','_RF_PRESERVE_LOCATION':True})
    assert all(k not in fields for k in ['event_location_text','event_latitude','event_longitude'])


def test_translation_count_error_has_an_english_note():
    from import_notes import english_note_detail
    assert english_note_detail('В benefits трёх языков различается количество пунктов')=='Benefit item counts differ across PT/EN/ES'
