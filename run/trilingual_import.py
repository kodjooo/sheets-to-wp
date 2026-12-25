"""Три языка для новых публикаций: контроль режима, возобновление и единая география."""
import json
import logging
import os
import re
import hashlib

import requests
from import_notes import english_note_detail
from publication_contract import validate_block, label_catalog, known_labels
from rf_schedule import parse_datetime
from category_catalog import resolve_categories, verify_categories
from utils import parse_faq_items
from country_profile import (CountryProfile, active_profile, activate_profile,
                             reset_profile, validate_spanish_row)
from joint_content import (SUFFIXES, validate_joint_result, validate_cleaned_result,
                           normalize_spanish_kit_label, normalize_cancellation_absence, RequestBudget)

SCHEME = 'PT_ES_EN'
FIELDS = {'summary': 'SUMMARY', 'org_info': 'ORG INFO', 'benefits': 'BENEFITS', 'faq': 'FAQ'}
LANGUAGES = ('pt', 'es', 'en')


def language_scheme(row):
    marker = str(row.get('LANGUAGE SCHEME') or '').strip().upper()
    if marker:
        if marker not in (SCHEME, 'LEGACY'):
            raise ValueError('Неизвестная LANGUAGE SCHEME: ' + marker)
        return marker
    # Отсутствующий третий ID у старого товара не делает его новым мероприятием.
    if any(str(row.get('WP PRODUCT ID ' + lang.upper()) or '').strip() for lang in LANGUAGES):
        return 'LEGACY'
    if str(row.get('LINK RACEFINDER') or '').strip():
        return 'LEGACY'
    mode = os.getenv('NEW_EVENT_LANGUAGES', 'pt,es,en').strip().lower()
    if mode == 'legacy':
        return 'LEGACY'
    if set(mode.split(',')) != set(LANGUAGES):
        raise ValueError('NEW_EVENT_LANGUAGES должен быть pt,es,en либо legacy')
    return SCHEME


def column(name, lang):
    if name == 'title':
        return 'RACE NAME' if lang == 'en' else 'RACE NAME (' + lang.upper() + ')'
    return FIELDS[name] + ('' if lang == 'en' else ' (' + lang.upper() + ')')



def source_title(row):
    """Preserve the historic input column; country never selects a required title column."""
    for key in ('RACE NAME (PT)', 'RACE NAME (ES)', 'RACE NAME'):
        value = str(row.get(key) or '').strip()
        if value:
            return value
    raise ValueError('Не заполнено название мероприятия: укажите его в RACE NAME (PT)')


def prepare_coordinates(m, config, row):
    """Карта необязательна; старые координаты пригодны лишь для той же локации."""
    key = hashlib.sha256(json.dumps([active_profile().country, row.get('LOCATION', ''), row.get('LOCATION (CITY)', '')], ensure_ascii=False).encode()).hexdigest()
    def pair(lat, lon):
        try:
            lat, lon = float(lat), float(lon)
            return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None
        except (ValueError, TypeError):
            return None
    coords = pair(row.get('LAT'), row.get('LON')) if row.get('_RF_IMPORT_LOCATION_KEY') == key else None
    if not coords:
        pid = row.get('WP PRODUCT ID ' + active_profile().language.upper())
        if pid:
            response = requests.get(config['wp_url'].rstrip('/') + '/wp-json/wc/v3/products/' + str(pid),
                params={'lang': active_profile().language}, auth=(config['consumer_key'], config['consumer_secret']), timeout=45)
            response.raise_for_status()
            product = response.json()
            meta = {item['key']: item['value'] for item in product.get('meta_data', [])}
            if str(product.get('id')) == str(pid) and meta.get('_rf_import_location_key') == key:
                coords = pair(meta.get('event_latitude'), meta.get('event_longitude'))
    if not coords:
        try:
            coords = pair(*m.get_coordinates_with_city_fallback(row.get('LOCATION', ''), row.get('LOCATION (CITY)', '')))
        except Exception as error:
            logging.warning('Не удалось получить необязательные координаты: %s', error)
    row['_RF_PRESERVE_LOCATION'] = bool(not coords and row.get('WP PRODUCT ID ' + active_profile().language.upper()))
    row.update(LAT=coords[0] if coords else '', LON=coords[1] if coords else '',
               _RF_IMPORT_LOCATION_KEY=key if coords else '', _RF_CLEAR_COORDINATES=False)
    if not coords:
        row.setdefault('_RF_IMPORT_WARNINGS', []).append('Location could not be geocoded; previous map data is retained when available.')


def content(row, lang):
    return {key: row.get(column(key, lang), '') for key in ('title', *FIELDS)}


def validate_translation(payload, source):
    if not isinstance(payload, dict):
        raise ValueError('Перевод должен быть объектом JSON')
    for key in ('title', *FIELDS):
        value = payload.get(key)
        if not isinstance(value, str) or (str(source.get(key) or '').strip() and not value.strip()):
            raise ValueError('В переводе отсутствует поле ' + key)
    source_faq = str(source.get('faq') or '').strip()
    if source_faq and not parse_faq_items(source_faq):
        raise ValueError('Исходный FAQ должен содержать пары Q:/A:')
    if len(parse_faq_items(source_faq)) != len(parse_faq_items(payload['faq'])):
        raise ValueError('В переводе FAQ нарушены количество вопросов или префиксы Q:/A:')
    result = {key: payload[key] for key in ('title', *FIELDS)}
    if str(source.get('title') or '').startswith('TEST ') and not result['title'].startswith('TEST '):
        result['title'] = 'TEST ' + result['title']
    return result


