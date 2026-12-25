from woocommerce import API
import json
import logging
import time

from _1_google_loader import load_config
config = load_config()

wcapi = API(
    url=config["wp_url"],
    consumer_key=config["consumer_key"],
    consumer_secret=config["consumer_secret"],
    version="wc/v3",
    timeout=float(config.get("wcapi_timeout_sec", 20))
)

def _wcapi_request_with_retry(method: str, endpoint: str, payload: dict | None = None):
    max_attempts = int(config.get("wcapi_max_attempts", 4))
    base_delay = float(config.get("wcapi_base_delay_sec", 1.5))
    last_err = None
    for attempt in range(1, max_attempts + 1):
        try:
            if method == "GET":
                return wcapi.get(endpoint)
            if method == "POST":
                return wcapi.post(endpoint, payload)
            if method == "PUT":
                return wcapi.put(endpoint, payload)
            if method == "DELETE":
                return wcapi.delete(endpoint, params=payload or {})
            raise ValueError(f"Неизвестный метод запроса: {method}")
        except Exception as exc:
            last_err = exc
            if attempt < max_attempts:
                delay = base_delay * (2 ** (attempt - 1))
                logging.warning(
                    "⚠️ Ошибка запроса WooCommerce %s %s (попытка %s/%s): %s",
                    method,
                    endpoint,
                    attempt,
                    max_attempts,
                    exc
                )
                logging.info("⏳ Повтор через %.1f сек...", delay)
                time.sleep(delay)
    raise last_err


