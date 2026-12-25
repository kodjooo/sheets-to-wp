"""Старый двухъязычный поток сохраняет и проверяет ID до изменения карточек."""
import requests
from country_profile import active_profile
from import_identity import identity_key, identity_request


def event_rows(index, row, following):
    block = [(index, row)]
    for number, child in following:
        if any(str(child.get(k) or '').strip() for k in ('ID', 'STATUS', 'RACE NAME', 'RACE NAME (PT)', 'RACE NAME (ES)')):
            break
        if child.get('DISTANCE') or child.get('ATTRIBUTE'):
            block.append((number, child))
    return block


def _id(value):
    raw = str(value or '').strip()
    if raw and (not raw.isdigit() or int(raw) <= 0):
        raise ValueError('Saved WordPress ID must be a positive integer')
    return int(raw) if raw else 0


def read_saved_records(config, ids):
    from _3_create_product import get_jwt_token
    result = {}
    values = sorted(set(ids) - {0})
    for offset in range(0, len(values), 100):
        response = requests.get(config['wp_url'].rstrip('/') + '/wp-json/custom-api/v1/import-saved-records/',
            headers={'Authorization': 'Bearer ' + get_jwt_token()},
            params={'ids': ','.join(map(str, values[offset:offset + 100]))}, timeout=45)
        response.raise_for_status()
        for record in response.json()['records']:
            result[int(record['id'])] = record
    return result


def prepare_legacy(config, index, row, following, write):
    """Восстанавливает родителей только по точным ID вариантов, без поиска по названию."""
    native = active_profile().language
    languages = (native, 'en')
    block = event_rows(index, row, following)
    products = {lang: _id(row.get('WP PRODUCT ID ' + lang.upper())) for lang in languages}
    variations = {lang: [_id(r.get('WP VARIATION ID ' + lang.upper())) for _, r in block] for lang in languages}
    for lang, ids in variations.items():
        known = [i for i in ids if i]
        if len(known) != len(set(known)):
            raise ValueError('Saved variation ID is repeated in several rows: ' + lang)
    records = read_saved_records(config, [*products.values(), *(i for ids in variations.values() for i in ids)])
    for lang in languages:
        owners = set()
        for vid in variations[lang]:
            if not vid:
                continue
            record = records.get(vid, {})
            if record.get('type') != 'product_variation' or record.get('language') != lang or record.get('status') in ('trash', 'auto-draft'):
                raise ValueError('Saved variation has an invalid owner, language or status: ' + str(vid))
            owners.add(int(record['parent_id']))
        if len(owners) > 1 or owners and products[lang] and products[lang] not in owners:
            raise ValueError('Saved variation IDs belong to a different product: ' + lang)
        if owners:
            products[lang] = next(iter(owners))
    known_groups = {records[pid]['translation_group'] for pid in products.values() if pid and pid in records}
    for lang in languages:
        if not products[lang] and known_groups:
            peers = [r for r in records.values() if r['type'] == 'product' and r['language'] == lang
                     and r['translation_group'] in known_groups and r['status'] not in ('trash', 'auto-draft')]
            if len(peers) > 1:
                raise ValueError('Several products share the saved translation language: ' + lang)
            if peers:
                products[lang] = int(peers[0]['id'])
    # Родители входят в ответ вместе с вариантами, поэтому не нужны догадки по именам.
    for lang in languages:
        pid = products[lang]
        if pid:
            record = records.get(pid, {})
            if record.get('type') != 'product' or record.get('language') != lang or not record.get('translation_group') or record.get('status') in ('trash', 'auto-draft'):
                raise ValueError('Saved product has an invalid language or status: ' + str(pid))
    groups = {records[pid]['translation_group'] for pid in products.values() if pid}
    if len(groups) > 1:
        raise ValueError('Saved products belong to different translation groups')
    scope = row.get('_RF_IMPORT_SCOPE')
    for lang in languages:
        if scope:
            known = identity_request(config, identity_key(scope, 'product', lang), lang,
                existing_id=products[lang], origin_id=products[native] if lang != native else 0)
            if known:
                products[lang] = int(known)
    updates = {'WP PRODUCT ID ' + lang.upper(): pid for lang, pid in products.items()
               if pid and str(row.get('WP PRODUCT ID ' + lang.upper()) or '') != str(pid)}
    if updates:
        write(updates)
        row.update(updates)
    # До сохранения родителей связываем известные пары: WCML не должен клонировать их заново.
    from trilingual_import import link_variations
    for pos in range(len(block)):
        if variations[native][pos] and variations['en'][pos]:
            link_variations(config, variations[native][pos], variations['en'][pos], 'en')
    if scope:
        row['_RF_IMPORT_KEY'] = identity_key(scope, 'product', native)
    return block


def ensure_legacy_english(config, row, original_id, write):
    from trilingual_import import ensure_translation
    saved = _id(row.get('WP PRODUCT ID EN'))
    translated = ensure_translation(config, original_id, 'en', saved or None, scheme='LEGACY')
    write({'WP PRODUCT ID EN': translated})
    row['WP PRODUCT ID EN'] = translated
    return translated


def verify_legacy(config, ids, mappings):
    from _3_create_product import get_jwt_token
    from trilingual_import import finalize_prices, read_imported_products
    products = read_imported_products(config, ids)
    for lang, product in products.items():
        if product.get('lang') != lang or set(map(int, product.get('variations', []))) != set(mappings[lang].values()):
            raise ValueError('Legacy product has unexpected variations or language: ' + lang)
    finalize_prices(dict(config, _import_jwt=get_jwt_token()), ids, mappings)
