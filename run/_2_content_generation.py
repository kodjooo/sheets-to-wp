from country_profile import active_profile, localized_prompt
import json
import logging
import os
import re
import time
import base64
from io import BytesIO
import requests
from urllib.parse import urlparse
import openai
from bs4 import BeautifulSoup
from PyPDF2 import PdfReader
from PIL import Image
from openai import OpenAI
from _1_google_loader import load_config, get_logger
from _3_create_product import get_jwt_token
from translation_prompt import build_translation_messages
from url_utils import normalize_http_url
from source_http import source_headers, validate_source_response
from source_content import extract_spanish_card
from joint_content import content_prompt, joint_response_format

logger = get_logger()
config = load_config()
openai.api_key = config['openai_api_key']
OPENCAGE_API_KEY = config.get("opencage_api_key")
_OPENAI_CLIENT = OpenAI(max_retries=0)

def _parse_retry_delays(value: str | None) -> list[float]:
    if not value:
        return []
    delays = []
    for raw in value.split(","):
        item = raw.strip()
        if not item:
            continue
        try:
            delays.append(float(item))
        except ValueError:
            logger.warning("⚠️ Некорректное значение задержки ретрая: %s", item)
    return delays

def _build_request_headers(url: str = "") -> dict:
    user_agent = config.get("fetch_user_agent") or "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    return source_headers(url, {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,pt-PT;q=0.8,pt;q=0.7"
    })

def _parse_insecure_hosts(value: str | None) -> set[str]:
    if not value:
        return set()
    hosts = set()
    for raw in value.split(","):
        item = raw.strip().lower()
        if not item:
            continue
        hosts.add(item)
    return hosts

def _resolve_requests_verify(url: str):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    insecure_hosts = _parse_insecure_hosts(config.get("fetch_insecure_hosts"))
    if host and host in insecure_hosts:
        logger.warning("⚠️ Отключена SSL-проверка для хоста: %s", host)
        return False
    return os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("SSL_CERT_FILE") or True

def _fetch_with_retries(url: str):
    delays = _parse_retry_delays(config.get("fetch_retry_delays_sec"))
    attempts = [0.0] + delays
    try:
        max_attempts = max(1, int(os.getenv("HTTP_FETCH_MAX_ATTEMPTS", str(len(attempts)))))
    except ValueError:
        max_attempts = len(attempts)
    attempts = attempts[:max_attempts]
    last_err = None
    for attempt_index, delay in enumerate(attempts, start=1):
        if delay:
            logger.info("⏳ Повторная попытка загрузки через %s сек...", delay)
            time.sleep(delay)
        try:
            verify = _resolve_requests_verify(url)
            response = requests.get(
                url,
                headers=_build_request_headers(url),
                timeout=20,
                verify=verify
            )
            response.raise_for_status()
            validate_source_response(url, response.text, response.headers)
            return response
        except Exception as exc:
            last_err = exc
            if isinstance(exc, getattr(requests, "HTTPError", ())) and exc.response is not None:
                if exc.response.status_code < 500 and exc.response.status_code not in (408, 429):
                    raise
            if isinstance(exc, ValueError):
                raise
            logger.warning(
                "⚠️ Ошибка загрузки из %s (попытка %s/%s): %s",
                url,
                attempt_index,
                len(attempts),
                exc
            )
    raise last_err


def _load_prompt_file(path: str) -> str:
    if not path:
        return ""

    full_path = path
    if not os.path.isabs(path):
        full_path = os.path.join(os.path.dirname(__file__), path)

    try:
        with open(full_path, "r", encoding="utf-8") as prompt_file:
            return prompt_file.read().strip()
    except FileNotFoundError:
        logger.error("❌ Не найден файл промпта: %s", full_path)
    except Exception as exc:
        logger.error("❌ Ошибка чтения промпта %s: %s", full_path, exc)
    return ""