def write_content(product_id, data):
    from _3_create_product import _build_acf_fields_partial, send_acf_data, get_jwt_token
    # Как до ES: пустые поля обновления не очищают данные существующей карточки.
    fields = _build_acf_fields_partial(data)
    if fields:
        response = send_acf_data(product_id, {'fields': fields}, get_jwt_token())
        response.raise_for_status()


def retain_existing_content(config, row, updates, generated):
    """Пустой ответ не удаляет вычитанные тексты; таблица получает сохранённый результат."""
    ids = {lang: row.get('WP PRODUCT ID ' + lang.upper()) for lang in LANGUAGES}
    ids = {lang: pid for lang, pid in ids.items() if pid}
    if not ids:
        return
    products = read_imported_products(config, ids)
    retained = []
    for lang, pid in ids.items():
        suffix = SUFFIXES[lang]
        meta = {item['key']: item['value'] for item in products[lang].get('meta_data', [])}
        for field, wp_field in [('summary', 'event_short_description'), ('org_info', 'organizer_description'), ('benefits', 'race_benefits')]:
            value = generated[field + suffix]
            if field == 'org_info' and generated['cancellation' + suffix].strip():
                continue
            previous = meta.get(wp_field, '')
            if not value.strip() and isinstance(previous, str) and previous.strip():
                updates[column(field, lang)] = previous
                row.setdefault('_RF_PRESERVED_ACF_FIELDS', {}).setdefault(lang, []).append(wp_field)
                retained.append(field + '/' + lang)
        if not generated['faq' + suffix].strip():
            count = int(meta.get('event_faq_items') or 0)
            items = [(meta.get(f'event_faq_items_{i}_item_title', ''), meta.get(f'event_faq_items_{i}_item_description', '')) for i in range(count)]
            if items and all(q and a for q, a in items):
                updates[column('faq', lang)] = '\n'.join('Q: ' + q.replace('\n', ' ') + '\nA: ' + a.replace('\n', ' ') for q, a in items)
                row.setdefault('_RF_PRESERVED_FAQ_HEADLINE', {})[lang] = meta.get('event_faq_headline', '')
                row.setdefault('_RF_PRESERVED_FAQ', {})[lang] = [{'item_title': q, 'item_description': a} for q, a in items]
                row.setdefault('_RF_PRESERVED_ACF_FIELDS', {}).setdefault(lang, []).extend(['event_faq_headline', 'event_faq_items'])
                retained.append('faq/' + lang)
    if retained:
        row.setdefault('_RF_IMPORT_WARNINGS', []).append('Previous content retained where no replacement was provided: ' + ', '.join(retained))


def auth_token(config):
    from _3_create_product import get_jwt_token
    return get_jwt_token()


def ensure_translation(config, origin, lang, existing=None, scheme=None):
    from _3_create_product import get_jwt_token
    response = requests.post(
        config['wp_url'].rstrip('/') + '/wp-json/custom-api/v1/ensure-language/',
        headers={'Authorization': 'Bearer ' + (config.get('_import_jwt') or get_jwt_token())},
        json={'original_id': int(origin), 'lang_code': lang, 'existing_id': int(existing) if existing else 0, **({'scheme': scheme} if scheme else {})}, timeout=45)
    response.raise_for_status()
    data = response.json()
    if data.get('language') != lang or not data.get('independent') or not data.get('id'):
        raise ValueError('WordPress не подтвердил самостоятельный перевод ' + lang)
    return int(data['id'])


def link_variations(config, source_id, target_id, lang, allow_missing=False):
    from _3_create_product import get_jwt_token
    response = requests.post(config['wp_url'].rstrip('/') + '/wp-json/custom-api/v1/link-variation-language/',
        headers={'Authorization': 'Bearer ' + (config.get('_import_jwt') or get_jwt_token())},
        json={'original_id': int(source_id), 'translated_id': int(target_id), 'lang_code': lang}, timeout=45)
    if allow_missing and response.status_code == 404:
        return
    response.raise_for_status()
    if not response.json().get('linked'):
        raise ValueError('WPML не подтвердил связь вариаций')


def schema_columns():
    columns = ['LANGUAGE SCHEME', 'COUNTRY', 'NOTE', 'STATUS']
    for lang in LANGUAGES:
        columns.extend(column(key, lang) for key in ('title', *FIELDS))
        columns.extend(('WP PRODUCT ID ' + lang.upper(), 'WP VARIATION ID ' + lang.upper()))
    return columns


def ensure_terms(config, specs, attr_ids):
    response = requests.post(config['wp_url'].rstrip('/') + '/wp-json/custom-api/v1/ensure-import-terms/',
        headers={'Authorization': 'Bearer ' + config['_import_jwt']},
        json={'items': [{'attribute_id': attr_ids[name], 'labels': labels} for name, value, labels in specs]}, timeout=90)
    try:
        response.raise_for_status()
    except requests.HTTPError as error:
        try:
            detail = response.json()
        except ValueError:
            detail = {}
        if isinstance(detail, dict) and str(detail.get('code', '')).startswith(('rf_dictionary', 'rf_invalid_label')):
            raise ValueError('Справочник атрибутов: ' + str(detail['code']) + ' — ' + str(detail.get('message', ''))) from error
        raise
    items = response.json().get('items')
    if not isinstance(items, list) or len(items) != len(specs):
        raise ValueError('WordPress не подтвердил полный справочник вариантов')
    for (_, _, labels), item in zip(specs, items):
        if any(not isinstance(item.get(lang), dict) or not item[lang].get('id') or not item[lang].get('name') for lang in LANGUAGES):
            raise ValueError('WordPress не подтвердил переводы значения')
        from publication_contract import validate_known_term_label
        for lang in LANGUAGES:
            validate_known_term_label(item[lang]['name'], lang, labels['en'])
    return {(name, value): item for (name, value, _), item in zip(specs, items)}


