from datetime import date

import pytest

from app.core.config import Settings
from app.models.enums import IPType, MembershipTier
from app.schemas.itinerary import ItineraryCreateRequest, ItineraryDayEdit, ItineraryStopEdit
from app.services.itinerary_planner import ItineraryPlannerService
from app.services.itinerary_validator import ItineraryValidationError, ItineraryValidator
from tests.factories import create_landmark, create_member


def _request(**overrides) -> ItineraryCreateRequest:
    values = {
        "title": "悟空山西两日游",
            "ip_type": IPType.GAME,
            "work": "黑神话：悟空",
        "origin_city": "朔州",
        "start_date": date(2026, 9, 1),
        "end_date": date(2026, 9, 2),
        "daily_hours": 8,
    }
    values.update(overrides)
    return ItineraryCreateRequest(**values)


def test_planner_uses_only_published_candidates_and_honors_required_stop(db_session):
    required = create_landmark(db_session, landmark_name="必去地标")
    create_landmark(db_session, landmark_name="普通地标")
    create_landmark(db_session, landmark_name="候选地标", published=False)
    member = create_member(db_session, MembershipTier.PREMIUM)

    itinerary = ItineraryPlannerService(db_session).create(member.id, _request(must_visit_landmark_ids=[required.id]))

    stop_ids = [stop.landmark_id for day in itinerary.days for stop in day.stops]
    assert itinerary.status.value == "succeeded"
    assert stop_ids[0] == required.id
    assert itinerary.generator_version == "deterministic-v2"
    assert len(itinerary.days) == 2
    assert itinerary.days[0].travel_context["lodging"]["note"]


def test_planner_allows_repeated_generation_and_edit_validator(db_session):
    landmark = create_landmark(db_session)
    member = create_member(db_session, MembershipTier.PREMIUM)
    service = ItineraryPlannerService(db_session, Settings())
    itinerary = service.create(member.id, _request(end_date=date(2026, 9, 1)))

    second = service.create(member.id, _request(title="第二份", end_date=date(2026, 9, 1)))
    with pytest.raises(ItineraryValidationError, match="outside the published candidate set"):
        service.update_days(
            member.id,
            itinerary.id,
            None,
            [ItineraryDayEdit(day_number=1, stops=[ItineraryStopEdit(landmark_id=99999, time_slot="09:00", planned_minutes=60, selection_reason="测试")])],
        )
    assert landmark.id in itinerary.candidate_landmark_ids
    assert second.id != itinerary.id


def test_validator_allows_any_positive_number_of_daily_stops():
    class Stop:
        landmark_id = 1
        planned_minutes = 60

    class Day:
        day_number = 1
        stops = [Stop()] * 7

    ItineraryValidator().validate_days([Day()], {1}, 1)


def test_planner_allows_an_eight_day_itinerary(db_session):
    landmark = create_landmark(db_session)
    member = create_member(db_session, MembershipTier.PREMIUM)

    itinerary = ItineraryPlannerService(db_session).create(
        member.id,
        _request(start_date=date(2026, 9, 1), end_date=date(2026, 9, 8), must_visit_landmark_ids=[landmark.id]),
    )

    assert [day.day_number for day in itinerary.days] == list(range(1, 9))


def test_planner_builds_a_confirmed_itinerary_and_calculates_total_budget(db_session):
    landmark = create_landmark(db_session, landmark_name="已确认地标", city_name="开封市")
    member = create_member(db_session, MembershipTier.PREMIUM)

    itinerary = ItineraryPlannerService(db_session).create(
        member.id,
        _request(
            start_date=date(2026, 9, 1),
            end_date=date(2026, 9, 2),
            must_visit_landmark_ids=[landmark.id],
            confirmed_plan=True,
            confirmed_lodgings=[{"city": "开封市", "name": "已确认酒店", "nightly_price": 200}],
            landmark_costs=[{"landmark_id": landmark.id, "price": 80}],
            confirmed_items=[{"city": "开封市", "name": "已确认餐饮", "item_type": "food", "price": 35}],
            confirmed_transports=[{"leg_label": "去程", "departure": "郑州", "arrival": "开封市", "travel_date": date(2026, 9, 1), "mode": "train", "option_id": "G100", "price": 50}],
        ),
    )

    assert itinerary.generator_version == "confirmed-itinerary-v1"
    assert itinerary.budget_summary["estimated_amount"] == 365
    assert itinerary.days[0].travel_context["confirmed_food_events"][0]["name"] == "已确认餐饮"


def test_confirmed_choices_are_scheduled_once_with_times_and_costs(db_session):
    landmark = create_landmark(db_session, landmark_name="开封府", city_name="开封市")
    member = create_member(db_session, MembershipTier.PREMIUM)

    itinerary = ItineraryPlannerService(db_session).create(
        member.id,
        _request(
            must_visit_landmark_ids=[landmark.id],
            traveler_count=2,
            confirmed_plan=True,
            confirmed_lodgings=[{"city": "开封市", "name": "酒店", "nightly_price": 200}],
            landmark_costs=[{"landmark_id": landmark.id, "price": 80}],
            confirmed_items=[
                {"city": "开封市", "name": "清明上河园", "item_type": "scenic", "price": 120},
                {"city": "开封市", "name": "灌汤包", "item_type": "food", "price": 60},
            ],
        ),
    )

    supplementals = [item for day in itinerary.days for item in day.supplemental_items]
    foods = [item for day in itinerary.days for item in day.travel_context["confirmed_food_events"]]
    assert [item["name"] for item in supplementals] == ["清明上河园"]
    assert supplementals[0]["time_slot"] == "11:00"
    assert supplementals[0]["price"] == 240
    assert [item["name"] for item in foods] == ["灌汤包"]
    assert itinerary.budget_summary["estimated_amount"] == 660


