from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Optional as _Optional

DESCRIPTOR: _descriptor.FileDescriptor

class GetCurrentUserProfileRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class UserProfile(_message.Message):
    __slots__ = ("user_id", "role", "is_active")
    USER_ID_FIELD_NUMBER: _ClassVar[int]
    ROLE_FIELD_NUMBER: _ClassVar[int]
    IS_ACTIVE_FIELD_NUMBER: _ClassVar[int]
    user_id: str
    role: str
    is_active: bool
    def __init__(self, user_id: _Optional[str] = ..., role: _Optional[str] = ..., is_active: _Optional[bool] = ...) -> None: ...