def attribute_id(name):
    from _5_taxonomy_and_attributes import get_or_create_attribute
    return get_or_create_attribute(name)


def apply_options(config, ids, entries, mappings=None):
    items = []
    for lang, pid in ids.items():
        options = {}
        variations = []
        for entry in entries[lang]:
            selected = []
            for attr in entry['attributes']:
                options.setdefault(attr['id'], [])
                if attr['term_id'] not in options[attr['id']]:
                    options[attr['id']].append(attr['term_id'])
                selected.append({'id': attr['id'], 'term_id': attr['term_id']})
            if mappings:
                variations.append({'id': mappings[lang][entry['row_index']], 'attributes': selected})
        items.append({'product_id': pid, 'language': lang,
                      'attributes': [{'id': aid, 'term_ids': tids} for aid, tids in options.items()], 'variations': variations})
    for verify_only in (False, True):
        response = requests.post(config['wp_url'].rstrip('/') + '/wp-json/custom-api/v1/apply-import-options/',
            headers={'Authorization': 'Bearer ' + config['_import_jwt']}, json={'items': items, 'verify_only': verify_only}, timeout=120)
        try:
            response.raise_for_status()
        except requests.HTTPError as error:
            try:
                detail = response.json()
            except ValueError:
                detail = {}
            raise ValueError('Проверка языковых ID: ' + str(detail.get('code', response.status_code)) + ' ' + str(detail.get('message', ''))) from error
        proof = response.json()
        if not proof.get('verified') or (mappings and (not proof.get('raw_verified') or proof.get('products_checked') != len(items))):
            raise ValueError('WordPress не подтвердил сырые связи и язык значений вариантов')



def finalize_prices(config, ids, mappings):
    """Пересчёт родительских цен после фиксации языков и контроль отдельным запросом."""
    items = [{'product_id': pid, 'language': lang, 'variation_ids': list(mappings[lang].values())}
             for lang, pid in ids.items()]
    for verify_only in (False, True):
        response = requests.post(config['wp_url'].rstrip('/') + '/wp-json/custom-api/v1/finalize-import-prices/',
            headers={'Authorization': 'Bearer ' + config['_import_jwt']},
            json={'items': items, 'verify_only': verify_only}, timeout=120)
        try:
            response.raise_for_status()
        except requests.HTTPError as error:
            detail = response.json()
            raise ValueError('Финализация цен: ' + str(detail.get('code', response.status_code)) + ' ' + str(detail.get('message', ''))) from error
        result = response.json()
        if not result.get('verified') or not result.get('timezone') or set(result.get('prices', {})) != set(ids):
            raise ValueError('WordPress не подтвердил итоговые цены карточек')
        config['_RF_PRICE_STATE'] = result


def site_price_now(config):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    state = config.get('_RF_PRICE_STATE') or {}
    zone = state.get('timezone')
    if not zone:
        raise ValueError('Не получен часовой пояс WordPress для проверки цен')
    try:
        tz = ZoneInfo(zone)
    except (ValueError, KeyError):
        tz = datetime.fromisoformat(state['server_time']).tzinfo
        if tz is None:
            raise ValueError('Не определён часовой пояс WordPress')
    return datetime.now(tz)


def effective_regular_price(entry, now):
    from datetime import datetime
    value = str(entry.get('regular_price') if entry.get('regular_price') is not None else '').strip()
    due = []
    for item in entry.get('price_schedule') or []:
        moment, error = parse_datetime(item.get('datetime'))
        if error or not moment:
            raise ValueError('Не прочиталось расписание цены')
        dt = datetime.strptime(moment, '%Y-%m-%d %H:%M').replace(tzinfo=now.tzinfo)
        if dt <= now:
            due.append((dt, str(item['price'])))
    return sorted(due, key=lambda item: item[0])[-1][1] if due else value


