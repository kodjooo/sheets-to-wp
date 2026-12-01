"""Английские сообщения для NOTE; исходные исключения остаются в журнале."""
import re

_TRANSLATIONS = {
    'Изменились общие переводы атрибутов; требуется проверка справочника': 'Shared attribute translations have changed; an administrator must review the dictionary',
    'Справочник до генерации': 'Attribute dictionary preflight',
    'Справочник атрибутов': 'Attribute dictionary',
    'Не заполнено название мероприятия: укажите его в RACE NAME (PT)': 'Event title is missing; enter it in RACE NAME (PT)',
    'Для трёх языков отсутствуют колонки': 'Missing columns required for PT/EN/ES',
    'Отсутствуют колонки': 'Missing columns',
    'Не найдены колонки для записи': 'Columns required for writing were not found',
    'Не удалось записать поля строки': 'Could not save spreadsheet fields at row',
    'Неизвестная LANGUAGE SCHEME': 'Unknown LANGUAGE SCHEME',
    'Неизвестная COUNTRY': 'Unknown COUNTRY',
    'Заполните CATEGORY мероприятия': 'Enter the event CATEGORY',
    'Заполните WEBSITE или REGULATIONS для описания мероприятия': 'Provide WEBSITE or REGULATIONS as a content source',
    'требуется прямая ссылка http/https': 'a direct http/https URL is required',
    'требуется корректная дата': 'a valid date is required',
    'EVENT END DATE раньше EVENT START DATE': 'EVENT END DATE is earlier than EVENT START DATE',
    'заполните DISTANCE или ATTRIBUTE/VALUE': 'enter DISTANCE or ATTRIBUTE/VALUE',
    'требуется числовой ID; даты укажите в REGISTRATION DEADLINE': 'a numeric ID is required; dates belong in REGISTRATION DEADLINE',
    'повторяется ID вариации': 'duplicate variation ID',
    'требуется цена числом, включая 0 для бесплатного участия': 'enter a numeric price, including 0 for free entry',
    'Не определены координаты': 'Location coordinates could not be determined; check LOCATION and LOCATION (CITY)',
    'В benefits трёх языков различается количество пунктов': 'Benefit item counts differ across PT/EN/ES',
    'Нарушен паритет трёх языков': 'Content is missing in one or more languages',
    'В общем ответе отсутствует поле': 'The generated response is missing field',
    'Пустое обязательное поле': 'The generated response has an empty required field',
    'Ожидался общий JSON PT/EN/ES': 'The model did not return a valid PT/EN/ES content object',
    'Ожидался общий результат очистки': 'The content cleanup step did not return a valid object',
    'В FAQ трёх языков различаются вопросы либо префиксы Q:/A:': 'FAQ question counts or Q:/A: prefixes differ across languages',
    'Не получены полные PT/EN/ES версии': 'The model did not return complete PT/EN/ES versions',
    'В переводе отсутствует поле': 'The translation is missing field',
    'Исходный FAQ должен содержать пары Q:/A:': 'The source FAQ must contain Q:/A: pairs',
    'В переводе FAQ нарушены количество вопросов или префиксы Q:/A:': 'The translated FAQ has different question counts or invalid Q:/A: prefixes',
    'Перевод должен быть объектом JSON': 'The translation must be a JSON object',
    'Перевод сделал варианты неразличимыми': 'The translation merged distinct participation options',
    'Не получен полный перевод вариантов участия': 'Participation option translations are incomplete',
    'Пустой перевод варианта участия': 'A participation option translation is empty',
    'Перевод изменил числа в варианте участия': 'A participation option translation changed numeric values',
    'Неверная подпись общего значения для языка': 'A shared attribute label does not match language',
    'Не удалось сгенерировать обложку; проверьте доступ модели изображений или SKIP_IMAGE': 'Cover generation failed; check image model access or SKIP_IMAGE',
    'Трёхъязычный импорт требует настоящие тексты: SKIP_AI должен быть false': 'PT/EN/ES import requires generated content; SKIP_AI must be false',
    'Проверка языковых ID': 'Language-specific ID verification',
    'Финализация цен': 'Price finalization',
    'Проверка карточки': 'Product verification',
    'Проверка варианта': 'Variation verification',
    'получен другой ID товара': 'WordPress returned a different product ID',
    'неподходящий статус товара': 'the product has an invalid status',
    'потерян тип variable': 'the product is no longer variable',
    'товар не опубликован': 'the product is not published',
    'неверное количество вопросов FAQ': 'incorrect FAQ question count',
    'неверная дата': 'incorrect date',
    'не сохранились': 'fields were not saved',
    'неверный срок регистрации': 'incorrect registration deadline',
    'лишние или отсутствующие варианты': 'extra or missing variations',
    'родитель не видит все варианты': 'the parent product does not include all variations',
    'неверная итоговая цена': 'incorrect final price',
    'платные варианты отображаются как Free': 'paid variations are displayed as Free',
    'не совпали цена или локализованные значения': 'price or localized attribute values do not match',
    'неверное расписание цены': 'incorrect price schedule',
    'Не прочиталось расписание цены': 'The price schedule could not be read',
    'Не получен ID версии': 'No product ID was returned for language',
    'Не получен часовой пояс WordPress для проверки цен': 'WordPress did not return its timezone for price verification',
    'Не определён часовой пояс WordPress': 'The WordPress timezone could not be determined',
    'Отсутствует корневая категория': 'Missing root category for language',
    'CATEGORY отсутствует в настройках': 'CATEGORY is missing from configuration',
    'Корень CATEGORY относится к другому виду спорта': 'The CATEGORY root belongs to a different sport',
    'Корни CATEGORY не принадлежат одной группе переводов': 'CATEGORY roots do not belong to one translation group',
    'Нет утверждённого перевода категории': 'No approved category translation is available for',
    'Неверный корень': 'Invalid root category',
    'Несколько канонических EN записей': 'Multiple canonical EN records',
    'нет однозначного соответствия в справочнике сайта': 'no unique match in the site dictionary',
    'WordPress не вернул справочник категорий': 'WordPress did not return the category dictionary',
    'WordPress не подтвердил': 'WordPress did not confirm',
    'WPML не подтвердил связь вариаций': 'WPML did not confirm the variation translation links',
    'предварительную проверку справочника': 'the attribute dictionary preflight',
    'сырые связи и язык значений вариантов': 'the stored variation term links and languages',
    'итоговые цены карточек': 'the final product prices',
    'полный справочник вариантов': 'the complete participation option dictionary',
    'переводы значения': 'the attribute value translations',
    'самостоятельный перевод': 'an independent translation for',
    'группу категории': 'the category translation group',
    'язык/родителя категории': 'the category language or parent',
    'категории карточек': 'the product categories',
}


