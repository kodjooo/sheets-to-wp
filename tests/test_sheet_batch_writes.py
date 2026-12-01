"""Пакетная запись не расходует запрос на каждую ячейку и не скрывает сбой ID."""
from unittest.mock import Mock
import pytest
import _1_google_loader as loader

def test_row_fields_use_one_request_and_header_names(monkeypatch):
    sheet=Mock();monkeypatch.setattr(loader,'_get_sheet_with_retry',lambda:sheet)
    loader.batch_update_cells(7,{'WP PRODUCT ID PT':123,'NOTE':''},['NOTE','COUNTRY','WP PRODUCT ID PT'])
    sheet.batch_update.assert_called_once_with([
        {'range':'C7','values':[[123]]},{'range':'A7','values':[['']]}],value_input_option='RAW')
    sheet.update_cell.assert_not_called()

def test_quota_retry_repeats_identical_batch(monkeypatch):
    sheet=Mock();sheet.batch_update.side_effect=[RuntimeError('429 quota'),None]
    monkeypatch.setattr(loader,'_get_sheet_with_retry',lambda:sheet)
    monkeypatch.setattr(loader,'_reset_sheet_cache',lambda:None)
    sleep=Mock();monkeypatch.setattr(loader.time,'sleep',sleep)
    loader.batch_update_cells(2,{'ID':19},['ID'])
    assert sheet.batch_update.call_count==2
    assert sheet.batch_update.call_args_list[0]==sheet.batch_update.call_args_list[1]
    sleep.assert_called_once_with(30)

def test_failed_checkpoint_is_not_silently_ignored(monkeypatch):
    sheet=Mock();sheet.batch_update.side_effect=RuntimeError('Unavailable')
    monkeypatch.setattr(loader,'_get_sheet_with_retry',lambda:sheet)
    monkeypatch.setattr(loader,'_reset_sheet_cache',lambda:None)
    monkeypatch.setattr(loader.time,'sleep',lambda delay:None)
    with pytest.raises(RuntimeError,match='строки 2'):
        loader.batch_update_cells(2,{'ID':19},['ID'])