def reconcile_legacy_options(config, native, ids, native_entries, english_entries, mappings):
    """После WCML-синхронизации закрепляет общие группы терминов и точные ID двух языков."""
    if not native_entries:
        return
    from _3_create_product import get_jwt_token
    if native not in ('pt', 'es'):
        raise ValueError('Неизвестный исходный язык старого импорта')
    config = dict(config, _import_jwt=get_jwt_token())
    english = {entry['row_index']: entry for entry in english_entries}
    specs, selected, attribute_ids = {}, {}, {}
    for entry in native_entries:
        row_index = entry['row_index']
        translated = {a['name']: a['option'] for a in english[row_index]['attributes']}
        selected[row_index] = []
        for attr in entry['attributes']:
            name = attr['name']
            labels = {native: attr['option'], 'en': translated[name]}
            if name not in attribute_ids:
                attribute_ids[name] = attribute_id(name)
            aid = attribute_ids[name]
            key = (aid, labels['en'])
            if key in specs and specs[key]['labels'] != labels:
                raise ValueError('Неоднозначный перевод атрибута ' + name)
            specs[key] = {'attribute_id': aid, 'labels': labels}
            selected[row_index].append(key)
    keys = list(specs)
    if not keys:
        return
    response = requests.post(config['wp_url'].rstrip('/') + '/wp-json/custom-api/v1/ensure-import-terms/',
                             headers={'Authorization': 'Bearer ' + config['_import_jwt']},
                             json={'items': list(specs.values())}, timeout=120)
    response.raise_for_status()
    resolved = response.json().get('items', [])
    if len(resolved) != len(keys):
        raise ValueError('WordPress не подтвердил словарь двух языков')
    terms = dict(zip(keys, resolved))
    entries = {lang: [] for lang in ids}
    for lang in ids:
        for entry in native_entries:
            attrs = [{'id': key[0], 'term_id': terms[key][lang]['id']} for key in selected[entry['row_index']]]
            entries[lang].append({'row_index': entry['row_index'], 'attributes': attrs})
    apply_options(config, ids, entries, mappings)


def read_imported_products(config, ids):
    """Проверяет готовность карточек, не меняя редакционный статус WordPress."""
    auth = (config['consumer_key'], config['consumer_secret'])
    base = config['wp_url'].rstrip('/') + '/wp-json/wc/v3/products/'
    products = {}
    for lang, pid in ids.items():
        response = requests.get(base + str(pid), params={'lang': lang}, auth=auth, timeout=45)
        response.raise_for_status()
        product = response.json()
        if str(product.get('id')) != str(pid):
            raise ValueError('Проверка карточки ' + lang + ': получен другой ID товара')
        if product.get('status') not in ('draft', 'pending', 'publish', 'private', 'future'):
            raise ValueError('Проверка карточки ' + lang + ': неподходящий статус товара')
        products[lang] = product
    return products


def verify_publication(config, ids, row, entries, mappings, attr_ids, require_published=False):
    from decimal import Decimal
    from datetime import datetime
    from _6_create_variations import _load_all_variations
    for lang, pid in ids.items():
        response = requests.get(config['wp_url'].rstrip('/') + '/wp-json/wc/v3/products/' + str(pid),
            params={'lang': lang}, auth=(config['consumer_key'], config['consumer_secret']), timeout=45)
        response.raise_for_status()
        product = response.json()
        if product.get('type') != 'variable':
            raise ValueError('Проверка карточки ' + lang + ': потерян тип variable')
        if str(product.get('id')) != str(pid):
            raise ValueError('Проверка карточки ' + lang + ': получен другой ID товара')
        if product.get('status') not in ('draft', 'pending', 'publish', 'private', 'future'):
            raise ValueError('Проверка карточки ' + lang + ': неподходящий статус товара')
        if require_published and product.get('status') != 'publish':
            raise ValueError('Проверка карточки ' + lang + ': товар не опубликован')
        meta = {item['key']: item['value'] for item in product.get('meta_data', [])}
        expected = {'event_country': active_profile().country, 'event_short_description': row[column('summary', lang)],
                    'organizer_description': row[column('org_info', lang)], 'race_benefits': row.get(column('benefits', lang), ''),
                    'event_ticket_url': row.get('BOOK URL') or row.get('WEBSITE', '')}
        faq = row.get('_RF_PRESERVED_FAQ', {}).get(lang, parse_faq_items(row.get(column('faq', lang), '')))
        if faq:
            expected['event_faq_headline'] = row.get('_RF_PRESERVED_FAQ_HEADLINE', {}).get(lang, 'FAQ')
        if str(meta.get('event_faq_items') or '0') != str(len(faq)):
            raise ValueError('Проверка карточки ' + lang + ': неверное количество вопросов FAQ')
        for number, item in enumerate(faq):
            expected.update({'event_faq_items_' + str(number) + '_' + key: value for key, value in item.items()})
        for key, field in [('EVENT START DATE', 'event_date_start'), ('EVENT END DATE', 'event_date_end')]:
            normalized, error = parse_datetime(row.get(key))
            if error:
                raise ValueError('Проверка карточки ' + lang + ': неверная дата ' + key)
            if normalized:
                expected[field] = datetime.strptime(normalized, '%Y-%m-%d %H:%M').strftime('%Y%m%d')
        if any(str(meta.get(key, '')) != str(value) for key, value in expected.items()):
            wrong = [key for key, value in expected.items() if str(meta.get(key, '')) != str(value)]
            raise ValueError('Проверка карточки ' + lang + ': не сохранились ' + ', '.join(wrong))
        deadline, error = parse_datetime(product.get('miss_events', {}).get('registration_deadline'))
        if row['RF_REGISTRATION_DEADLINE'] and (error or (deadline or '') != row['RF_REGISTRATION_DEADLINE']):
            raise ValueError('Проверка карточки ' + lang + ': неверный срок регистрации')
        actual = _load_all_variations(pid, lang)
        if {int(v['id']) for v in actual} != set(mappings[lang].values()):
            raise ValueError('Проверка карточки ' + lang + ': лишние или отсутствующие варианты')
        if {int(v) for v in product.get('variations', [])} != set(mappings[lang].values()):
            raise ValueError('Проверка карточки ' + lang + ': родитель не видит все варианты')
        by_id = {int(v['id']): v for v in actual}
        visible = config.get('_RF_PRICE_STATE', {}).get('prices', {}).get(lang, {}).get('visible_variation_ids', list(by_id))
        active_prices = [Decimal(str(by_id[int(vid)].get('price', by_id[int(vid)].get('regular_price'))))
                         for vid in visible if by_id[int(vid)].get('price', by_id[int(vid)].get('regular_price')) not in (None, '')]
        parent_price = str(product.get('price') if product.get('price') is not None else '').strip()
        if (active_prices and (not parent_price or Decimal(parent_price) != min(active_prices))) or (not active_prices and parent_price):
            raise ValueError('Проверка карточки ' + lang + ': неверная итоговая цена')
        if active_prices and min(active_prices) > 0 and re.search(r'\bFree\b', product.get('price_html', ''), re.I):
            raise ValueError('Проверка карточки ' + lang + ': платные варианты отображаются как Free')
        for entry in entries[lang]:
            variant = by_id[mappings[lang][entry['row_index']]]
            wanted = {attr_ids[a['name']]: a['option'] for a in entry['attributes']}
            got = {int(a.get('id', 0)): a.get('option') for a in variant.get('attributes', []) if str(a.get('option') or '').strip()}
            saved_price = str(variant.get('regular_price') if variant.get('regular_price') is not None else '').strip()
            wanted_price = effective_regular_price(entry, site_price_now(config)) if entry.get('price_schedule') else str(entry.get('regular_price') if entry.get('regular_price') is not None else '').strip()
            price_matches = (not saved_price) if not wanted_price else bool(saved_price) and Decimal(saved_price) == Decimal(wanted_price)
            if got != wanted or not price_matches:
                raise ValueError('Проверка варианта ' + lang + ': не совпали цена или локализованные значения')
            def schedule_key(items):
                result = []
                for item in items:
                    moment, error = parse_datetime(item.get('datetime'))
                    if error or not moment:
                        raise ValueError('Не прочиталось расписание цены')
                    result.append((moment, Decimal(str(item['price']))))
                return sorted(result)
            if entry['price_schedule'] and schedule_key(variant.get('miss_events', {}).get('price_schedule') or []) != schedule_key(entry['price_schedule']):
                raise ValueError('Проверка варианта ' + lang + ': неверное расписание цены')


