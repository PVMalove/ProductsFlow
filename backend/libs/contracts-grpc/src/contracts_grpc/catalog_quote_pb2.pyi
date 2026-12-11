from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class GetCheckoutQuotesBatchRequest(_message.Message):
    __slots__ = ("items",)
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[GetCheckoutQuoteRequest]
    def __init__(self, items: _Optional[_Iterable[_Union[GetCheckoutQuoteRequest, _Mapping]]] = ...) -> None: ...

class GetCheckoutQuotesBatchReply(_message.Message):
    __slots__ = ("quotes",)
    QUOTES_FIELD_NUMBER: _ClassVar[int]
    quotes: _containers.RepeatedCompositeFieldContainer[GetCheckoutQuoteReply]
    def __init__(self, quotes: _Optional[_Iterable[_Union[GetCheckoutQuoteReply, _Mapping]]] = ...) -> None: ...

class GetCheckoutQuoteRequest(_message.Message):
    __slots__ = ("product_id", "quantity")
    PRODUCT_ID_FIELD_NUMBER: _ClassVar[int]
    QUANTITY_FIELD_NUMBER: _ClassVar[int]
    product_id: str
    quantity: int
    def __init__(self, product_id: _Optional[str] = ..., quantity: _Optional[int] = ...) -> None: ...

class GetCheckoutQuoteReply(_message.Message):
    __slots__ = ("product_id", "description", "unit_price_kopecks", "quantity", "discount_amount")
    PRODUCT_ID_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    UNIT_PRICE_KOPECKS_FIELD_NUMBER: _ClassVar[int]
    QUANTITY_FIELD_NUMBER: _ClassVar[int]
    DISCOUNT_AMOUNT_FIELD_NUMBER: _ClassVar[int]
    product_id: str
    description: str
    unit_price_kopecks: int
    quantity: int
    discount_amount: int
    def __init__(self, product_id: _Optional[str] = ..., description: _Optional[str] = ..., unit_price_kopecks: _Optional[int] = ..., quantity: _Optional[int] = ..., discount_amount: _Optional[int] = ...) -> None: ...
