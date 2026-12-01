"""NOTE остаётся английским, а исходные технические исключения не изменяются."""
import re
import pytest
from import_notes import english_note_detail

@pytest.mark.parametrize('message, expected', [
    ('Row 9247, WP VARIATION ID EN: требуется числовой ID; даты укажите в REGISTRATION DEADLINE','a numeric ID is required'),
    ('Нарушен паритет трёх языков: cancellation','Content is missing in one or more languages: cancellation'),
    ('Не определены координаты','check LOCATION and LOCATION (CITY)'),
    ('Справочник до генерации: rf_dictionary_changed — Изменились общие переводы атрибутов; требуется проверка справочника','Shared attribute translations have changed'),
    ('Проверка карточки es: неверная итоговая цена','Product verification es: incorrect final price'),
    ('Справочник атрибутов: rf_invalid_option_language — Значение относится к другому языку','variation attributes do not match'),
])
def test_known_failures_have_english_reasons(message,expected):
    error=ValueError(message)
    text=english_note_detail(error,event_id=3168)
    assert expected in text and not re.search(r'[А-Яа-яЁё]',text)
    assert str(error)==message

def test_numeric_id_failure_keeps_row_and_column():
    text=english_note_detail('Row 9247, WP VARIATION ID EN: требуется числовой ID; даты укажите в REGISTRATION DEADLINE',event_id=3168)
    assert 'Row 9247' in text and 'WP VARIATION ID EN' in text and 'REGISTRATION DEADLINE' in text

def test_unknown_localized_failure_has_english_log_reference():
    text=english_note_detail('Неизвестный ответ расширения',event_id=3168)
    assert text=='Import processing failed. See the server log for event ID 3168 for technical details.'

def test_existing_english_warnings_are_unchanged():
    text='Location not matched; deadline: unrecognized date/time: bad-date'
    assert english_note_detail(text,row_index=7)==text