def required_headers(headers):
    missing = sorted(set(schema_columns()).difference(headers))
    if missing:
        raise ValueError('Для трёх языков отсутствуют колонки: ' + ', '.join(missing))


def validate_roots(row, block):
    from category_catalog import category_pairs, norm
    roots = {norm(k): v for k, v in json.loads(os.getenv('CATEGORY_ROOT_MAP_JSON', '{}')).items()}
    for parent, _ in category_pairs(row, block):
        value = roots.get(norm(parent), {})
        for lang in LANGUAGES:
            if not isinstance(value, dict) or int(value.get(lang + '_parent_id') or 0) <= 0:
                raise ValueError('Отсутствует корневая категория ' + parent + '/' + lang)


def process_trilingual(m, index, original, following, headers):
    """Старый двухъязычный проход не меняется; новый режим фиксируется до первой записи WP."""
    required_headers(headers)
    country = active_profile()
    native = country.language
    third = 'pt' if native == 'es' else 'es'
    row = dict(original)
    config = m.load_config()
    block = [(index, row)]
    for child_index, child in following:
        if any(str(child.get(key) or '').strip() for key in ('STATUS', 'ID', 'RACE NAME', 'RACE NAME (PT)', 'RACE NAME (ES)')):
            break
        if child.get('DISTANCE') or child.get('ATTRIBUTE'):
            block.append((child_index, dict(child)))

    # Отсутствующее время не превращаем в фиктивный термин или дату.
    for _, variation in block:
        if str(variation.get('RACE START TIME') or '').strip().casefold() == 'no value':
            variation['RACE START TIME'] = ''

    def write(updates, row_index=index):
        # Запись явных языковых колонок без адаптера PT→ES.
        m._batch_update_cells(row_index, updates, headers)
        if row_index == index:
            row.update(updates)
    try:
        source_title(row)
        validate_roots(row, block)
        if native == 'es':
            validate_spanish_row(row, headers, config['wp_url'], require_title=False)
        validate_block(block)
        write({'LANGUAGE SCHEME': SCHEME})
        preflight_dictionary(config, block)
        row['_RF_CATEGORY_PLAN'] = resolve_categories(config, row, block)
        _process(m, config, country, third, index, row, block, headers, write)
    except Exception as error:
        write({'NOTE': 'Trilingual import incomplete: ' + english_note_detail(error, event_id=row.get('ID'), row_index=index)[:350]})
        raise