def test_planner_separates_required_landmarks_in_different_cities(db_session):
    first = create_landmark(db_session, landmark_name="广州地标", city_name="广州", province_name="广东")
    second = create_landmark(db_session, landmark_name="珠海地标", city_name="珠海", province_name="广东")
    member = create_member(db_session, MembershipTier.PREMIUM)

    itinerary = ItineraryPlannerService(db_session).create(
        member.id,
        _request(
            end_date=date(2026, 9, 2),
            must_visit_landmark_ids=[first.id, second.id],
        ),
    )

    cities = [day.travel_context["city"] for day in itinerary.days]
    assert cities == ["广州", "珠海"]
    assert itinerary.days[1].travel_context["intercity_transport"][0]["label"] == "城市间移动"


def test_city_skeleton_is_built_before_external_queries_and_has_city_specific_nights(db_session):
    first = create_landmark(db_session, landmark_name="忻州地标", city_name="忻州市", province_name="山西")
    second = create_landmark(db_session, landmark_name="朔州地标", city_name="朔州市", province_name="山西")
    third = create_landmark(db_session, landmark_name="临汾地标", city_name="临汾市", province_name="山西")

    city_plan = ItineraryPlannerService(db_session)._city_plan(
        [first, second, third], [first.id, second.id, third.id], date(2026, 9, 1), 8
    )

    assert city_plan == [
        {"city": "忻州市", "start_date": date(2026, 9, 1), "days": 3, "nights": 3},
        {"city": "朔州市", "start_date": date(2026, 9, 4), "days": 3, "nights": 3},
        {"city": "临汾市", "start_date": date(2026, 9, 7), "days": 2, "nights": 1},
    ]


def test_planner_rejects_an_overseas_required_landmark(db_session):
    overseas = create_landmark(
        db_session, landmark_name="海外地标", country_code="US", country_name="美国", city_name="纽约"
    )
    member = create_member(db_session, MembershipTier.PREMIUM)

    with pytest.raises(ItineraryValidationError, match="domestic landmarks"):
        ItineraryPlannerService(db_session).create(member.id, _request(must_visit_landmark_ids=[overseas.id]))


def test_fill_with_nearby_dedupes_repeated_landmarks_and_adds_pois(db_session):
    """只有两个必去地标却排了多天时：同一地标只保留首日，其余空档用周边地点填。"""
    from app.services.mock_itinerary_generator import PlannedDay, PlannedStop
    from app.services.nearby_pois import NearbyPoi

    first = create_landmark(db_session, landmark_name="滹沱河")
    second = create_landmark(db_session, landmark_name="封龙书院")
    city = first.location.city_name
    days = (
        PlannedDay(1, date(2026, 11, 22), "首日", (PlannedStop(first.id, "09:00", 120, "必去"),)),
        PlannedDay(2, date(2026, 11, 23), "重复滹沱河", (PlannedStop(first.id, "09:00", 120, "重复"),)),
        PlannedDay(3, date(2026, 11, 24), "空档", ()),
    )
    nearby = {
        city: (
            NearbyPoi("正定古城", "scenic", city, "https://a.example/1", "古城墙与夜景"),
            NearbyPoi("隆兴寺", "scenic", city, "https://a.example/2", "宋代寺院"),
            NearbyPoi("缸炉烧饼", "food", city, "https://a.example/3", "本地传统面食"),
        )
    }

    filled, supplemental = ItineraryPlannerService._fill_with_nearby(days, [first, second], nearby)

    assert [len(day.stops) for day in filled] == [1, 0, 0]
    assert [stop.landmark_id for stop in filled[0].stops] == [first.id]
    # 首日：1 个地标 → 补 1 个景点 + 午餐（按时间排序）
    first_items = supplemental[1]
    assert [item["time_slot"] for item in first_items] == ["12:00", "13:30"]
    assert [item["type"] for item in first_items] == ["特色餐饮", "周边景点"]
    assert first_items[1]["source_url"] == "https://a.example/1"
    # 次日去重后变空档 → 用池里剩下的景点补上
    assert [item["name"] for item in supplemental[2]] == ["隆兴寺"]
    assert supplemental[2][0]["time_slot"] == "09:00"
    # 首日 09:00 的滹沱河占住上午，补充景点自动排到 13:30
    assert first_items[1]["time_slot"] == "13:30"
    assert "不再重复安排已游览过的 IP 地标" in filled[1].summary
    # 没有删除重复项的日期保留模型原摘要，只追加一句周边补充
    assert filled[0].summary.startswith("首日。周边补充：")
    assert "正定古城" in filled[0].summary
    # 池子用完的日期不会硬凑内容
    assert 3 not in supplemental
