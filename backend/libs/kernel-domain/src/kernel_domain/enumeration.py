"""Typed enumerations with stable IDs, wire names, and member behavior."""

from collections.abc import Mapping
from enum import Enum, unique
from types import MappingProxyType, NotImplementedType
from typing import ClassVar, Self, cast


class Enumeration(Enum):
    _member_ids: ClassVar[Mapping[int, Enumeration]]
    _wire_names: ClassVar[Mapping[str, Enumeration]]
    _wire_name: str

    def __new__(cls, id: int, wire_name: str, *_behavior: object) -> Self:
        if type(id) is not int or not wire_name.strip():
            raise ValueError("An integer ID and a nonempty name are required")
        member = object.__new__(cls)
        member._value_ = id
        member._wire_name = wire_name
        return member

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        unique(cls)
        names = {member.wire_name: member for member in cls}
        if len(names) != len(cls):
            raise ValueError(f"{cls.__name__} has duplicate wire names")
        cls._wire_names = MappingProxyType(names)
        cls._member_ids = MappingProxyType({item.id: item for item in cls})

    @property
    def id(self) -> int:
        return cast(int, self.value)

    @property
    def wire_name(self) -> str:
        return self._wire_name

    @classmethod
    def get_all(cls) -> tuple[Self, ...]:
        return tuple(cls)

    @classmethod
    def try_from_id(cls, id: int) -> Self | None:
        if type(id) is not int:
            return None
        return cast(Self | None, cls._member_ids.get(id))

    @classmethod
    def try_from_name(cls, name: str | None) -> Self | None:
        if name is None:
            return None
        return cast(Self | None, cls._wire_names.get(name))

    def absolute_difference(self, other: Enumeration) -> int:
        return abs(self.id - other.id)

    def __lt__(self, other: object) -> bool | NotImplementedType:
        if not isinstance(other, Enumeration):
            return NotImplemented
        return self.id < other.id

    def __str__(self) -> str:
        return self.wire_name