def _process(m, config, country, third, index, row, block, headers, write):
    native = country.language
    regulations_url = m.unwrap_google_viewer_url(row.get('REGULATIONS', ''))
    website, website_pdf = m.extract_text_from_url(row.get('WEBSITE', ''))
    website_file = None
    if website_pdf:
        with open(website_pdf, 'rb') as source:
            website_file = ('website.pdf', source.read())
    regulations, pdf = m.extract_text_from_url(regulations_url) if regulations_url else ('', None)
    errors = m.validate_source_texts(website_url=row.get('WEBSITE', ''), website_text=website,
        regulations_url=regulations_url, regulations_text=regulations, regulations_pdf_path=pdf, website_pdf_path=website_pdf)
    if errors:
        raise ValueError('; '.join(errors))
    from _2_content_generation import source_parse_failures
    row['_RF_IMPORT_WARNINGS'] = source_parse_failures(row.get('WEBSITE', ''), website,
        regulations_url, regulations, pdf, website_pdf)
    if not (regulations or '').strip() and not pdf:
        regulations_url = ''
    if country.code == 'es':
        from rf_spain_location import resolve_spanish_location
        try:
            resolve_spanish_location(row)
        except ValueError:
            row['_RF_IMPORT_WARNINGS'].append('Spanish location not matched; no province was guessed.')
    if row.get('_RF_IMPORT_SCOPE'):
        from import_identity import identity_key, identity_request
        key = identity_key(row['_RF_IMPORT_SCOPE'], 'product', native)
        recovered = identity_request(config, key, native, existing_id=row.get('WP PRODUCT ID ' + native.upper()))
        row['_RF_IMPORT_KEY'] = key
        if recovered:
            write({'WP PRODUCT ID ' + native.upper(): recovered})
    if row.get('_RF_IMPORT_SCOPE'):
        from _6_create_variations import _load_all_variations
        from sheet_event import ACTIVE
        saved = {}
        native_id = row.get('WP PRODUCT ID ' + native.upper())
        for lang in LANGUAGES:
            parent = row.get('WP PRODUCT ID ' + lang.upper())
            if parent and lang != native:
                if not native_id:
                    raise ValueError('Saved translations cannot be verified without their original product')
                identity_request(config, identity_key(row['_RF_IMPORT_SCOPE'], 'product', lang), lang,
                    existing_id=parent, origin_id=native_id)
        for lang in LANGUAGES:
            parent = row.get('WP PRODUCT ID ' + lang.upper())
            if parent:
                saved[lang] = {int(v['id']): v for v in _load_all_variations(parent, lang=lang)}
        for number, variation in block:
            for lang in LANGUAGES:
                vid = variation.get('WP VARIATION ID ' + lang.upper())
                if vid and (not str(vid).isdigit() or int(vid) not in saved.get(lang, {})):
                    raise ValueError('Saved variation ID cannot be verified in its product and language')
        for number, variation in block:
            known = set()
            for lang, items in saved.items():
                vid = variation.get('WP VARIATION ID ' + lang.upper())
                if vid and str(vid).isdigit() and int(vid) in items:
                    known.update(str(meta['value']) for meta in items[int(vid)].get('meta_data', [])
                                 if meta.get('key') == '_rf_import_row_uuid_v1' and meta.get('value'))
            if len(known) > 1:
                raise ValueError('Saved language versions have conflicting variation identities')
            if known:
                value = known.pop()
                if variation.get('_RF_ROW_UUID') != value:
                    if ACTIVE.get():
                        ACTIVE.get().set_row_uuid(number, value)
                    variation['_RF_ROW_UUID'] = value
    prepare_coordinates(m, config, row)
    # Каждый явный Revised заново получает тексты; STATUS и сохранённые ID управляют повтором.
    if m.SKIP_AI:
        raise ValueError('Трёхъязычный импорт требует настоящие тексты: SKIP_AI должен быть false')
    file_ids = []
    if website_file:
        file_ids.append(m.openai.files.create(file=website_file, purpose='assistants').id)
    if pdf:
        with open(pdf, 'rb') as source:
            file_ids.append(m.openai.files.create(file=source, purpose='assistants').id)
    source_prompt = m.build_first_assistant_prompt(
        regulations_url=regulations_url, regulations_text=regulations, website_text=website)
    input_title = source_title(row)
    source_prompt = 'EVENT TITLE (input; generate PT, EN and ES titles): '+input_title+'\n\n'+source_prompt
    # Неполный ответ модели повторяем в прежнем лимите, не ослабляя языковые проверки.
    attempts = 1 + max(0, m.PT_RETRY_ATTEMPTS)
    budget=RequestBudget(attempts)
    first=None;error=None;repair_policy=False
    for attempt in range(attempts):
        if not budget.remaining:
            break
        try:
            prompt=source_prompt
            if error and not repair_policy:
                prompt='Correct the previous response. Validation error: '+str(error)+'\nPreserve the same facts and item counts in all three languages.\n\n'+source_prompt
            if repair_policy:
                prompt='Repair the cancellation translations. Validation error: '+str(error)+'\nConfirmed policy: '+str(first.get('cancellation_source'))+'\n\n'+source_prompt
            reply=m.call_openai_assistant(prompt,file_ids=file_ids,trilingual=True,request_budget=budget,repair_policy=repair_policy)
            if repair_policy and not isinstance(reply,dict):
                raise ValueError('cancellation repair did not return valid translations')
            if repair_policy and isinstance(reply,dict):
                if reply.get('cancellation_source') != first.get('cancellation_source'):
                    raise ValueError('cancellation repair changed the confirmed source policy')
                # Остальные уже сгенерированные поля не меняются при исправлении политики.
                first=dict(first,**{key:reply.get(key) for key in ('cancellation','cancellation_pt','cancellation_es')})
            else:
                first=reply
            first=normalize_cancellation_absence(first)
            validate_joint_result(first)
            break
        except ValueError as failure:
            error=failure
            repair_policy='cancellation' in str(failure) and isinstance(first,dict) and bool(first.get('cancellation_source'))
            if attempt + 1 == attempts:
                raise
            logging.warning('Повтор генерации PT/EN/ES (%s/%s): %s', attempt + 1, attempts, failure)
    else:
        raise ValueError('Could not generate consistent language content')
    validate_joint_result(first)
    first = m.normalize_regulations_link_block(first, regulations_url, trilingual=True)
    result = None
    error = None
    budget=RequestBudget(attempts)
    for _ in range(1 + max(0, m.PT_RETRY_ATTEMPTS)):
        if not budget.remaining:
            break
        cleaned = m.call_second_openai_assistant(first,
            regulations_hint='REGULATIONS LINK: '+(regulations_url or '(empty)'), trilingual=True,request_budget=budget)
        try:
            result = validate_cleaned_result(first, cleaned)
            break
        except ValueError as exc:
            error = exc
    if result is None:
        raise ValueError('Не получены полные PT/EN/ES версии: '+str(error))
    result = normalize_spanish_kit_label(result, row.get('CATEGORY', ''))
    updates = {}
    for lang, suffix in SUFFIXES.items():
        title = result['title'+suffix]
        if input_title.startswith('TEST ') and not title.startswith('TEST '):
            title = 'TEST '+title
        updates[column('title',lang)] = title
        for key in FIELDS:
            value = result[key+suffix]
            if key == 'org_info':
                value = m._append_cancellation_block(value, result['cancellation'+suffix], lang)
            updates[column(key,lang)] = value
    generated = dict(row, **updates)
    for lang in LANGUAGES:
        validate_translation(content(generated,lang),content(generated,'en'))
    retain_existing_content(config, row, updates, result)
    if not m.SKIP_IMAGE:
        image = m.generate_image(result['image_prompt'])
        if not image:
            raise ValueError('Не удалось сгенерировать обложку; проверьте доступ модели изображений или SKIP_IMAGE')
        updates.update({'IMAGE URL': image.get('url', ''), 'IMAGE ID': image.get('id') or ''})
    updates.update({k: v for k, v in {'ORGANIZER NAME': result.get('organizer_name', ''),
        'ORGANIZER EMAIL': m._extract_valid_emails(result.get('organizer_email', ''))}.items() if k in headers})
    write(updates)

    row['RF_MUNICIPALITY_NAME'] = m.resolve_municipality(row.get('LOCATION (CITY)', '')) if country.code == 'pt' else ''
    deadline, errors = m.parse_datetime(row.get('REGISTRATION DEADLINE', ''))
    if errors:
        raise ValueError('Registration deadline: ' + str(errors))
    row['RF_REGISTRATION_DEADLINE'] = deadline or ''
    row['extra_categories'] = []
    for _, variation in block:
        if variation.get('CATEGORY'):
            for item in (m.parse_subcategory_values(variation.get('SUBCATEGORY')) or [None]):
                pair = (variation['CATEGORY'], item)
                if pair not in row['extra_categories']:
                    row['extra_categories'].append(pair)
    catalog = label_catalog(block)
    config['_import_jwt'] = auth_token(config)
    term_specs = []
    attr_ids = {}
    pairs = [('Distance', 'DISTANCE'), ('Team', 'TEAM'), ('Type', 'TYPE'), ('License', 'LICENSE'),
             ('Race Start Date', 'RACE START DATE'), ('Race Start Time', 'RACE START TIME')]
    for _, variation in block:
        for name, col in pairs + ([(variation['ATTRIBUTE'], 'VALUE')] if variation.get('ATTRIBUTE') and variation.get('VALUE') else []):
            value = str(variation.get(col) or '').strip()
            if value and (name, value) not in [(s[0], s[1]) for s in term_specs]:
                term_specs.append((name, value, catalog.get(value) or known_labels(value) or dict.fromkeys(LANGUAGES, value)))
                if name not in attr_ids:
                    attr_ids[name] = attribute_id(name)
    terms = ensure_terms(config, term_specs, attr_ids)
    entries = {}
    for lang in LANGUAGES:
        entries[lang] = []
        for row_index, variation in block:
            attrs = []
            current_pairs = list(pairs)
            if variation.get('ATTRIBUTE') and variation.get('VALUE'):
                current_pairs.append((variation['ATTRIBUTE'], 'VALUE'))
            # Дистанция завершает подпись варианта; прочие атрибуты сохраняют порядок.
            current_pairs.sort(key=lambda pair: pair[1] == 'DISTANCE')
            for name, col in current_pairs:
                value = variation.get(col)
                if value:
                    label = terms[(name, str(value).strip())][lang]['name']
                    attrs.append({'name': name, 'option': label, 'id': attr_ids[name], 'term_id': terms[(name, str(value).strip())][lang]['id']})
            schedule, errors = m.parse_price_changes(variation.get('PRICE CHANGES', ''))
            if errors:
                raise ValueError('Price schedule: ' + str(errors))
            entries[lang].append({'row_index': row_index, 'existing_variation_id': variation.get('WP VARIATION ID ' + lang.upper(), ''),
                'regular_price': str(variation.get('PRICE') if variation.get('PRICE') is not None else '').strip(), 'attributes': attrs, 'price_schedule': schedule, '_RF_ROW_UUID': variation.get('_RF_ROW_UUID'), '_RF_IMPORT_SCOPE': row.get('_RF_IMPORT_SCOPE')})
        # Повторяющиеся исходные строки допустимы: связь сохраняется по строке и ID.
        # Разные исходные параметры перевод всё ещё не должен склеивать в один вариант.
        localized = {}
        for entry, (_, original) in zip(entries[lang], block):
            signature = tuple(sorted((a['name'], a['option']) for a in entry['attributes']))
            source = tuple(str(original.get(k) or '').strip().casefold() for k in
                           ('DISTANCE', 'TEAM', 'TYPE', 'LICENSE', 'RACE START DATE', 'RACE START TIME', 'ATTRIBUTE', 'VALUE'))
            if signature in localized and localized[signature] != source:
                raise ValueError('Перевод сделал варианты неразличимыми: ' + lang)
            localized[signature] = source
    # При возобновлении связываем сохранённые варианты до сохранения родителя WCML.
    for row_index, variation in block:
        source_id = variation.get('WP VARIATION ID ' + native.upper())
        for lang in LANGUAGES:
            target_id = variation.get('WP VARIATION ID ' + lang.upper())
            if lang != native and source_id and target_id:
                link_variations(config, source_id, target_id, lang, allow_missing=True)
    from sheet_event import assert_current
    assert_current()
    ids = {}
    # Все родительские записи обновляются до окончательной сверки вариаций WPML.
    for lang in (native, 'en', third):
        profile = CountryProfile(country.code, country.country, lang)
        token = activate_profile(profile)
        try:
            data = dict(row)
            data['_RF_PRESERVED_ACF_FIELDS'] = row.get('_RF_PRESERVED_ACF_FIELDS', {}).get(lang, [])
            for key in ('title', *FIELDS):
                data['RACE NAME (PT)' if key == 'title' else FIELDS[key] + ' (PT)'] = row[column(key, lang)]
            data['CATEGORY_IDS_PT'] = [{'id': cid} for cid in row['_RF_CATEGORY_PLAN']['ids'][lang]]
            def checkpoint(pid):
                write({'WP PRODUCT ID ' + lang.upper(): pid})
            existing = row.get('WP PRODUCT ID ' + lang.upper())
            if lang != native:
                existing = ensure_translation(config, ids[native], lang, existing)
                checkpoint(existing)
            pid = m.create_product_pt_primary(data, existing_product_id=existing or None, on_created=checkpoint)
            if not pid:
                raise ValueError('Не получен ID версии ' + lang)
            checkpoint(pid)
            ids[lang] = pid
            write_content(pid, data)
            apply_options(config, {lang: pid}, entries)
        finally:
            reset_profile(token)
    mappings = {}
    for lang in (native, 'en', third):
        assert_current()
        mapping = m.sync_variations_by_ids(ids[lang], entries[lang], lang=lang)
        mappings[lang] = mapping
        m.reapply_price_schedules(ids[lang], entries[lang], lang=lang, variation_ids=mapping)
        for row_index, vid in mapping.items():
            write({'WP VARIATION ID ' + lang.upper(): vid}, row_index)
    for row_index, source_id in mappings[native].items():
        for lang in LANGUAGES:
            if lang != native:
                link_variations(config, source_id, mappings[lang][row_index], lang)
    apply_options(config, ids, entries, mappings)
    finalize_prices(config, ids, mappings)
    verify_publication(config, ids, row, entries, mappings, attr_ids, require_published=False)
    verify_categories(config, row['_RF_CATEGORY_PLAN'], ids)
    products = read_imported_products(config, ids)
    incomplete = str(row.get('STATUS') or '').lower() == m.STATUS_REVISED_INCOMPLETE.lower()
    updates = {'LINK RACEFINDER': products[native].get('permalink', ''), 'NOTE': '; '.join(row.get('_RF_IMPORT_WARNINGS', []))}
    if incomplete:
        updates['WEBSITE SNAPSHOT HASH'] = m.compute_website_hash(row.get('WEBSITE', ''))[0]
    write(updates)
    write({'STATUS': m.STATUS_PUBLISHED_INCOMPLETE if incomplete else m.STATUS_PUBLISHED})
    logging.info('Трёхъязычная обработка завершена: ID=%s products=%s', row.get('ID'), ids)


