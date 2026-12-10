"""基于库内已发布的 IP 地标，幂等灌入官方精选主题路线。

可重复执行：按路线标题去重，已存在的路线自动跳过；
仅使用当前数据库中处于 published + verified 状态的真实地标。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.session import SessionLocal
from app.models.enums import PublicationStatus, VerificationStatus
from app.models.ip_work import IPWork
from app.models.landmark import Landmark
from app.models.route import Route
from app.services.route_builder import RouteBuilderService, RouteStopDraft, RouteValidationError


@dataclass(frozen=True)
class OfficialRouteSeed:
    title: str
    summary: str
    duration_text: str
    stops: tuple[tuple[str, str, int, str], ...]  # (work_title, landmark_name, stay_minutes, note)


OFFICIAL_ROUTES: tuple[OfficialRouteSeed, ...] = (
    OfficialRouteSeed(
        title="《黑神话：悟空》山西古建巡礼 3 日线",
        summary="从辽代释迦塔到唐代佛光寺大殿，再到明代隰县小西天满堂悬塑，串联游戏最具震撼力的三处山西古建实景。",
        duration_text="建议 3 天（跨市自驾或包车）",
        stops=(
            ("黑神话：悟空", "应县木塔", 120, "首站打卡辽代全木结构高层佛塔，建议上午顺光仰拍塔身斗拱。"),
            ("黑神话：悟空", "佛光寺", 120, "梁思成与林徽因发现的唐代木构瑰宝，重点细看东大殿斗拱与唐代塑像。"),
            ("黑神话：悟空", "小西天", 150, "压轴登临凤山大雄宝殿，沉浸欣赏满堂金碧辉煌的明代悬塑艺术。"),
        ),
    ),
    OfficialRouteSeed(
        title="《燕云十六声》中原燕赵江湖 3 日线",
        summary="沿着北宋与燕赵历史脉络，从太行山麓封龙书院与滹沱河古渡一路南下至开封府，重温游戏里的风雪江湖。",
        duration_text="建议 3 天（高铁 + 市内交通）",
        stops=(
            ("燕云十六声", "封龙书院", 120, "探访燕赵千年文脉书院遗址，感受山林清幽与石刻遗存。"),
            ("燕云十六声", "滹沱河", 90, "漫步滹沱河畔风光带，串联燕赵古战场的历史记忆。"),
            ("燕云十六声", "开封府", 150, "南下东京汴梁，感受北宋京畿衙署气派与市井烟火。"),
        ),
    ),
    OfficialRouteSeed(
        title="沪上光影与文学 Citywalk 1 日线",
        summary="将茅盾笔下《子夜》的近代风云外白渡桥与《繁花》里灯火璀璨的黄河路串联为一条可步行的上海城市漫游线。",
        duration_text="建议 1 天（步行 + 地铁）",
        stops=(
            ("子夜", "外白渡桥", 60, "午后在苏州河口打卡钢铁桁架桥，感受近代上海的文学底色。"),
            ("繁花", "黄河路", 120, "傍晚步入黄河路，体验老上海霓虹灯影与本帮美食烟火气。"),
        ),
    ),
    OfficialRouteSeed(
        title="北京现当代文史双地标 1 日线",
        summary="上午走进《觉醒年代》的新文化运动策源地北大红楼，下午在史铁生笔下的地坛公园静心漫步。",
        duration_text="建议 1 天（地铁直达）",
        stops=(
            ("觉醒年代", "北京大学红楼", 120, "需提前预约参观，细读新文化运动历史展陈与百年前的红砖建筑。"),
            ("我与地坛", "地坛公园", 120, "午后在古柏与红墙间散步，体会《我与地坛》里的沉静与生命力。"),
        ),
    ),
    OfficialRouteSeed(
        title="江门侨乡影视名场面 2 日线",
        summary="一站打卡《狂飙》取景地长堤骑楼老街与《让子弹飞》鹅城原型赤坎古镇，尽览岭南侨乡百年风貌。",
        duration_text="建议 2 天（市内 + 城际大巴/自驾）",
        stops=(
            ("狂飙", "长堤历史文化街区", 120, "沿着蓬江两岸骑楼漫步，寻找剧集中的老城街巷与茶楼。"),
            ("让子弹飞", "赤坎古镇", 180, "穿梭百年侨乡碉楼与骑楼群，重温经典电影名场面。"),
        ),
    ),
    OfficialRouteSeed(
        title="《刺客信条 II》文艺复兴双城记 3 日线",
        summary="追随艾吉奥的足迹，从佛罗伦萨圣母百花大教堂穹顶到威尼斯圣马可广场，亲历意大利文艺复兴双城盛景。",
        duration_text="建议 3 天（意铁城际高铁）",
        stops=(
            ("刺客信条 II", "佛罗伦萨圣母百花大教堂", 150, "登顶布鲁内莱斯基穹顶，俯瞰佛罗伦萨红瓦屋顶天际线。"),
            ("刺客信条 II", "威尼斯圣马可广场", 150, "乘水上巴士抵达圣马可广场，打卡钟楼与总督宫经典视角。"),
        ),
    ),
    OfficialRouteSeed(
        title="巴黎文学与光影左岸巡礼 2 日线",
        summary="横跨塞纳河两岸，串联《巴黎圣母院》《爱在日落黄昏时》与《达·芬奇密码》三大经典文化地标。",
        duration_text="建议 2 天（步行 + 巴黎地铁）",
        stops=(
            ("巴黎圣母院", "巴黎圣母院", 90, "从西岱岛出发，领略哥特式建筑与雨果名著交织的巴黎之心。"),
            ("爱在日落黄昏时", "莎士比亚书店", 60, "跨过塞纳河步入左岸传奇书店，重温电影开篇的午后重逢。"),
            ("达·芬奇密码", "卢浮宫", 180, "沿塞纳河步行至卢浮宫玻璃金字塔，探索艺术殿堂与悬疑线索。"),
        ),
    ),
)


def seed_official_routes(db: Session) -> dict[str, int]:
    """幂等写入官方精品路线，返回 created / skipped / failed 计数。"""
    existing_titles = set(db.scalars(select(Route.title)).all())
    landmarks = db.scalars(
        select(Landmark)
        .join(IPWork, Landmark.ip_work_id == IPWork.id)
        .where(
            Landmark.verification_status == VerificationStatus.VERIFIED,
            Landmark.published_at.is_not(None),
            Landmark.deleted_at.is_(None),
            IPWork.status == PublicationStatus.PUBLISHED,
        )
        .options(selectinload(Landmark.ip_work), selectinload(Landmark.location))
    ).all()
    by_key = {(lm.ip_work.title, lm.name): lm.id for lm in landmarks}

    builder = RouteBuilderService(db)
    created = 0
    skipped = 0
    failed = 0
    for item in OFFICIAL_ROUTES:
        if item.title in existing_titles:
            skipped += 1
            continue
        drafts: list[RouteStopDraft] = []
        missing = False
        for work_title, landmark_name, stay_minutes, note in item.stops:
            landmark_id = by_key.get((work_title, landmark_name))
            if landmark_id is None:
                missing = True
                break
            drafts.append(RouteStopDraft(landmark_id=landmark_id, stay_minutes=stay_minutes, note=note))
        if missing or len(drafts) < 2:
            failed += 1
            continue
        try:
            route = builder.create(item.title, item.summary, item.duration_text, drafts)
            builder.publish(route.id)
            created += 1
        except RouteValidationError:
            db.rollback()
            failed += 1
    return {"created": created, "skipped": skipped, "failed": failed}


def main() -> None:
    db = SessionLocal()
    try:
        stats = seed_official_routes(db)
        print(f"seed_official_routes done: {stats}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