def convert_google_drive_url(url):
    """
    Преобразует Google Drive ссылку в прямую ссылку для скачивания.
    Поддерживает формат: https://drive.google.com/file/d/FILE_ID/view
    Возвращает: https://drive.google.com/uc?export=download&id=FILE_ID
    """
    # Проверяем, является ли это ссылкой на Google Drive
    google_drive_pattern = r'https://drive\.google\.com/file/d/([a-zA-Z0-9_-]+)/'
    match = re.search(google_drive_pattern, url)
    
    if match:
        file_id = match.group(1)
        direct_url = f"https://drive.google.com/uc?export=download&id={file_id}"
        logger.info(f"🔗 Преобразована Google Drive ссылка: {url} → {direct_url}")
        return direct_url
    
    # Если это не Google Drive ссылка, возвращаем исходную
    return url


def decode_cloudflare_email(encoded: str) -> str:
    """Decode Cloudflare's browser-side email obfuscation when present."""
    try:
        raw = bytes.fromhex((encoded or "").strip())
        if len(raw) < 2:
            return ""
        key = raw[0]
        decoded = bytes(value ^ key for value in raw[1:]).decode("utf-8")
        return decoded if "@" in decoded else ""
    except (TypeError, ValueError, UnicodeDecodeError):
        return ""

def extract_text_from_url(url):
    try:
        # Преобразуем Google Drive ссылку в прямую ссылку, если необходимо
        normalized_url = normalize_http_url(url)
        if not normalized_url:
            logger.warning("⚠️ Пустой URL, пропускаем загрузку")
            return "", None
        direct_url = convert_google_drive_url(normalized_url)
        
        if direct_url.lower().endswith(".pdf") or "drive.google.com/uc?export=download" in direct_url:
            # Для PDF файлов (включая Google Drive)
            response = _fetch_with_retries(direct_url)
            
            # Проверяем, что получили именно PDF, а не HTML страницу (обёртка/ошибка)
            content_type = response.headers.get('content-type', '').lower()
            if 'text/html' in content_type and 'drive.google.com' in direct_url:
                logger.warning(f"⚠️ Google Drive файл может быть недоступен для публичного скачивания: {url}")
                logger.warning("⚠️ Убедитесь, что файл имеет публичный доступ")
                return "", None
            is_pdf_bytes = response.content[:5] == b"%PDF-"
            if 'text/html' in content_type or not is_pdf_bytes:
                logger.warning(
                    "⚠️ Ожидался PDF, но получен не-PDF контент (content-type=%s) для %s — пропускаем загрузку файла",
                    content_type,
                    url
                )
                return "", None
            
            pdf_path = "/tmp/temp.pdf"
            with open(pdf_path, "wb") as f:
                f.write(response.content)
            logger.info(f"📄 Обнаружен PDF: {url}")
            return "", pdf_path
        else:
            # Для обычных веб-страниц
            response = _fetch_with_retries(direct_url)
            soup = BeautifulSoup(response.text, 'html.parser')
            source_text = extract_spanish_card(direct_url, response.text)
            text = source_text if source_text is not None else soup.get_text(separator=' ', strip=True)
            protected_nodes = getattr(soup, "select", lambda _selector: [])("[data-cfemail]")
            protected_emails = {
                decode_cloudflare_email(tag.get("data-cfemail", ""))
                for tag in protected_nodes
            }
            protected_emails.discard("")
            if protected_emails:
                text = f"{text} Contact email: {', '.join(sorted(protected_emails))}"
            logger.info("🌐 Обработан сайт: %s", url)
            logger.debug(
                "🌐 Метаданные сайта: status=%s, content-type=%s, text_len=%s",
                response.status_code,
                response.headers.get("content-type", ""),
                len(text.strip())
            )
            return text.strip(), None
    except Exception as e:
        logger.error(f"❌ Ошибка загрузки из {url}: {e}")
        return "", None

def build_first_assistant_prompt(regulations_url: str, regulations_text: str, website_text: str) -> str:
    parts = []
    if regulations_url:
        parts.append(f"REGULATIONS LINK:\n{regulations_url}")
    if regulations_text:
        parts.append(f"REGULATIONS INFO:\n{regulations_text}")
    if website_text:
        parts.append(f"WEBSITE INFO:\n{website_text}")
    return "\n\n".join(parts).strip()

def source_parse_failures(website_url, website_text, regulations_url, regulations_text,
                          regulations_pdf_path, website_pdf_path=None):
    errors = []
    if website_url and not ((website_text or '').strip() or website_pdf_path):
        errors.append('WEBSITE parse failed')
    if regulations_url and not ((regulations_text or '').strip() or regulations_pdf_path):
        errors.append('REGULATIONS parse failed')
    return errors


