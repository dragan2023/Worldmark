"""相册审核闭环：贡献者提交的相册在管理员通过前绝不对外展示。

这是「相册上传不受管理员控制」的回归测试：
- 提交后公开相册读取为空，待审核提案里能看到完整工作集；
- 管理员审核通过才落库，公开相册才出现图片。
"""

from pathlib import Path

from app.core.auth import create_access_token
from app.models.contribution import LandmarkContribution
from app.models.enums import MembershipTier
from app.services.landmark_album_editor import LandmarkAlbumEditorService, read_pending
from app.services.landmark_albums import LandmarkAlbumService
from tests.factories import create_admin, create_landmark, create_member
from tests.images import REAL_PNG_BYTES


def _headers(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


def test_album_is_invisible_until_admin_approves(client, app, db_session, tmp_path):
    contributor = create_member(db_session, MembershipTier.FREE, role="level1")
    admin = create_admin(db_session)
    landmark = create_landmark(db_session, published=True, landmark_name="审核闭环地标")
    db_session.add(LandmarkContribution(
        landmark_id=landmark.id, contributor_name=contributor.username, contributor_user_id=contributor.id,
    ))
    db_session.commit()

    upload = client.post(
        f"/api/v1/landmarks/{landmark.id}/album/editor/uploads",
        headers=_headers(contributor),
        files=[("files", ("a.png", REAL_PNG_BYTES, "image/png"))],
    )
    assert upload.status_code == 200, upload.text
    saved = upload.json()["saved"][0]

    submitted = client.post(
        f"/api/v1/landmarks/{landmark.id}/album/submit",
        headers=_headers(contributor),
        json={"photos": [{"kind": "upload", "file": saved["file"], "alt": "地标实景"}]},
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "pending_review"

    public_album = LandmarkAlbumService(Path(tmp_path))
    assert public_album.get_photos(landmark.id) == ()

    proposal = read_pending(Path(tmp_path), landmark.id)
    assert proposal is not None and len(proposal["photos"]) == 1
    pending_photos = LandmarkAlbumEditorService(db_session, tmp_path, settings=_settings()).pending_photos(landmark.id)
    assert [photo["url"] for photo in pending_photos][0].startswith("/staging/landmark-albums/")

    # 管理员详情里能看到待审核相册（审核人视角）
    detail = client.get(f"/api/v1/admin/landmarks/{landmark.id}", headers=_headers(admin))
    assert detail.status_code == 200
    states = [photo["review_state"] for photo in detail.json()["photos"]]
    assert states == ["pending"]

    review = client.post(
        f"/api/v1/admin/landmarks/{landmark.id}/review",
        headers=_headers(admin),
        json={"decision": "verified", "reason": "内容与图片均合规"},
    )
    assert review.status_code == 200, review.text
    assert review.json()["album_published_count"] == 1

    published = public_album.get_photos(landmark.id)
    assert len(published) == 1
    assert published[0].alt == "地标实景"
    assert read_pending(Path(tmp_path), landmark.id) is None


def _settings():
    from app.core.config import get_settings

    return get_settings()
