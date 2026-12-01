import hashlib
from pathlib import Path
from copy import deepcopy
import pytest
from joint_content import content_prompt, validate_joint_result, PROMPT_MARKER
from country_profile import PT, ES, activate_profile, reset_profile


def sample():
    result = {'cancellation_source':None}
    for suffix in ('','_pt','_es'):
        for key,value in {'title':'Race','summary':'Summary','org_info':'Info','benefits':['Water'],'faq':'Q: Where?\nA: Here.','cancellation':''}.items():
            result[key+suffix] = value
    return result


def test_observed_no_policy_placeholder_is_empty_and_does_not_mutate_input():
    payload=sample();payload['cancellation']='No cancellation or refund policy is specified in the available information.'
    result=validate_joint_result(payload)
    assert all(result['cancellation'+suffix]=='' for suffix in ('','_pt','_es'))
    assert payload['cancellation'].startswith('No cancellation')


def test_real_policy_is_not_dropped_as_absent_placeholder():
    payload=sample();payload['cancellation_source']='No refunds are available after registration.';payload['cancellation']='No refunds are available after registration.'
    with pytest.raises(ValueError,match='cancellation'):
        validate_joint_result(payload)
    from joint_content import normalize_cancellation_absence
    text='No cancellation or refund policy is specified in the available information. Contact the organizer before 20 May.'
    assert normalize_cancellation_absence({'cancellation':text})['cancellation']==text


def test_joint_result_requires_third_language_and_faq_parity():
    good = sample();assert validate_joint_result(good)['benefits_es']=='Water'
    bad = deepcopy(good);del bad['summary_es']
    with pytest.raises(ValueError,match='summary_es'):validate_joint_result(bad)
    bad=deepcopy(good);bad['faq_es']=''
    with pytest.raises(ValueError):validate_joint_result(bad)
    bad=deepcopy(good);bad['faq_es']='P: Dónde?\nR: Aquí.'
    with pytest.raises(ValueError,match='FAQ'):validate_joint_result(bad)


@pytest.mark.parametrize('country', [PT,ES])
def test_joint_prompt_keeps_portuguese_and_spanish_roles_independent_of_country(country):
    prompt=(Path(__file__).resolve().parents[1]/'run/prompts/assistant_system.txt').read_text()
    token=activate_profile(country)
    try:
        joint=content_prompt(prompt,True)
        assert '_pt — европейский португальский; _es — испанский' in joint
        assert 'title_es' in joint and 'summary_es' in joint
        assert 'должны быть на ИСПАНСКОМ' not in joint
    finally:
        reset_profile(token)


def test_original_prompts_are_retained_verbatim_and_legacy_does_not_see_extension():
    root=Path(__file__).resolve().parents[1]/'run/prompts'
    expected={'assistant_system.txt': '12282d0edebcc47ffe51cf8762d995d25225545fee7f1efa536de4e2e3e729c3', 'second_system.txt': '0e799737818c7af453b65ba44a5620c7eb89efa0832a770b9b4f3d69dd754382'}
    token=activate_profile(PT)
    try:
        for name,digest in expected.items():
            text=(root/name).read_text();original=text.split(PROMPT_MARKER)[0]
            assert hashlib.sha256(original.encode()).hexdigest()==digest
            assert content_prompt(text)==original.strip()
    finally:
        reset_profile(token)


def test_cleaner_receives_complete_three_language_json_above_old_text_limit(monkeypatch):
    import json
    from unittest.mock import Mock
    import _2_content_generation as generation
    prompt=(Path(__file__).resolve().parents[1]/'run/prompts/second_system.txt').read_text()
    monkeypatch.setattr(generation,'_load_prompt_file',lambda _:prompt)
    create=Mock(return_value=Mock(output_text='{}'))
    monkeypatch.setattr(generation._OPENAI_CLIENT.responses,'create',create)
    payload=sample();payload['summary']='x'*45000
    generation.call_second_openai_assistant(payload,trilingual=True)
    sent=create.call_args.kwargs['input'][-1]['content'][0]['text']
    assert json.loads(sent)==payload


def test_both_existing_steps_request_all_three_languages_in_strict_schema(monkeypatch):
    import json
    from unittest.mock import Mock
    import _2_content_generation as generation
    root=Path(__file__).resolve().parents[1]/'run/prompts'
    monkeypatch.setattr(generation,'_load_prompt_file',lambda name:(root/Path(name).name).read_text())
    create=Mock(return_value=Mock(output_text=json.dumps(sample())))
    monkeypatch.setattr(generation._OPENAI_CLIENT.responses,'create',create)
    generation.call_openai_assistant('Source facts',trilingual=True)
    generation.call_second_openai_assistant(sample(),trilingual=True)
    assert create.call_count==2
    for call in create.call_args_list:
        fmt=call.kwargs['text']['format']
        assert fmt['strict'] and fmt['schema']['additionalProperties'] is False
        assert all(key in fmt['schema']['required'] for key in ('title','title_pt','title_es','summary_es','org_info_es','cancellation_es'))


def test_cleaner_cannot_replace_english_summary_with_spanish_or_drop_faq():
    from joint_content import validate_cleaned_result
    first=sample();first['summary']='English summary';first['title']='Alcarria Marathon'
    cleaned=deepcopy(first);cleaned.update(summary='Resumen en español',title='Maratón Alcarria',faq='')
    cleaned['org_info']='Cleaned information'
    result=validate_cleaned_result(first,cleaned)
    assert result['summary']=='English summary' and result['title']=='Alcarria Marathon'
    assert result['faq']==first['faq'] and result['org_info']=='Cleaned information'