def validate_source_texts(website_url, website_text, regulations_url, regulations_text,
                          regulations_pdf_path, website_pdf_path=None):
    # Достаточно одного прочитанного источника, но одна ссылка не является материалом.
    if (website_text or '').strip() or (regulations_text or '').strip() or regulations_pdf_path or website_pdf_path:
        return []
    return source_parse_failures(website_url, website_text, regulations_url, regulations_text,
                                 regulations_pdf_path, website_pdf_path) or ['No readable event source']


def normalize_regulations_link_block(payload: dict, regulations_url: str, trilingual=False) -> dict:
    if not isinstance(payload, dict) or not regulations_url:
        return payload
    link_html = (
        f'<strong><a class="" href="{regulations_url}" target="_new" rel="noopener">'
        "Regulation link ↗</a></strong>"
    )
    link_html_pt = (
        f'<strong><a class="" href="{regulations_url}" target="_new" rel="noopener">'
        + ("Reglamento ↗</a></strong>" if active_profile().code == "es" and not trilingual else "Regulamento ↗</a></strong>")
    )
    org_info = payload.get("org_info", "")
    if isinstance(org_info, str) and "Regulation link ↗" in org_info:
        lines = org_info.splitlines()
        for i, line in enumerate(lines):
            if "Regulation link ↗" in line:
                lines[i] = link_html
                break
        payload["org_info"] = "\n".join(lines)
    org_info_pt = payload.get("org_info_pt", "")
    primary_label = "Reglamento ↗" if active_profile().code == "es" and not trilingual else "Regulamento ↗"
    if isinstance(org_info_pt, str) and primary_label in org_info_pt:
        lines = org_info_pt.splitlines()
        for i, line in enumerate(lines):
            if primary_label in line:
                lines[i] = link_html_pt
                break
        payload["org_info_pt"] = "\n".join(lines)
    if trilingual:
        info = payload.get('org_info_es', '')
        es_link = link_html.replace('Regulation link ↗', 'Reglamento ↗')
        if isinstance(info, str):
            lines = info.splitlines()
            if lines and ('Reglamento ↗' in lines[0] or 'Regulation link ↗' in lines[0]):
                lines = lines[1:]
            payload['org_info_es'] = es_link + '\n\n' + '\n'.join(lines).strip()
    return payload

def translate_title_to_en(title: str) -> str:
    """
    Переводит заголовок с португальского на английский через GPT.
    """
    if not title:
        return ""
    try:
        response = openai.chat.completions.create(
            model="gpt-4o-mini",
            messages=[dict(m, content=localized_prompt(m["content"])) for m in build_translation_messages(title)],
            temperature=0.3
        )
        en_title = response.choices[0].message.content.strip()
        logger.info(f"🌍 Переведён заголовок (PT→EN): '{title}' → '{en_title}'")
        return en_title
    except Exception as e:
        logger.error(f"❌ Ошибка при переводе заголовка: {e}")
        return ""

def _budgeted_response(request_kwargs, request_budget=None):
    if request_budget is not None:
        request_budget.consume()
    return _OPENAI_CLIENT.responses.create(**request_kwargs)


