from app.core.auth import CurrentUser
from app.core.roles import Role
from app.models import OfficeDoc
from app.services.office import can_see


def test_work_visibility():
    doc = OfficeDoc(
        kind="memo",
        doc_type_id="work-1",
        visibility="members",
        created_by="author",
        recipient_id="recipient",
        viewer_ids=["other"],
    )

    def visible(uid, **rights):
        return can_see(CurrentUser(uid, "", "", {Role.CLERK}, {}, perms=rights), doc)

    assert visible("author") and visible("recipient")
    assert not visible("other", office=2)
    assert visible("boss", work_all=1)
    doc.visibility = "secret"
    assert not visible("boss", work_all=1, office=2)
    assert visible("other") and visible("boss", work_secret=1)
    doc.pay_restricted = True
    assert not visible("boss", work_secret=1)
