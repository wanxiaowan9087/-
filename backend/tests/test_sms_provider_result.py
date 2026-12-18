from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.app.adapters.sms.aliyun import AliyunDypnsapiProvider
from backend.app.application.sms_verification import SmsPurpose


@pytest.mark.parametrize("result,expected", [("PASS", True), ("UNKNOWN", False), (None, None)])
async def test_sms_result_is_distinct_from_request_status(monkeypatch, result, expected):
    provider = AliyunDypnsapiProvider(
        access_key_id="test", access_key_secret="test", sign_name="test", template_code="test"
    )
    body = SimpleNamespace(code="OK", success=True, model=SimpleNamespace(verify_result=result))
    client = AsyncMock()
    client.check_sms_verify_code_async.return_value = SimpleNamespace(body=body)
    monkeypatch.setattr(provider, "_client", lambda: client)
    check = provider.check("13800000000", SmsPurpose.PASSWORD_RESET, "000000")
    if expected is None:
        with pytest.raises(RuntimeError):
            await check
    else:
        assert await check is expected
