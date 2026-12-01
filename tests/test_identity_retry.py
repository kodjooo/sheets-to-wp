"""Потеря ответа не меняет ключ создания; отказ языка не повторяется."""
from unittest.mock import Mock
import pytest
import requests
import import_identity as identity


def test_lost_response_reuses_same_identity(monkeypatch):
    monkeypatch.setattr('_3_create_product.get_jwt_token', lambda: 'test')
    monkeypatch.setattr(identity.time, 'sleep', lambda delay: None)
    reply=Mock(status_code=200)
    reply.json.return_value={'id':77,'language':'es','parent_id':0}
    post=Mock(side_effect=[requests.Timeout('Lost response'), reply])
    monkeypatch.setattr(identity.requests,'post',post)
    assert identity.identity_request({'wp_url':'https://example.test'},'a'*64,'es',payload={'name':'QA'})==77
    assert post.call_args_list[0].kwargs['json']==post.call_args_list[1].kwargs['json']


def test_wrong_language_is_not_retried(monkeypatch):
    reply=Mock(status_code=200)
    reply.json.return_value={'id':77,'language':'pt','parent_id':0}
    post=Mock(return_value=reply);monkeypatch.setattr(identity.requests,'post',post)
    with pytest.raises(ValueError,match='language'):
        identity.identity_request({'wp_url':'https://example.test','_import_jwt':'test'},'a'*64,'es')
    assert post.call_count==1