def call_openai_assistant(text, file_ids=None, trilingual=False, request_budget=None, repair_policy=False):
    max_attempts = 1 if trilingual else 3
    for attempt in range(1, max_attempts + 1):
        try:
            model = config["openai_text_model"]
            system_prompt = content_prompt(_load_prompt_file(config["openai_system_prompt_file"]), trilingual)
            if repair_policy:
                system_prompt='Repair only the optional cancellation policy using the supplied source facts. Return the original-language confirmed policy quote as cancellation_source, or null when no policy is provided. If null, all three translations must be empty. Otherwise provide the same confirmed policy in English, European Portuguese and Spanish. Do not invent conditions or return absence-of-information boilerplate.'
            user_prompt = text

            logger.info("🤖 Отправка в OpenAI Responses API, модель: %s", model)
            if system_prompt:
                logger.debug("🧾 System промпт (до 10000 символов):\n%s", system_prompt[:10000])
            logger.debug("🧾 User промпт (до 40000 символов):\n%s", user_prompt[:40000])
            if file_ids:
                logger.info("📎 Файлы для OpenAI: %s", ", ".join(file_ids))

            user_content = [{"type": "input_text", "text": user_prompt[:40000]}]
            for file_id in file_ids or []:
                user_content.append({"type": "input_file", "file_id": file_id})

            input_payload = []
            if system_prompt:
                strict_note = ""
                if attempt > 1:
                    strict_note = "\n\nСТРОГО: Верни только валидный завершённый JSON без обрезанных строк, без текста вне JSON."
                input_payload.append(
                    {"role": "system", "content": [{"type": "input_text", "text": system_prompt + strict_note}]}
                )
            input_payload.append({"role": "user", "content": user_content})

            request_kwargs = {
                "model": model,
                "input": input_payload,
            }
            if trilingual:
                from joint_content import joint_policy_response_format
                request_kwargs['text'] = joint_policy_response_format() if repair_policy else joint_response_format()
            reasoning_effort = config.get("openai_text_reasoning_effort")
            if reasoning_effort:
                logger.info("🧠 Уровень размышления для текста: %s", reasoning_effort)
                request_kwargs["reasoning"] = {"effort": reasoning_effort}
            temperature = config.get("openai_text_temperature")
            if temperature:
                lowered_model = (model or "").lower()
                if lowered_model.startswith(("gpt-5", "o1")):
                    logger.info("🌡️ Температура для текста пропущена для модели: %s", model)
                else:
                    request_kwargs["temperature"] = float(temperature)
                    logger.info("🌡️ Температура для текста: %s", temperature)

            try:
                response = _budgeted_response(request_kwargs, request_budget)
            except Exception as e:
                message = str(e)
                if "Unsupported parameter: 'temperature'" in message and "temperature" in request_kwargs:
                    logger.warning("⚠️ Модель не поддерживает temperature, повторяем без неё.")
                    request_kwargs.pop("temperature", None)
                    response = _budgeted_response(request_kwargs, request_budget)
                else:
                    raise

            reply = response.output_text or ""
            try:
                return json.loads(reply)
            except json.JSONDecodeError:
                logger.error("❌ Ответ OpenAI не является JSON: %s", reply[:2000])
                if attempt == max_attempts:
                    raise ValueError("Ответ OpenAI не является JSON")
                continue

        except Exception as e:
            logger.error("❌ Ошибка OpenAI Responses API (попытка %s/%s): %s", attempt, max_attempts, e)
            if attempt == max_attempts:
                return None


def call_organizer_contacts_assistant(text, file_ids=None):
    """Extract only verified organizer contacts for the backfill workflow.

    This deliberately bypasses the normal two-stage content-generation flow:
    no descriptions, translations or images are requested.
    """
    max_attempts = 3
    prompt_path = os.getenv(
        "OPENAI_CONTACTS_PROMPT_FILE", "prompts/organizer_contacts_system.txt"
    )
    # The contacts backfill may use a stronger reasoning model than the
    # publishing pipeline. A separate model remains optional for deployments
    # that deliberately inherit the standard model.
    model = os.getenv("OPENAI_CONTACTS_MODEL", "").strip() or config["openai_text_model"]
    reasoning_effort = os.getenv("OPENAI_CONTACTS_REASONING_EFFORT", "").strip()
    try:
        timeout_seconds = max(1, float(os.getenv("OPENAI_CONTACTS_TIMEOUT_SECONDS", "90")))
    except ValueError:
        timeout_seconds = 90

    for attempt in range(1, max_attempts + 1):
        try:
            system_prompt = _load_prompt_file(prompt_path)
            user_content = [{"type": "input_text", "text": text[:40000]}]
            for file_id in file_ids or []:
                user_content.append({"type": "input_file", "file_id": file_id})

            input_payload = []
            if system_prompt:
                retry_note = ""
                if attempt > 1:
                    retry_note = "\n\nReturn only complete, valid JSON."
                input_payload.append(
                    {
                        "role": "system",
                        "content": [{"type": "input_text", "text": system_prompt + retry_note}],
                    }
                )
            input_payload.append({"role": "user", "content": user_content})

            logging.info("🤖 Contacts backfill: OpenAI model %s", model)
            request_kwargs = {
                "model": model,
                "input": input_payload,
                "timeout": timeout_seconds,
            }
            if reasoning_effort:
                logging.info("🧠 Contacts backfill reasoning effort: %s", reasoning_effort)
                request_kwargs["reasoning"] = {"effort": reasoning_effort}
            response = _OPENAI_CLIENT.responses.create(**request_kwargs)
            usage = getattr(response, "usage", None)
            if usage is not None:
                logging.info("Contacts response id=%s usage=%s", getattr(response, "id", ""), usage)
            reply = response.output_text or ""
            result = json.loads(reply)
            if not isinstance(result, dict):
                raise ValueError("Contacts response is not a JSON object")
            return result
        except Exception as exc:
            logging.error(
                "❌ Contacts backfill OpenAI error (attempt %s/%s): %s",
                attempt,
                max_attempts,
                exc,
            )
            if attempt == max_attempts:
                return None

