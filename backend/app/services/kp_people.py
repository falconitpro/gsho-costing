"""Печатные реквизиты КП, не визы и не полномочия на отправку."""
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from ..models import User

NAME = "Волохов Сергей"
TITLE = "Коммерческий директор"


class KpPeople(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    contact: str = Field(default=NAME, min_length=1, max_length=100)
    contact_title: str = Field(default=TITLE, max_length=100)
    contacts: str = Field(default="", max_length=220)
    signer: str = Field(default=NAME, min_length=1, max_length=100)
    signer_title: str = Field(default=TITLE, max_length=100)

    def resolved(self, db):
        if self.contacts or self.contact != NAME:
            return self
        matches = [u for u in db.scalars(select(User).where(User.is_active.is_(True),
                   User.display_name.in_([NAME, NAME + " (КД)", "Сергей Волохов", "Сергей Волохов (КД)"])))
                   if "cd" in u.roles]
        if len(matches) != 1:
            return self
        cd = matches[0]
        data = cd.contacts or {}
        values = [data.get("mobile") or data.get("work_phone"), cd.email]
        return self.model_copy(update={"contacts": ", ".join(v for v in values if v)})

    @property
    def label(self):
        return ", ".join(x for x in (self.contact, self.contact_title) if x)

    @property
    def signature(self):
        return "\n".join(x for x in (self.signer_title, self.signer) if x)


class KpForm(BaseModel):
    people: KpPeople = Field(default_factory=KpPeople)
