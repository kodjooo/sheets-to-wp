"""Устойчивая идентичность импорта независимо от записанного в таблицу ID."""
import hashlib
import json
import time
import requests


def identity_key(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def identity_request(config, key, language, *, kind='product', parent_id=0,
                     existing_id=0, payload=None, row_uuid=None, origin_id=0):
    from _3_create_product import get_jwt_token
    token = config.get('_import_jwt') or get_jwt_token()
    body = dict(key=key, language=language, kind=kind, parent_id=int(parent_id),
                existing_id=int(existing_id or 0), mode='create' if payload is not None else 'lookup')
    if origin_id:
        body['origin_id'] = int(origin_id)
    if payload is not None:
        body['payload'] = payload
    if row_uuid:
        body['row_uuid'] = row_uuid
    # Повторяется один и тот же ключ: потерянный ответ не создаёт второй post.
    for attempt in range(3):
        try:
            response = requests.post(config['wp_url'].rstrip('/') + '/wp-json/custom-api/v1/import-identity/',
                headers={'Authorization': 'Bearer ' + token}, json=body, timeout=90)
            if response.status_code >= 500:
                response.raise_for_status()
            if response.status_code >= 400:
                try:
                    detail = response.json().get('message', '')
                except ValueError:
                    detail = ''
                raise ValueError('WordPress import identity rejected: ' + detail)
            result = response.json()
            if result.get('language') != language or int(result.get('parent_id') or 0) != int(parent_id):
                raise ValueError('WordPress returned a different import language or parent')
            return result.get('id')
        except (requests.RequestException, ValueError) as error:
            # Ошибки владения и языка повторять нельзя.
            if isinstance(error, ValueError) or attempt == 2:
                raise
            time.sleep(attempt + 1)
