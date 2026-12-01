"""Страна события и адаптер языковых колонок старого PT/EN-пайплайна."""
from contextvars import ContextVar
from dataclasses import dataclass
import json
import os
from urllib.parse import urlsplit


@dataclass(frozen=True)
class CountryProfile:
    code: str
    country: str
    language: str

    def column(self, name):
        return name.replace('(PT)', '(ES)').replace(' ID PT', ' ID ES') if self.language == 'es' else name

    def prepare_row(self, row):
        result = dict(row)
        if self.language == 'es':
            # Совместимость внутренних ключей; в таблицу пишем только ES-колонки.
            for name in ('RACE NAME (PT)', 'SUMMARY (PT)', 'ORG INFO (PT)', 'BENEFITS (PT)',
                         'FAQ (PT)', 'WP PRODUCT ID PT', 'WP VARIATION ID PT'):
                result[name] = row.get(self.column(name), '')
        return result


PT = CountryProfile('pt', 'portugal', 'pt')
ES = CountryProfile('es', 'spain', 'es')
_ACTIVE = ContextVar('race_country', default=PT)

# Заголовки шаблона тоже переводятся: иначе второй запрос сохраняет PT-подписи.
SPANISH_HEADINGS = {
    'Escalões/categorias': 'Categorías por edad',
    'Locais de partida/chegada': 'Lugares de salida/llegada',
    'Horários de partida por categoria/distância': 'Horarios de salida por categoría/distancia',
    'Tempos limite': 'Tiempos límite',
    'Levantamento de dorsais (data/hora e local)': 'Recogida de dorsales (fecha/hora y lugar)',
    'Limite de participantes': 'Límite de participantes',
    'Prazo de inscrição': 'Plazo de inscripción',
    'Tipos de piso': 'Tipos de superficie',
    'Formato do percurso': 'Formato del recorrido',
    'Percursos da prova': 'Recorridos de la prueba',
    'Método de cronometragem': 'Método de cronometraje',
    'WC e localização dos abastecimentos': 'Aseos y ubicación de los avituallamientos',
    'Estacionamento e shuttles': 'Aparcamiento y traslados',
    'Política de saco de atleta (drop bag)': 'Política de bolsa del corredor (drop bag)',
    'Prémios': 'Premios',
    'Regulamento ↗': 'Reglamento ↗',
}


def profile_for_row(row):
    value = str(row.get('COUNTRY') or '').strip().casefold()
    if value in ('', 'pt', 'portugal', 'португалия'):
        return PT
    if value in ('es', 'spain', 'españa', 'espana', 'испания'):
        return ES
    raise ValueError(f'Неизвестная COUNTRY: {value!r}')


def active_profile():
    return _ACTIVE.get()


def activate_profile(profile):
    return _ACTIVE.set(profile)


def reset_profile(token):
    _ACTIVE.reset(token)


def process_country():
    value = os.getenv('PROCESS_COUNTRY', 'all').strip().lower()
    if value not in ('all', 'pt', 'es'):
        raise ValueError('PROCESS_COUNTRY должен быть all, pt или es')
    return value


def positive_limit(name):
    value = int(os.getenv(name, '0'))
    if value < 0:
        raise ValueError(f'{name} не может быть отрицательным')
    return value


def localized_prompt(prompt):
    if active_profile() != ES:
        return prompt
    # Схема *_pt остаётся внутренней: меняется язык значений, а не JSON-ключи.
    replacements = {'португальском': 'испанском', 'португальский': 'испанский',
                    'португальского': 'испанского', 'Portuguese': 'Spanish',
                    'португальских': 'испанских', 'португальской': 'испанской',
                    'Португальские': 'Испанские', 'PT-версия': 'ES-версия',
                    **SPANISH_HEADINGS}
    for old, new in replacements.items():
        prompt = prompt.replace(old, new)
    return prompt + ('\n\nСтрана мероприятия — Испания. Значения всех полей с суффиксом _pt '
                     'должны быть на ИСПАНСКОМ языке; поля без суффикса — на английском. '
                     'Это совместимая внутренняя схема, португальский перевод не требуется. '
                     'Не копируй факты и географию из примеров; используй только источники события.')


def normalize_native_headings(payload):
    """Убирает остаточные PT-заголовки только из испанского блока организации."""
    if active_profile() != ES or not isinstance(payload, dict):
        return payload
    import re
    result = dict(payload)
    text = result.get('org_info_pt')
    if isinstance(text, str):
        for original, translated in SPANISH_HEADINGS.items():
            pattern = r'(<strong>\s*)' + re.escape(original) + r'(\s*:?\s*</strong>)'
            text = re.sub(pattern, lambda m: m[1] + translated + m[2], text, flags=re.I)
        result['org_info_pt'] = text
    return result


def primary_metadata(row):
    extra = ([{'key': '_rf_import_location_key', 'value': row['_RF_IMPORT_LOCATION_KEY']}]
             if row.get('_RF_IMPORT_LOCATION_KEY') else [])
    if row.get('_RF_PRESERVE_LOCATION'):
        return []
    if active_profile().code == 'pt':
        value = row.get('RF_MUNICIPALITY_NAME')
        return ([{'key': '_rf_location_municipality_name', 'value': value}] if value else []) + extra
    from rf_spain_location import resolve_spanish_location
    try:
        municipality, province = resolve_spanish_location(row)
    except ValueError:
        # Как в PT: неизвестная география не заменяет прежнюю и не блокирует черновик.
        return [{'key': '_rf_location_country', 'value': 'es'}] + extra
    return [{'key': '_rf_location_country', 'value': 'es'},
            {'key': '_rf_location_municipality_name', 'value': municipality},
            {'key': '_rf_location_province_name', 'value': province}] + extra


def validate_spanish_row(row, headers, wp_url, require_enabled=True, require_title=True):
    if require_enabled and os.getenv('ENABLE_SPAIN', 'false').lower() != 'true':
        raise ValueError('Обработка Испании выключена: ENABLE_SPAIN=false')
    expected_host = os.getenv('SPAIN_WP_HOST', '').strip().lower()
    if not expected_host or urlsplit(wp_url).hostname != expected_host:
        raise ValueError('SPAIN_WP_HOST должен явно совпадать с целевым WordPress')
    required = ['COUNTRY', 'RACE NAME (ES)', 'WP PRODUCT ID ES', 'WP VARIATION ID ES',
                'WP PRODUCT ID EN', 'WP VARIATION ID EN', 'SUMMARY (ES)', 'ORG INFO (ES)',
                'BENEFITS (ES)', 'FAQ (ES)']
    missing = [column for column in required if column not in headers]
    if missing:
        raise ValueError('Отсутствуют колонки: ' + ', '.join(missing))
    if require_title and not str(row.get('RACE NAME (ES)') or '').strip():
        raise ValueError('Пустое название RACE NAME (ES)')
    roots = json.loads(os.getenv('CATEGORY_ROOT_MAP_JSON', '{}'))
    if not isinstance(roots, dict) or not roots or any(
            not isinstance(item, dict) or not str(item.get('es_parent_id', '')).isdigit()
            or not str(item.get('en_parent_id', '')).isdigit()
            or int(item['es_parent_id']) <= 0 or int(item['en_parent_id']) <= 0
            for key, item in roots.items() if str(key).strip().casefold() == str(row.get('CATEGORY', '')).strip().casefold()):
        raise ValueError('Для Испании нужны es_parent_id/en_parent_id в CATEGORY_ROOT_MAP_JSON')