def _wordpress_reason(code):
    if any(part in code for part in ('dictionary', 'terms_', 'term_audit')):
        return 'The shared attribute dictionary could not be verified; administrator review is required.'
    if 'category' in code:
        return 'WordPress category translations or hierarchy could not be verified.'
    if 'price' in code:
        return 'WordPress prices or the associated variation list could not be verified.'
    if any(part in code for part in ('variation', 'option', 'attribute')):
        return 'WordPress variation attributes do not match the product, stored IDs or language.'
    if any(part in code for part in ('language', 'translation')):
        return 'WordPress could not confirm the requested translation or language links.'
    return 'WordPress rejected the import.'


def english_note_detail(error, *, event_id=None, row_index=None):
    """Не отправляем непереведённые технические сообщения клиенту в таблицу."""
    text = str(error)
    for original in sorted(_TRANSLATIONS, key=len, reverse=True):
        text = text.replace(original, _TRANSLATIONS[original])
    if not re.search(r'[А-Яа-яЁё]', text):
        return text
    # Неизвестный ответ расширения сохраняется полностью в серверном traceback.
    code = re.search(r'\brf_[a-z0-9_]+\b', str(error))
    reason = (_wordpress_reason(code[0]) + ' [' + code[0] + ']') if code else 'Import processing failed.'
    reference = ('event ID ' + str(event_id)) if event_id is not None else 'spreadsheet row ' + str(row_index)
    return reason + ' See the server log for ' + reference + ' for technical details.'
