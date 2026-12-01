"""Общее содержимое PT/EN/ES в прежних двух запросах генерации и очистки."""
from country_profile import localized_prompt, active_profile, SPANISH_HEADINGS
from utils import parse_faq_items
import re

PROMPT_MARKER = '\n\n=== PT_ES_EN EXTENSION ===\n'
SUFFIXES = {'en': '', 'pt': '_pt', 'es': '_es'}


def normalize_cancellation_absence(payload):
    """Отсутствие единого подтверждённого факта означает пустую политику во всех языках."""
    if not isinstance(payload, dict):
        return payload
    result = dict(payload)
    source=result.get('cancellation_source')
    if 'cancellation_source' in result and (source is None or isinstance(source,str) and not source.strip()):
        for suffix in SUFFIXES.values():
            result['cancellation'+suffix] = ''
    return result


class RequestBudget:
    """Один лимит реальных API-вызовов на этап, без перемножения SDK/внешних повторов."""
    def __init__(self, limit):
        self.limit=max(1,int(limit));self.used=0
    @property
    def remaining(self):
        return self.limit-self.used
    def consume(self):
        if self.remaining<=0:
            raise ValueError('AI request budget exhausted')
        self.used+=1


def content_prompt(text, trilingual=False):
    original, marker, extension = text.partition(PROMPT_MARKER)
    if not trilingual:
        return localized_prompt(original.strip())
    if not marker:
        raise ValueError('Промпт не содержит расширения PT_ES_EN')
    return original + '\n\n' + extension + '\nСтрана события: ' + active_profile().country + '.'


def benefit_count(value):
    """Считаем пункты, а не слова перевода; принимаем прежние строки, списки и HTML li."""
    if isinstance(value, list):
        return len([item for item in value if str(item).strip()])
    if re.search(r'<li\b', value, re.I):
        return len(re.findall(r'<li\b', value, re.I))
    return len([line for line in value.splitlines() if re.sub(r'<[^>]+>', '', line).strip(' •-*\t')])


def validate_joint_result(payload):
    if not isinstance(payload, dict):
        raise ValueError('Ожидался общий JSON PT/EN/ES')
    result = normalize_cancellation_absence(payload)
    source=result.get('cancellation_source')
    if source is not None and not isinstance(source,str):
        raise ValueError('Invalid cancellation_source: expected a source quote or null')
    for lang, suffix in SUFFIXES.items():
        for key in ('title', 'summary', 'org_info', 'benefits', 'faq', 'cancellation'):
            name = key + suffix
            value = result.get(name)
            if key == 'benefits' and isinstance(value, list) and all(isinstance(x, str) for x in value):
                value = '\n'.join(' '.join(item.splitlines()).strip() for item in value)
            if not isinstance(value, str):
                raise ValueError('В общем ответе отсутствует поле ' + name)
            if key == 'title' and not value.strip():
                raise ValueError('Пустое обязательное поле ' + name)
            result[name] = value
    for key in ('summary', 'org_info', 'benefits', 'faq', 'cancellation'):
        present = [bool(result[key + suffix].strip()) for suffix in SUFFIXES.values()]
        if any(present) and not all(present):
            raise ValueError('Нарушен паритет трёх языков: ' + key)
    if source and any(not result['cancellation'+suffix].strip() for suffix in SUFFIXES.values()):
        raise ValueError('Confirmed cancellation_source requires translations in all three languages')
    if len({benefit_count(result['benefits' + suffix]) for suffix in SUFFIXES.values()}) != 1:
        raise ValueError('В benefits трёх языков различается количество пунктов')
    faq_counts = [len(parse_faq_items(result['faq' + suffix])) for suffix in SUFFIXES.values()]
    if len(set(faq_counts)) != 1 or any(result['faq'+s].strip() and not parse_faq_items(result['faq'+s]) for s in SUFFIXES.values()):
        raise ValueError('В FAQ трёх языков различаются вопросы либо префиксы Q:/A:')
    text = result['org_info_es']
    for original, translated in SPANISH_HEADINGS.items():
        text = re.sub(r'(<strong>\s*)' + re.escape(original) + r'(\s*:?\s*</strong>)',
                      lambda m: m[1] + translated + m[2], text, flags=re.I)
    result['org_info_es'] = text
    return result


def joint_response_format():
    properties = {}
    for lang, suffix in SUFFIXES.items():
        for key in ('title', 'summary', 'org_info', 'benefits', 'faq', 'cancellation'):
            properties[key+suffix] = ({'anyOf':[{'type':'string'},{'type':'array','items':{'type':'string'}}]}
                                      if key=='benefits' else {'type':'string'})
            language={'en':'English','pt':'European Portuguese','es':'Spanish'}[lang]
            properties[key+suffix]['description']=language+' only. Country does not change the language of this field.'
            if key=='title':
                properties[key+suffix]['description']+=' Translate generic race terms: '+{'en':'Maratón / Maratona → Marathon','pt':'Maratón / Marathon → Maratona','es':'Marathon / Maratona → Maratón'}[lang]+'. Preserve proper names and TEST markers.'
    properties.update({key:{'type':'string'} for key in ('image_prompt','organizer_name','organizer_email')})
    properties['cancellation_source']={'anyOf':[{'type':'string'},{'type':'null'}],
        'description':'One shared confirmed cancellation/refund fact: quote the original-language policy from the supplied source. Use null if no policy is found. Never use a statement that information is missing. All cancellation translations depend on this shared fact.'}
    return {'format':{'type':'json_schema','name':'race_content_pt_es_en','strict':True,
        'schema':{'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}}}


def joint_policy_response_format():
    format=joint_response_format()
    schema=format['format']['schema']
    keys=['cancellation_source','cancellation','cancellation_pt','cancellation_es']
    schema['properties']={key:schema['properties'][key] for key in keys}
    schema['required']=keys
    format['format']['name']='race_cancellation_repair'
    return format


def validate_cleaned_result(first, cleaned):
    source = validate_joint_result(first)
    if not isinstance(cleaned, dict):
        raise ValueError('Ожидался общий результат очистки')
    result = dict(cleaned)
    if 'cancellation_source' in source:
        result['cancellation_source']=source['cancellation_source']
    # По исходному промпту эти поля очиститель обязан вернуть без изменений.
    for suffix in SUFFIXES.values():
        for key in ('title', 'summary', 'faq', 'cancellation'):
            result[key+suffix] = source[key+suffix]
    # Очиститель не создаёт сведения в блоке, который генератор оставил пустым.
    for suffix in SUFFIXES.values():
        for key in ('org_info', 'benefits'):
            if not source[key + suffix].strip():
                result[key + suffix] = source[key + suffix]
    for key in ('image_prompt', 'organizer_name', 'organizer_email'):
        if key in source:
            result[key] = source[key]
    return validate_joint_result(result)


def normalize_spanish_kit_label(payload, category):
    """Меняет только подпись уже существующего комплекта в испанских бенефитах."""
    result = dict(payload)
    benefits = result.get('benefits_es')
    if not isinstance(benefits, str):
        return result
    label = 'Bolsa del corredor' if str(category or '').strip().casefold() == 'running' else 'Kit del participante'
    pattern = (r'(?im)^([^\w<\n]*(?:<(?:strong|b)>\s*)?)'
               r'(?:kit|bolsa) (?:de|del) (?:atleta|participante|triatleta|corredor|nadador|ciclista)'
               r'(?=\s*(?:</(?:strong|b)>)?\s*:)')
    result['benefits_es'] = re.sub(pattern, lambda match: match[1] + label, benefits)
    return result