def call_second_openai_assistant(first_result, regulations_hint: str | None = None, trilingual=False, request_budget=None):
    """
    Вызывает второй запрос OpenAI Responses API с результатом первого ассистента.
    """
    max_attempts = 1 if trilingual else 3
    for attempt in range(1, max_attempts + 1):
        try:
            model = config["openai_second_model"]
            system_prompt = content_prompt(_load_prompt_file(config["openai_second_system_prompt_file"]), trilingual)
            if isinstance(first_result, dict):
                text_content = json.dumps(first_result, ensure_ascii=False, indent=2)
            else:
                text_content = str(first_result)
            if regulations_hint:
                user_prompt = f"{regulations_hint}\n{text_content}"
            else:
                user_prompt = text_content

            logger.info("🤖 Отправка во второй Responses API, модель: %s", model)
            logger.debug("📤 Второй промпт (до 40000 символов):\n%s", user_prompt[:40000])

            input_payload = []
            if system_prompt:
                input_payload.append(
                    {"role": "system", "content": [{"type": "input_text", "text": system_prompt}]}
                )
            input_payload.append(
                {"role": "user", "content": [{"type": "input_text", "text": user_prompt if trilingual else user_prompt[:40000]}]}
            )

            request_kwargs = {
                "model": model,
                "input": input_payload,
            }
            if trilingual:
                request_kwargs['text'] = joint_response_format()
            reasoning_effort = config.get("openai_second_reasoning_effort")
            if reasoning_effort:
                logger.info("🧠 Уровень размышления для второго шага: %s", reasoning_effort)
                request_kwargs["reasoning"] = {"effort": reasoning_effort}
            temperature = config.get("openai_second_temperature")
            if temperature:
                lowered_model = (model or "").lower()
                if lowered_model.startswith(("gpt-5", "o1")):
                    logger.info("🌡️ Температура для второго шага пропущена для модели: %s", model)
                else:
                    request_kwargs["temperature"] = float(temperature)
                    logger.info("🌡️ Температура для второго шага: %s", temperature)

            try:
                response = _budgeted_response(request_kwargs, request_budget)
            except Exception as e:
                message = str(e)
                if "Unsupported parameter: 'temperature'" in message and "temperature" in request_kwargs:
                    logger.warning("⚠️ Модель не поддерживает temperature, повторяем без неё.")
                    request_kwargs.pop("temperature", None)
                    response = _budgeted_response(request_kwargs, request_budget)
                else:
                    raise

            reply = response.output_text or ""
            try:
                return json.loads(reply)
            except json.JSONDecodeError:
                logger.error("❌ Ответ второго OpenAI не является JSON: %s", reply[:2000])
                raise ValueError("Ответ второго OpenAI не является JSON")

        except Exception as e:
            logger.error("❌ Ошибка второго OpenAI Responses API (попытка %s/%s): %s", attempt, max_attempts, e)
            if attempt == max_attempts:
                return None

def get_coordinates_from_location(location: str):
    if not location:
        return None, None

    params = {
        "q": location,
        "key": OPENCAGE_API_KEY,
        "language": "en",
        "limit": 5,
        "countrycode": active_profile().code,
        "no_annotations": 1,
    }

    try:
        response = requests.get("https://api.opencagedata.com/geocode/v1/json", params=params, timeout=15)
        response.raise_for_status()
    except Exception as exc:
        logger.error("❌ Ошибка запроса координат для '%s': %s", location, exc)
        return None, None

    data = response.json()
    results = data.get("results", [])
    for result in results:
        components = result.get("components", {})
        if components.get("country_code") != active_profile().code:
            continue
        geometry = result.get("geometry", {})
        lat = geometry.get("lat")
        lon = geometry.get("lng")
        if lat is not None and lon is not None:
            return lat, lon

    logger.warning("⚠️ Не удалось найти координаты в Португалии для '%s'", location)
    return None, None


