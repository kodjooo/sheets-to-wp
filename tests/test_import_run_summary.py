"""Ошибки отдельных строк не должны маскироваться успешным проходом планировщика."""
def test_summary_reports_partial_failure_without_reprocessing_other_rows(monkeypatch):
    from contextlib import nullcontext
    import sheet_event
    monkeypatch.setattr(sheet_event, "event_sheet", lambda *a, **k: nullcontext())
    import main as module
    import trilingual_import
    rows=[(2,{'ID':'QA-1','COUNTRY':'Portugal','STATUS':'Revised (complete)','LANGUAGE SCHEME':'PT_ES_EN'}),
          (3,{'ID':'QA-2','COUNTRY':'Portugal','STATUS':'Revised (complete)','LANGUAGE SCHEME':'PT_ES_EN'})]
    monkeypatch.setattr(module,'load_all_rows',lambda:(rows,[]))
    monkeypatch.setattr(module,'load_config',lambda:{'wp_url':'https://example.test'})
    monkeypatch.setattr(module,'log_network_diagnostics',lambda:None)
    monkeypatch.setattr(module,'process_country',lambda:'all')
    monkeypatch.setattr(module,'positive_limit',lambda key:0)
    seen=[]
    def process(m,index,row,following,headers):
        seen.append(row['ID'])
        if row['ID']=='QA-2':raise ValueError('Проверочная ошибка')
    monkeypatch.setattr(trilingual_import,'process_trilingual',process)
    summary=module.run_automation()
    assert seen==['QA-1','QA-2']
    assert summary=={'attempted':2,'completed':1,'failed':1,'failed_ids':['QA-2']}
