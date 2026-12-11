import pytest

from kernel_domain.enumeration import Enumeration


class MediaType(Enumeration):
    JPEG = (1, "image/jpeg", ".jpg")
    WEBP = (3, "image/webp", ".webp")

    def __init__(self, _id: int, _name: str, extension: str) -> None:
        self.extension = extension


class OtherType(Enumeration):
    JPEG = (1, "image/jpeg")


def test_enumeration_resolves_canonical_members_without_erasing_type() -> None:
    member = MediaType.try_from_name("image/jpeg")
    assert member is MediaType.JPEG and member.extension == ".jpg"
    assert (member.id, str(member), member.name) == (1, "image/jpeg", "JPEG")
    assert MediaType.try_from_id(3) is MediaType.WEBP
    assert MediaType.try_from_id(2) is None
    assert MediaType.try_from_name("IMAGE/JPEG") is None
    assert MediaType.try_from_name(None) is None
    assert MediaType.get_all() == (MediaType.JPEG, MediaType.WEBP)
    assert MediaType.JPEG != OtherType.JPEG
    assert MediaType.JPEG < MediaType.WEBP
    assert MediaType.WEBP.absolute_difference(OtherType.JPEG) == 2


def test_enumeration_rejects_duplicate_id_or_wire_name() -> None:
    with pytest.raises(ValueError, match="duplicate values"):

        class DuplicateId(Enumeration):
            FIRST = (1, "first")
            SECOND = (1, "second")

    with pytest.raises(ValueError, match="duplicate wire names"):

        class DuplicateName(Enumeration):
            FIRST = (1, "same")
            SECOND = (2, "same")
