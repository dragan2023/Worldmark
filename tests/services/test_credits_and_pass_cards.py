"""M2.1 核心回归测试：山河行帖卡包、统一积分账本、兑换码、共创发卡与 7 类 IPType。"""

from datetime import UTC, datetime, timedelta

from app.core.auth import create_access_token
from app.core.config import get_settings
from app.models.contribution import LandmarkContribution
from app.models.enums import IPType, MembershipTier, PassCardSource, VerificationStatus
from app.services.credits_service import CreditsService
from app.services.review import LandmarkReviewService
from tests.factories import create_admin, create_landmark, create_member


def test_register_grants_welcome_pass_card_and_supports_stacking_activation(client, db_session):
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": "new_traveler", "email": "new_traveler@example.com", "password": "password123"},
    )
    assert resp.status_code == 201
    token = resp.json()["token"]
    user_id = resp.json()["user_id"]
    headers = {"Authorization": f"Bearer {token}"}

    # 注册即到账 1 张迎新「山河行帖」，激活前尚未扣/增积分、Pro 未激活
    wallet = client.get("/api/v1/wallet", headers=headers).json()
    assert wallet["balance"] == 0
    assert wallet["pro_active"] is False
    assert wallet["show_native_sponsors"] is True
    assert wallet["available_pass_cards"] == 1
    assert wallet["pass_cards"][0]["card_name"] == "山河行帖"
    assert wallet["pass_cards"][0]["source_type"] == "signup_gift"

    # 再发 2 张山河行帖，测试先激活 1 张再叠加激活 2 张（共顺延 3 天 + 90 积分）
    CreditsService(db_session).grant_pass_cards_batch(
        user_id, 2, source_type=PassCardSource.ADMIN_GRANT.value, source_ref_prefix="test-batch"
    )
    first = client.post("/api/v1/wallet/pass-cards/activate", json={"count": 1}, headers=headers)
    assert first.status_code == 200
    first_data = first.json()
    assert first_data["activated_count"] == 1
    assert first_data["added_credits"] == 30
    assert first_data["added_pro_days"] == 1
    assert first_data["balance_after"] == 30
    first_exp = datetime.fromisoformat(first_data["pro_expires_at"])

    second = client.post("/api/v1/wallet/pass-cards/activate", json={"count": 2}, headers=headers)
    assert second.status_code == 200
    second_data = second.json()
    assert second_data["activated_count"] == 2
    assert second_data["added_credits"] == 60
    assert second_data["added_pro_days"] == 2
    assert second_data["balance_after"] == 90
    second_exp = datetime.fromisoformat(second_data["pro_expires_at"])
    assert (second_exp - first_exp) >= timedelta(days=2) - timedelta(seconds=5)

    # 激活后 Pro 生效且自动免原生赞助广告
    after = client.get("/api/v1/wallet", headers=headers).json()
    assert after["pro_active"] is True
    assert after["show_native_sponsors"] is False
    assert after["available_pass_cards"] == 0


def test_contribution_publish_grants_pass_card_idempotently(db_session):
    member = create_member(db_session, MembershipTier.FREE)
    landmark = create_landmark(
        db_session,
        landmark_name="测试非遗古窑",
        ip_type=IPType.FOLKLORE,
        published=False,
    )
    landmark.verification_status = VerificationStatus.VERIFIED
    db_session.add(
        LandmarkContribution(
            landmark_id=landmark.id,
            contributor_name=member.username,
            contributor_user_id=member.id,
        )
    )
    db_session.commit()

    review_svc = LandmarkReviewService(db_session)
    review_svc.publish(landmark.id)
    assert CreditsService(db_session).available_pass_card_count(member.id) == 1

    # 下架后再次上架不重复发卡
    review_svc.unpublish(landmark.id, actor="admin")
    review_svc.publish(landmark.id)
    assert CreditsService(db_session).available_pass_card_count(member.id) == 1


def test_admin_redeem_code_and_user_claim_flow(client, db_session):
    admin = create_admin(db_session)
    member = create_member(db_session, MembershipTier.FREE)
    db_session.commit()

    admin_headers = {"Authorization": f"Bearer {create_access_token(admin.id)}"}
    member_headers = {"Authorization": f"Bearer {create_access_token(member.id)}"}

    created = client.post(
        "/api/v1/admin/redeem-codes",
        json={"kind": "bundle", "credits_amount": 50, "pass_cards_count": 2, "max_uses": 5, "note": "内测福利"},
        headers=admin_headers,
    )
    assert created.status_code == 200
    code = created.json()["code"]

    claimed = client.post("/api/v1/wallet/redeem", json={"code": code}, headers=member_headers)
    assert claimed.status_code == 200
    assert claimed.json()["added_credits"] == 50
    assert claimed.json()["added_pass_cards"] == 2

    # 同一用户重复兑换被拒绝
    dup = client.post("/api/v1/wallet/redeem", json={"code": code}, headers=member_headers)
    assert dup.status_code == 422


def test_platform_hosted_itinerary_charges_and_refunds_on_failure(client, db_session, monkeypatch):
    monkeypatch.setenv("PLATFORM_HOSTED_KEYS", "true")
    get_settings.cache_clear()
    try:
        member = create_member(db_session, MembershipTier.FREE)
        member.role = "level1"
        landmark = create_landmark(db_session, landmark_name="西湖断桥", ip_type=IPType.HISTORY)
        db_session.commit()
        headers = {"Authorization": f"Bearer {create_access_token(member.id)}"}

        payload = {
            "title": "杭州史韵游",
            "origin_city": "上海",
            "start_date": "2026-12-20",
            "end_date": "2026-12-21",
            "must_visit_landmark_ids": [landmark.id],
        }
        # 余额为 0 时返回 402 温柔引导
        blocked = client.post("/api/v1/itineraries", json=payload, headers=headers)
        assert blocked.status_code == 402
        assert blocked.json()["detail"]["code"] == "insufficient_credits"

        # 激活 1 张山河行帖获得 30 积分后，基础规划成功扣 10 积分（剩 20）
        CreditsService(db_session).grant_pass_card(
            member.id, source_type=PassCardSource.SIGNUP_GIFT.value, source_ref="welcome"
        )
        CreditsService(db_session).activate_pass_cards(member.id, count=1)

        ok = client.post("/api/v1/itineraries", json=payload, headers=headers)
        assert ok.status_code == 200
        assert CreditsService(db_session).get_or_create_wallet(member.id).balance == 20

        # 非法必去地标导致校验失败时，扣掉的 10 积分自动退还（仍剩 20）
        bad_payload = {**payload, "must_visit_landmark_ids": [999999]}
        failed = client.post("/api/v1/itineraries", json=bad_payload, headers=headers)
        assert failed.status_code == 422
        assert CreditsService(db_session).get_or_create_wallet(member.id).balance == 20
    finally:
        get_settings.cache_clear()


def test_seven_ip_types_meta_and_catalog_routes(client, db_session):
    meta = client.get("/api/v1/meta/ip-types")
    assert meta.status_code == 200
    codes = [item["code"] for item in meta.json()["items"]]
    assert codes == ["literature", "game", "screen", "anime", "history", "music", "folklore"]

    for path in ("/anime", "/history", "/music", "/folklore"):
        res = client.get(path)
        assert res.status_code == 200
