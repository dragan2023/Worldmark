"""后台行程细节补全任务的 BYOK 密钥隔离回归测试。"""

from app.core.config import Settings, get_settings
from app.models.enums import MembershipTier
from app.services.itinerary_detail_worker import _effective_settings_for_user
from app.services.key_resolution import KeyResolutionService
from tests.factories import create_admin, create_member


def test_worker_does_not_leak_system_keys_to_regular_member(db_session, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-system-secret-key")
    monkeypatch.setenv("AMAP_WEB_SERVICE_API_KEY", "system-amap-key")
    monkeypatch.setenv("MEITUAN_HT_TOKEN", "system-meituan-token")
    get_settings.cache_clear()
    try:
        member = create_member(db_session, MembershipTier.FREE)
        db_session.commit()

        effective = _effective_settings_for_user(db_session, member.id)
        assert effective.deepseek_api_key is None
        assert effective.amap_web_service_api_key is None
        assert effective.effective_meituan_travel_token is None
    finally:
        get_settings.cache_clear()


def test_worker_uses_member_own_key_and_falls_back_only_for_admin(db_session, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-system-secret-key")
    get_settings.cache_clear()
    try:
        member = create_member(db_session, MembershipTier.FREE)
        admin = create_admin(db_session)
        db_session.commit()

        KeyResolutionService(db_session).set_key(member.id, "deepseek", "sk-user-own-key", verified=True)

        member_settings = _effective_settings_for_user(db_session, member.id)
        assert member_settings.deepseek_api_key is not None
        assert member_settings.deepseek_api_key.get_secret_value() == "sk-user-own-key"

        admin_settings = _effective_settings_for_user(db_session, admin.id)
        assert admin_settings.deepseek_api_key is not None
        assert admin_settings.deepseek_api_key.get_secret_value() == "sk-system-secret-key"
    finally:
        get_settings.cache_clear()