def test_empty_summary_in_all_languages_is_valid_draft_content():
    payload=sample()
    for suffix in ('','_pt','_es'):payload['summary'+suffix]=''
    result=validate_joint_result(payload)
    assert all(result['summary'+suffix]=='' for suffix in ('','_pt','_es'))


def test_empty_summary_does_not_allow_a_missing_translation():
    payload=sample();payload['summary_es']=''
    with pytest.raises(ValueError,match='паритет'):
        validate_joint_result(payload)


def test_spanish_editorial_heading_does_not_change_other_languages():
    payload = sample()
    payload['org_info_es'] = '<strong>Escalões/categorias:</strong> Adultos'
    before = {k: v for k, v in payload.items() if not k.endswith('_es')}
    result = validate_joint_result(payload)
    assert result['org_info_es'] == '<strong>Categorías por edad:</strong> Adultos'
    for key, value in before.items():
        assert result[key] == ('\n'.join(value) if isinstance(value, list) else value)


@pytest.mark.parametrize('category,label', [('Running','Bolsa del corredor'),('Swimming','Kit del participante'),('Cycling','Kit del participante'),('Triathlon','Kit del participante'),('', 'Kit del participante')])
@pytest.mark.parametrize('old', ['Bolsa del corredor','Kit del atleta','Kit de atleta','Bolsa del participante','Kit del triatleta'])
def test_kit_label_is_scoped_to_spanish_benefit_label(category, label, old):
    from joint_content import normalize_spanish_kit_label
    text = '🎽 ' + old + ': dorsal, camiseta\n🏅 Premio: medalla'
    payload = {'benefits_es': text, 'benefits': text, 'benefits_pt': text,
               'summary_es': text, 'faq_es': text, 'org_info_es': text}
    result = normalize_spanish_kit_label(payload, category)
    assert result['benefits_es'] == '🎽 ' + label + ': dorsal, camiseta\n🏅 Premio: medalla'
    assert payload['benefits_es'] == text
    for key in payload:
        if key != 'benefits_es':
            assert result[key] == payload[key]
    assert normalize_spanish_kit_label(result, category) == result


@pytest.mark.parametrize('text', ['', '🏅 Premio: medalla', 'Se entrega una bolsa del corredor en meta.', '🎽 Bolsa del club: dorsal'])
def test_kit_label_does_not_add_or_rewrite_other_benefits(text):
    from joint_content import normalize_spanish_kit_label
    assert normalize_spanish_kit_label({'benefits_es':text}, 'Swimming')['benefits_es'] == text


def test_kit_label_preserves_bold_markup():
    from joint_content import normalize_spanish_kit_label
    assert normalize_spanish_kit_label({'benefits_es':'🎽 <strong>Bolsa del corredor</strong>: dorsal'}, 'Cycling')['benefits_es'] == '🎽 <strong>Kit del participante</strong>: dorsal'

@pytest.mark.parametrize('placeholder', ['Not provided.', 'No information available.', 'No se indica.', 'Não consta nas fontes.'])
def test_absence_uses_source_fact_instead_of_exact_phrase(placeholder):
    payload=sample();payload['cancellation']=placeholder
    assert all(validate_joint_result(payload)['cancellation'+suffix]=='' for suffix in ('','_pt','_es'))


def test_confirmed_policy_cannot_disappear_in_all_languages():
    payload=sample();payload['cancellation_source']='Refunds available until 1 May.'
    with pytest.raises(ValueError,match='cancellation'):
        validate_joint_result(payload)


def test_request_budget_counts_actual_calls(monkeypatch):
    from joint_content import RequestBudget
    import _2_content_generation as generation
    from unittest.mock import Mock
    call=Mock(return_value='reply')
    monkeypatch.setattr(generation._OPENAI_CLIENT.responses,'create',call)
    budget=RequestBudget(3)
    for _ in range(3):assert generation._budgeted_response({'model':'test'},budget)=='reply'
    with pytest.raises(ValueError,match='budget'):
        generation._budgeted_response({'model':'test'},budget)
    assert call.call_count==3


def test_benefits_must_have_same_number_of_items():
    payload=sample();payload.update(benefits=['Water','Medal'],benefits_pt=['Água','Medalha'],benefits_es=['Agua'])
    with pytest.raises(ValueError,match='benefits'):
        validate_joint_result(payload)
    payload['benefits_es']=['Agua','Medalla']
    assert validate_joint_result(payload)['benefits_es']=='Agua\nMedalla'


def test_wrapping_inside_one_benefit_is_not_an_extra_item():
    payload=sample();payload.update(benefits=['Water\nat finish'],benefits_pt=['Água na chegada'],benefits_es=['Agua en la meta'])
    assert validate_joint_result(payload)['benefits']=='Water at finish'


def test_cleaner_cannot_invent_missing_optional_content():
    from joint_content import validate_cleaned_result
    first=sample()
    for suffix in ('','_pt','_es'):
        first['org_info'+suffix]='';first['benefits'+suffix]=''
    cleaned=deepcopy(first)
    for suffix in ('','_pt','_es'):
        cleaned['org_info'+suffix]='Unconfirmed generic information'
        cleaned['benefits'+suffix]='Invented benefit'
    result=validate_cleaned_result(first,cleaned)
    assert all(result[key+suffix]=='' for suffix in ('','_pt','_es') for key in ('org_info','benefits'))