def get_coordinates_with_city_fallback(location: str, location_city: str):
    lat, lon = get_coordinates_from_location(location)
    if lat is not None and lon is not None:
        return lat, lon

    fallback_city = (location_city or "").strip()
    if fallback_city:
        logger.info("📍 Пробуем fallback геокодинга по LOCATION (CITY): %s", fallback_city)
        lat, lon = get_coordinates_from_location(fallback_city)
        if lat is not None and lon is not None:
            return lat, lon

    return None, None

def check_wp_upload(jwt_token):
    wp_url = config["wp_url"].rstrip("/") + "/wp-json/wp/v2/media"
    headers = {
        "Authorization": f"Bearer {jwt_token}",
        "Content-Disposition": "attachment; filename=test.png"
    }
    minimal_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAoMBgHKqLzMAAAAASUVORK5CYII="
    )

    try:
        response = requests.post(wp_url, headers=headers, files={"file": ("test.png", minimal_png)})
        if response.status_code == 201:
            media_id = response.json().get("id")
            logger.info(f"✅ Проверка загрузки в WP успешна, media ID: {media_id}")

            # Удаляем тестовый файл сразу
            delete_url = f"{wp_url}/{media_id}?force=true"
            del_resp = requests.delete(delete_url, headers={"Authorization": f"Bearer {jwt_token}"})
            if del_resp.status_code == 200:
                logger.info("🗑️ Тестовый файл удалён из WP")
            else:
                logger.warning(f"⚠️ Не удалось удалить тестовый файл: статус {del_resp.status_code}")

            return True
        else:
            logger.error(f"❌ Проверка загрузки в WP неудачна: статус {response.status_code}")
            return False
    except Exception as e:
        logger.error(f"❌ Ошибка проверки загрузки в WP: {e}")
        return False

def generate_image(prompt):
    jwt_token = get_jwt_token()
    if not check_wp_upload(jwt_token):
        logger.error("❌ Не удалось загрузить изображение в WP (проверка перед генерацией). Прекращаем генерацию.")
        return None

    def upload_to_wp(image_bytes, filename, jwt_token):
        try:
            wp_url = config["wp_url"].rstrip("/") + "/wp-json/wp/v2/media"
            headers = {
                "Authorization": f"Bearer {jwt_token}",
                "Content-Disposition": f"attachment; filename={filename}"
            }

            response = requests.post(wp_url, headers=headers, files={"file": (filename, image_bytes)})
            response.raise_for_status()
            wp_response = response.json()
            logger.info(f"🖼️ Загружено в WP: {wp_response.get('source_url')}")
            return {
                "id": wp_response.get("id"),
                "url": wp_response.get("source_url")
            }
        except Exception as e:
            logger.error(f"❌ Не удалось загрузить изображение в WordPress: {e}")
            return None

    try:
        model_name = "gpt-image-1"
        logger.info(f"🎨 Генерируем через {model_name}...")
        kwargs = {
            "model": model_name,
            "prompt": prompt,
            "n": 1,
            "quality": "high",
            "size": "1024x1024"
        }

        response = openai.images.generate(**kwargs)
        data = response.data[0]

        if hasattr(data, "url") and data.url:
            image_response = requests.get(data.url)
            image_response.raise_for_status()
            image_bytes = image_response.content
        elif hasattr(data, "b64_json") and data.b64_json:
            image_bytes = base64.b64decode(data.b64_json)
        else:
            logger.warning(f"⚠️ Нет изображения в ответе от {model_name}")
            return None

        filename = f"{int(time.time())}.png"
        image_info = upload_to_wp(image_bytes, filename, jwt_token)
        if image_info and "id" in image_info and "url" in image_info:
            return image_info  # Возвращаем dict: {'url': ..., 'id': ...}

    except Exception as e:
        logger.warning(f"⚠️ Ошибка генерации через {model_name}: {e}")

    return None
