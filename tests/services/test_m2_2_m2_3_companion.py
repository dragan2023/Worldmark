"""M2.2 & M2.3 核心回归测试：Refresh Token、LBS 打卡山河印章、缓存式 AI 语音、离线巡礼包与 PDF 手账。"""

from app.core.auth import create_access_token
from app.core.config import get_settings
from app.models.enums import IPType, MembershipTier, PassCardSource
from app.services.credits_service import CreditsService
from tests.factories import create_landmark, create_member


def test_mobile_refresh_token_renews_access_token(client, db_session):
    reg = client.post(
        "/api/v1/auth/register",
        json={"username": "mobile_user", "email": "mobile_user@example.com", "password": "password123"},
    )
    assert reg.status_code == 201
    refresh_token = reg.json().get("refresh_token")
    assert refresh_token

    renewed = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert renewed.status_code == 200
    assert renewed.json()["token"]
    assert renewed.json()["refresh_token"]

    bad = client.post("/api/v1/auth/refresh", json={"refresh_token": "invalid.refresh.token.value"})
    assert bad.status_code == 401


def test_lbs_checkin_stamps_and_cached_audio_guide(client, db_session, monkeypatch):
    monkeypatch.setenv("PLATFORM_HOSTED_KEYS", "true")
    get_settings.cache_clear()
    try:
        member = create_member(db_session, MembershipTier.FREE)
        landmark = create_landmark(
            db_session,
            landmark_name="小西天",
            ip_type=IPType.GAME,
        )
        landmark.location.latitude = 36.0667
        landmark.location.longitude = 110.9389
        db_session.commit()
        headers = {"Authorization": f"Bearer {create_access_token(member.id)}"}

        # 距离 < 2km 判定为实地 GPS 认证印章
        checked = client.post(
            "/api/v1/companion/checkins",
            json={"landmark_id": landmark.id, "latitude": 36.0670, "longitude": 110.9390, "note": "悬塑太震撼"},
            headers=headers,
        )
        assert checked.status_code == 200
        assert checked.json()["is_new_stamp"] is True
        assert checked.json()["verified_onsite"] is True

        stamps = client.get("/api/v1/companion/stamps", headers=headers)
        assert stamps.status_code == 200
        assert stamps.json()["total_stamps"] == 1
        assert stamps.json()["onsite_verified_count"] == 1

        # 未激活山河行帖且 0 积分时，解锁语音返回 402
        blocked = client.post(f"/api/v1/companion/landmarks/{landmark.id}/audio-guide", json={}, headers=headers)
        assert blocked.status_code == 402

        # 激活 1 张山河行帖成为 Pro 后：首次生成语音免扣积分，二次请求命中缓存
        CreditsService(db_session).grant_pass_card(
            member.id, source_type=PassCardSource.SIGNUP_GIFT.value, source_ref="welcome"
        )
        CreditsService(db_session).activate_pass_cards(member.id, count=1)

        first_audio = client.post(
            f"/api/v1/companion/landmarks/{landmark.id}/audio-guide",
            json={"style": "storyteller"},
            headers=headers,
        )
        assert first_audio.status_code == 200
        assert first_audio.json()["cache_hit"] is False
        assert first_audio.json()["charged_credits"] == 0
        assert "小西天" in first_audio.json()["script_text"]

        second_audio = client.post(
            f"/api/v1/companion/landmarks/{landmark.id}/audio-guide",
            json={"style": "storyteller"},
            headers=headers,
        )
        assert second_audio.status_code == 200
        assert second_audio.json()["cache_hit"] is True
    finally:
        get_settings.cache_clear()


def test_offline_pack_and_magazine_pdf_export(client, db_session):
    member = create_member(db_session, MembershipTier.FREE)
    member.role = "level1"
    landmark = create_landmark(
        db_session,
        landmark_name="应县木塔",
        ip_type=IPType.GAME,
    )
    landmark.location.latitude = 39.5648
    landmark.location.longitude = 113.1869
    db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token(member.id)}"}

    created = client.post(
        "/api/v1/itineraries",
        json={
            "title": "山西古建巡礼",
            "origin_city": "北京",
            "start_date": "2026-12-20",
            "end_date": "2026-12-21",
            "must_visit_landmark_ids": [landmark.id],
        },
        headers=headers,
    )
    assert created.status_code == 200
    itinerary_id = created.json()["id"]

    # 离线巡礼包包含完整坐标与高德导航链接
    pack = client.get(f"/api/v1/companion/itineraries/{itinerary_id}/offline-pack", headers=headers)
    assert pack.status_code == 200
    data = pack.json()
    assert data["pack_version"] == "worldmark-offline-v1"
    nav_url = data["days"][0]["stops"][0]["amap_navigation_url"]
    assert nav_url.startswith("https://uri.amap.com/navigation")
    assert "coordinate=gaode" in nav_url

    # 国风杂志排版 PDF 导出返回标准 %PDF- 二进制文件
    pdf = client.get(f"/api/v1/itineraries/{itinerary_id}/exports/pdf", headers=headers)
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF-")