def preflight_dictionary(config, block):
    """Проверяем только известные значения до платной генерации, без записи в WP."""
    specs = []
    for _, row in block:
        name, value = row.get('ATTRIBUTE'), row.get('VALUE')
        labels = known_labels(value) if value else None
        if name and labels and (name, labels) not in specs:
            specs.append((name, labels))
    if not specs:
        return
    from _5_taxonomy_and_attributes import _list_all_attributes
    attributes = {a['name'].casefold(): a['id'] for a in _list_all_attributes()}
    items = [{'attribute_id': attributes[name.casefold()], 'labels': labels}
             for name, labels in specs if name.casefold() in attributes]
    if not items:
        return
    config['_import_jwt'] = auth_token(config)
    response = requests.post(config['wp_url'].rstrip('/') + '/wp-json/custom-api/v1/ensure-import-terms/',
        headers={'Authorization': 'Bearer ' + config['_import_jwt']},
        json={'items': items, 'verify_only': True}, timeout=45)
    if response.status_code >= 400:
        detail = response.json()
        raise ValueError('Справочник до генерации: ' + str(detail.get('code', response.status_code)) + ' — ' + str(detail.get('message', '')))
    if not response.json().get('verified'):
        raise ValueError('WordPress не подтвердил предварительную проверку справочника')