def _as_int(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _norm_text(value):
    if value is None:
        return ""
    return str(value).strip()


def _norm_key(value):
    return _norm_text(value).casefold()


def _load_all_variations(product_id, lang: str | None = None):
    items = []
    page = 1
    while True:
        endpoint = f"products/{product_id}/variations?per_page=100&page={page}"
        if lang:
            endpoint += f"&lang={lang}"
        response = _wcapi_request_with_retry("GET", endpoint)
        response.raise_for_status()
        batch = response.json() or []
        if not batch:
            break
        items.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return items


def _build_product_attr_map(product_id):
    response = _wcapi_request_with_retry("GET", f"products/{product_id}")
    response.raise_for_status()
    product = response.json() or {}
    product_attributes = product.get("attributes", [])
    mapping = {}
    for attr in product_attributes:
        if "id" not in attr:
            continue
        attr_id = _as_int(attr.get("id"))
        if not attr_id:
            continue
        raw_name = _norm_text(attr.get("name"))
        if not raw_name:
            continue
        mapping[raw_name] = attr_id
        mapping[_norm_key(raw_name)] = attr_id
    # Add stable slug/name aliases from global attribute registry (language-agnostic).
    try:
        global_attrs = _wcapi_request_with_retry("GET", "products/attributes?per_page=100&page=1").json() or []
        for item in global_attrs:
            attr_id = _as_int(item.get("id"))
            if not attr_id:
                continue
            slug = _norm_text(item.get("slug"))
            if slug:
                mapping[slug] = attr_id
                mapping[_norm_key(slug)] = attr_id
                if slug.startswith("pa_"):
                    base = slug[3:]
                    mapping[base] = attr_id
                    mapping[_norm_key(base)] = attr_id
                    mapping[base.replace("-", " ")] = attr_id
                    mapping[_norm_key(base.replace("-", " "))] = attr_id
            name = _norm_text(item.get("name"))
            if name:
                mapping[name] = attr_id
                mapping[_norm_key(name)] = attr_id
    except Exception as exc:
        logging.warning("⚠️ Не удалось обогатить карту атрибутов из global registry: %s", exc)
    return mapping


def _build_payload(entry, attr_name_to_id):
    attrs_for_api = []
    for attr in entry.get("attributes", []):
        name = _norm_text(attr.get("name"))
        option = _norm_text(attr.get("option"))
        if not name or not option:
            continue
        attr_id = attr_name_to_id.get(name) or attr_name_to_id.get(_norm_key(name))
        if attr.get('id') and int(attr['id']) != attr_id:
            raise ValueError('Атрибут варианта не назначен родителю: ' + name)
        if not attr_id:
            logging.warning("⚠️ Атрибут '%s' не найден у продукта, пропускаем в вариации.", name)
            continue
        attrs_for_api.append({"id": attr_id, "option": option})
    return {
        "regular_price": str(entry.get("regular_price", "0")),
        "attributes": attrs_for_api,
    }


def _normalize_payload(payload):
    attrs = payload.get("attributes", [])
    attrs_norm = sorted(
        (int(attr.get("id", 0)), _norm_text(attr.get("option")))
        for attr in attrs
        if attr.get("id")
    )
    return {
        "regular_price": _norm_text(payload.get("regular_price")),
        "attributes": attrs_norm,
    }


def _normalize_existing_variation(variation):
    attrs = []
    for attr in variation.get("attributes", []):
        attr_id = _as_int(attr.get("id"))
        if not attr_id:
            continue
        attrs.append((attr_id, _norm_text(attr.get("option"))))
    return {
        "regular_price": _norm_text(variation.get("regular_price")),
        "attributes": sorted(attrs),
    }


def sync_variations_by_ids(product_id, variation_entries, lang: str | None = None):
    """
    Полная синхронизация вариаций продукта:
    - update существующих по existing_variation_id,
    - create для отсутствующих,
    - delete всех лишних в WP.

    variation_entries: список dict:
    {
      "row_index": int,
      "existing_variation_id": str|int|None,
      "regular_price": str,
      "attributes": [{"name": "...", "option": "..."}]
    }
    """
    attr_name_to_id = _build_product_attr_map(product_id)
    existing_variations = _load_all_variations(product_id, lang=lang)
    existing_by_id = {
        int(v["id"]): v
        for v in existing_variations
        if v.get("id") is not None
    }
    existing_norm_to_ids = {}
    for variation_id, variation in existing_by_id.items():
        norm = _normalize_existing_variation(variation)
        existing_norm_to_ids.setdefault(
            (norm["regular_price"], tuple(norm["attributes"])),
            []
        ).append(variation_id)

    row_to_variation_id = {}
    kept_ids = set()
    # ID определяет личность варианта; цена и атрибуты могут законно измениться.
    explicit_ids = []
    for entry in variation_entries:
        value = _norm_text(entry.get('existing_variation_id'))
        if not value:
            continue
        if not value.isdigit() or int(value) <= 0:
            raise ValueError('Invalid WP variation ID at row ' + str(entry.get('row_index')))
        vid = int(value)
        if vid not in existing_by_id:
            raise ValueError(f'Saved variation ID {vid} does not belong to product {product_id} or cannot be verified')
        item = existing_by_id[vid]
        if (lang and item.get('lang') and item['lang'] != lang) or (item.get('parent_id') and int(item['parent_id']) != int(product_id)):
            raise ValueError(f'Saved variation ID {vid} belongs to another product or language')
        explicit_ids.append(vid)
    if len(explicit_ids) != len(set(explicit_ids)):
        raise ValueError('The same WP variation ID is assigned to multiple spreadsheet rows')
    reserved_ids = set(explicit_ids)

    for entry in variation_entries:
        row_index = entry.get("row_index")
        payload = _build_payload(entry, attr_name_to_id)
        desired_norm = _normalize_payload(payload)
        desired_key = (desired_norm["regular_price"], tuple(desired_norm["attributes"]))
        existing_id = _as_int(entry.get("existing_variation_id"))
        if existing_id and entry.get('_RF_IMPORT_SCOPE'):
            saved_uuid = next((v.get('value') for v in existing_by_id[existing_id].get('meta_data', [])
                               if v.get('key') == '_rf_import_row_uuid_v1'), None)
            if saved_uuid:
                entry['_RF_ROW_UUID'] = saved_uuid
            from import_identity import identity_key, identity_request
            key = identity_key(entry['_RF_IMPORT_SCOPE'], 'variation', entry['_RF_ROW_UUID'], lang, int(product_id))
            bound = identity_request(config, key, lang, kind='variation', parent_id=product_id,
                existing_id=existing_id, row_uuid=entry['_RF_ROW_UUID'])
            if int(bound or 0) != existing_id:
                raise ValueError('Saved variation identity was not confirmed')

        if existing_id:
            # В LEGACY пустая исходная цена не стирает уже внесённую на сайте.
            if entry.get('_RF_KEEP_EMPTY_PRICE') and payload.get('regular_price') == '':
                payload['regular_price'] = existing_by_id[existing_id].get('regular_price', '')
                desired_norm = _normalize_payload(payload)
            current_norm = _normalize_existing_variation(existing_by_id[existing_id])
            if current_norm != desired_norm:
                endpoint = f"products/{product_id}/variations/{existing_id}"
                if lang:
                    endpoint += f"?lang={lang}"
                response = _wcapi_request_with_retry("PUT", endpoint, payload)
                response.raise_for_status()
                logging.info("♻️ Вариация обновлена: product=%s variation=%s", product_id, existing_id)
            final_id = existing_id
        else:
            # Для пустого/битого ID из таблицы сначала пробуем найти вариацию по фактическим данным.
            matched_ids = [vid for vid in existing_norm_to_ids.get(desired_key, []) if vid not in kept_ids and vid not in reserved_ids]
            if len(matched_ids) == 1 and not entry.get('_RF_ROW_UUID'):
                final_id = matched_ids[0]
                logging.info("🔁 Найдена существующая вариация по ключу: product=%s variation=%s", product_id, final_id)
            else:
                endpoint = f"products/{product_id}/variations"
                if lang:
                    endpoint += f"?lang={lang}"
                if entry.get('_RF_IMPORT_SCOPE') and entry.get('_RF_ROW_UUID'):
                    from import_identity import identity_key, identity_request
                    key = identity_key(entry['_RF_IMPORT_SCOPE'], 'variation', entry['_RF_ROW_UUID'], lang, int(product_id))
                    created_id = identity_request(config, key, lang, kind='variation', parent_id=product_id,
                        payload=payload, row_uuid=entry['_RF_ROW_UUID'])
                    updated = _wcapi_request_with_retry('PUT', f'products/{product_id}/variations/{created_id}?lang={lang}', payload)
                    updated.raise_for_status()
                else:
                    response = _wcapi_request_with_retry("POST", endpoint, payload)
                    response.raise_for_status()
                    body = response.json() or {}
                    created_id = body.get("id")
                if not created_id:
                    raise RuntimeError(f"Не удалось получить ID созданной вариации (product_id={product_id})")
                final_id = int(created_id)
                logging.info("✅ Вариация создана или восстановлена: product=%s variation=%s", product_id, final_id)

        # Scheduled price changes (плагин miss-events, уровень вариации).
        # Отдельный идемпотентный PUT: гарантирует применение расписания даже
        # когда вариация не менялась по цене/атрибутам (базовая цена та же, а
        # расписание клиент отредактировал) и dedup выше пропустил бы запись.
        price_schedule = entry.get("price_schedule")
        # Как в прежнем импорте: пустое поле не удаляет расписание на сайте.
        if price_schedule:
            endpoint = f"products/{product_id}/variations/{final_id}"
            if lang:
                endpoint += f"?lang={lang}"
            resp = _wcapi_request_with_retry(
                "PUT", endpoint, {"miss_events": {"price_schedule": price_schedule}}
            )
            resp.raise_for_status()
            logging.info(
                "🗓 price_schedule применён: variation=%s (%d записей)",
                final_id, len(price_schedule)
            )

        if row_index is not None:
            row_to_variation_id[row_index] = final_id
        kept_ids.add(final_id)

    from sheet_event import assert_current
    assert_current()
    stale_ids = sorted(set(existing_by_id.keys()) - kept_ids)
    for variation_id in stale_ids:
        endpoint = f"products/{product_id}/variations/{variation_id}"
        if lang:
            endpoint += f"?lang={lang}"
        response = _wcapi_request_with_retry("DELETE", endpoint, {"force": True})
        response.raise_for_status()
        logging.info("🗑️ Вариация удалена: product=%s variation=%s", product_id, variation_id)

    return row_to_variation_id


def _option_signature(attributes):
    """Набор значений атрибутов вариации — устойчивый ключ для сопоставления
    вариаций между строками таблицы и фактическими объектами в WC/WPML."""
    return frozenset(
        _norm_text(a.get("option"))
        for a in (attributes or [])
        if _norm_text(a.get("option"))
    )


def reapply_price_schedules(product_id, variation_entries, lang: str | None = None, variation_ids=None):
    """Идемпотентно проставляет miss_events.price_schedule на ТЕКУЩИЕ вариации
    продукта, матча по набору значений атрибутов (а не по устаревшим ID из прохода).

    Для PT (оригинал) это надёжно фиксирует расписание на финальном наборе вариаций.

    ВАЖНО про EN-перевод: WPML пересоздаёт вариации перевода АСИНХРОННО (на shutdown
    запроса, менявшего PT) и не связывает их с оригиналом, поэтому запись сюда может
    быть затёрта, а fallback плагина (get_meta_with_fallback) не резолвит вариацию на
    PT. Полноценное scheduled-pricing на EN-фронте этим способом не гарантируется —
    см. docs/architecture.md (известное ограничение)."""
    if not any(entry.get('price_schedule') for entry in variation_entries):
        return
    if variation_ids is not None:
        # У одинаковых вариантов расписания различаются по ID строки, а не по атрибутам.
        current = {int(v['id']) for v in _load_all_variations(product_id, lang=lang)}
        ids = list(variation_ids.values())
        if set(variation_ids) != {entry.get('row_index') for entry in variation_entries} or len(ids) != len(set(ids)) or any(int(vid) not in current for vid in ids):
            raise ValueError('Неверные ID вариантов при закреплении расписаний')
        for entry in variation_entries:
            vid = variation_ids.get(entry.get('row_index'))
            if not vid:
                raise ValueError('Нет ID строки при закреплении расписания')
            schedule = entry.get('price_schedule')
            if not schedule:
                continue
            endpoint = f'products/{product_id}/variations/{vid}'
            if lang:
                endpoint += f'?lang={lang}'
            response = _wcapi_request_with_retry('PUT', endpoint, {'miss_events': {'price_schedule': schedule}})
            response.raise_for_status()
        return
    wanted = {}
    for entry in variation_entries:
        schedule = entry.get("price_schedule")
        if schedule:
            wanted[_option_signature(entry.get("attributes", []))] = schedule
    if not wanted:
        return

    for variation in _load_all_variations(product_id, lang=lang):
        schedule = wanted.get(_option_signature(variation.get("attributes", [])))
        if not schedule:
            continue
        variation_id = variation.get("id")
        endpoint = f"products/{product_id}/variations/{variation_id}"
        if lang:
            endpoint += f"?lang={lang}"
        resp = _wcapi_request_with_retry(
            "PUT", endpoint, {"miss_events": {"price_schedule": schedule}}
        )
        resp.raise_for_status()
        logging.info(
            "🗓 price_schedule применён: product=%s variation=%s (%d записей)",
            product_id, variation_id, len(schedule)
        )


def create_variations(product_id, variation_data_list):
    """
    Создаёт вариации для variable-продукта.
    variation_data_list - список словарей с ключами:
    - regular_price (str)
    - attributes (list of dict) с ключами name и option, например:
      [{"name": "Type", "option": "Road Running"}, {"name": "Distance", "option": "10 km"}]
    """

    # Получаем список атрибутов продукта (чтобы взять их id)
    response = _wcapi_request_with_retry("GET", f"products/{product_id}")
    product = response.json()
    product_attributes = product.get("attributes", [])

    def _norm_text(value):
        if value is None:
            return ""
        return str(value).strip()

    # Создаём словарь для быстрого поиска id атрибута по имени.
    # Нормализуем ключ, чтобы "Running " и "Running" считались одним атрибутом.
    attr_name_to_id = {
        _norm_text(attr.get("name")): attr["id"]
        for attr in product_attributes
        if "id" in attr and _norm_text(attr.get("name"))
    }

    # Получаем уже существующие вариации
    existing_response = _wcapi_request_with_retry("GET", f"products/{product_id}/variations")
    existing_response.raise_for_status()
    existing_variations = existing_response.json()

    # Собираем множество уже существующих комбинаций атрибутов
    existing_combinations = set()
    for variation in existing_variations:
        combo = tuple(
            sorted(
                (_norm_text(attr.get("name")), _norm_text(attr.get("option")))
                for attr in variation.get("attributes", [])
                if _norm_text(attr.get("name")) and _norm_text(attr.get("option"))
            )
        )
        existing_combinations.add(combo)

    for var_data in variation_data_list:
        attrs_for_api = []
        # Проверка на дубликат
        combo_key = tuple(
            sorted(
                (_norm_text(attr.get("name")), _norm_text(attr.get("option")))
                for attr in var_data.get("attributes", [])
                if _norm_text(attr.get("name")) and _norm_text(attr.get("option"))
            )
        )
        if combo_key in existing_combinations:
            print(f"⚠️ Вариация уже существует, пропускаем: {combo_key}")
            continue

        for attr in var_data.get("attributes", []):
            name = _norm_text(attr.get("name"))
            option = _norm_text(attr.get("option"))

            if not name or not option:
                continue

            attr_id = attr_name_to_id.get(name)
            if not attr_id:
                print(f"⚠️ Атрибут с именем '{name}' не найден у продукта ID={product_id}, пропускаем.")
                continue

            attrs_for_api.append({
                "id": attr_id,
                "option": option
            })

        payload = {
            "regular_price": var_data.get("regular_price", "0"),
            "attributes": attrs_for_api
        }

        try:
            logging.debug(f"📤 Отправка вариации для товара {product_id}: {json.dumps(payload, ensure_ascii=False)}")
            res = _wcapi_request_with_retry("POST", f"products/{product_id}/variations", payload)
            res.raise_for_status()
            logging.debug(f"📥 Ответ WooCommerce: {res.status_code} — {res.text}")
            print("✅ Вариация создана:", payload)
        except Exception as e:
            print(f"❌ Ошибка создания вариации для продукта {product_id}:", e, res.text if 'res' in locals() else "")
