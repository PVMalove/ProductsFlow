from kernel_platform.grpc_contracts import money_pb2 as _money_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class CatalogSort(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    CATALOG_SORT_UNSPECIFIED: _ClassVar[CatalogSort]
    CATALOG_SORT_NEWEST: _ClassVar[CatalogSort]
    CATALOG_SORT_PRICE_ASC: _ClassVar[CatalogSort]
    CATALOG_SORT_PRICE_DESC: _ClassVar[CatalogSort]
    CATALOG_SORT_POPULAR: _ClassVar[CatalogSort]

class SearchSort(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    SEARCH_SORT_UNSPECIFIED: _ClassVar[SearchSort]
    SEARCH_SORT_RELEVANCE: _ClassVar[SearchSort]
    SEARCH_SORT_NEWEST: _ClassVar[SearchSort]
    SEARCH_SORT_PRICE_ASC: _ClassVar[SearchSort]
    SEARCH_SORT_PRICE_DESC: _ClassVar[SearchSort]
CATALOG_SORT_UNSPECIFIED: CatalogSort
CATALOG_SORT_NEWEST: CatalogSort
CATALOG_SORT_PRICE_ASC: CatalogSort
CATALOG_SORT_PRICE_DESC: CatalogSort
CATALOG_SORT_POPULAR: CatalogSort
SEARCH_SORT_UNSPECIFIED: SearchSort
SEARCH_SORT_RELEVANCE: SearchSort
SEARCH_SORT_NEWEST: SearchSort
SEARCH_SORT_PRICE_ASC: SearchSort
SEARCH_SORT_PRICE_DESC: SearchSort

class ListProductCardsRequest(_message.Message):
    __slots__ = ("category", "min_price_minor", "max_price_minor", "only_in_stock", "sort", "limit", "after")
    CATEGORY_FIELD_NUMBER: _ClassVar[int]
    MIN_PRICE_MINOR_FIELD_NUMBER: _ClassVar[int]
    MAX_PRICE_MINOR_FIELD_NUMBER: _ClassVar[int]
    ONLY_IN_STOCK_FIELD_NUMBER: _ClassVar[int]
    SORT_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    AFTER_FIELD_NUMBER: _ClassVar[int]
    category: str
    min_price_minor: int
    max_price_minor: int
    only_in_stock: bool
    sort: CatalogSort
    limit: int
    after: str
    def __init__(self, category: _Optional[str] = ..., min_price_minor: _Optional[int] = ..., max_price_minor: _Optional[int] = ..., only_in_stock: _Optional[bool] = ..., sort: _Optional[_Union[CatalogSort, str]] = ..., limit: _Optional[int] = ..., after: _Optional[str] = ...) -> None: ...

class GetProductCardRequest(_message.Message):
    __slots__ = ("product_id",)
    PRODUCT_ID_FIELD_NUMBER: _ClassVar[int]
    product_id: str
    def __init__(self, product_id: _Optional[str] = ...) -> None: ...

class SearchProductsRequest(_message.Message):
    __slots__ = ("query", "category", "min_price_minor", "max_price_minor", "sort", "limit", "after")
    QUERY_FIELD_NUMBER: _ClassVar[int]
    CATEGORY_FIELD_NUMBER: _ClassVar[int]
    MIN_PRICE_MINOR_FIELD_NUMBER: _ClassVar[int]
    MAX_PRICE_MINOR_FIELD_NUMBER: _ClassVar[int]
    SORT_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    AFTER_FIELD_NUMBER: _ClassVar[int]
    query: str
    category: str
    min_price_minor: int
    max_price_minor: int
    sort: SearchSort
    limit: int
    after: str
    def __init__(self, query: _Optional[str] = ..., category: _Optional[str] = ..., min_price_minor: _Optional[int] = ..., max_price_minor: _Optional[int] = ..., sort: _Optional[_Union[SearchSort, str]] = ..., limit: _Optional[int] = ..., after: _Optional[str] = ...) -> None: ...

class ProductSummary(_message.Message):
    __slots__ = ("product_id", "name", "category", "price", "image_url")
    PRODUCT_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    CATEGORY_FIELD_NUMBER: _ClassVar[int]
    PRICE_FIELD_NUMBER: _ClassVar[int]
    IMAGE_URL_FIELD_NUMBER: _ClassVar[int]
    product_id: str
    name: str
    category: str
    price: _money_pb2.Money
    image_url: str
    def __init__(self, product_id: _Optional[str] = ..., name: _Optional[str] = ..., category: _Optional[str] = ..., price: _Optional[_Union[_money_pb2.Money, _Mapping]] = ..., image_url: _Optional[str] = ...) -> None: ...

class CatalogItem(_message.Message):
    __slots__ = ("product", "in_stock")
    PRODUCT_FIELD_NUMBER: _ClassVar[int]
    IN_STOCK_FIELD_NUMBER: _ClassVar[int]
    product: ProductSummary
    in_stock: bool
    def __init__(self, product: _Optional[_Union[ProductSummary, _Mapping]] = ..., in_stock: _Optional[bool] = ...) -> None: ...

class ProductCard(_message.Message):
    __slots__ = ("item", "description")
    ITEM_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    item: CatalogItem
    description: str
    def __init__(self, item: _Optional[_Union[CatalogItem, _Mapping]] = ..., description: _Optional[str] = ...) -> None: ...

class ListProductCardsResponse(_message.Message):
    __slots__ = ("items", "next_cursor")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    NEXT_CURSOR_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[CatalogItem]
    next_cursor: str
    def __init__(self, items: _Optional[_Iterable[_Union[CatalogItem, _Mapping]]] = ..., next_cursor: _Optional[str] = ...) -> None: ...

class SearchProductsResponse(_message.Message):
    __slots__ = ("items", "next_cursor")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    NEXT_CURSOR_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[ProductSummary]
    next_cursor: str
    def __init__(self, items: _Optional[_Iterable[_Union[ProductSummary, _Mapping]]] = ..., next_cursor: _Optional[str] = ...) -> None: ...

class BatchGetCartProductsRequest(_message.Message):
    __slots__ = ("product_ids",)
    PRODUCT_IDS_FIELD_NUMBER: _ClassVar[int]
    product_ids: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, product_ids: _Optional[_Iterable[str]] = ...) -> None: ...

class CartProductSummary(_message.Message):
    __slots__ = ("product_id", "name", "image_url")
    PRODUCT_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    IMAGE_URL_FIELD_NUMBER: _ClassVar[int]
    product_id: str
    name: str
    image_url: str
    def __init__(self, product_id: _Optional[str] = ..., name: _Optional[str] = ..., image_url: _Optional[str] = ...) -> None: ...

class BatchGetCartProductsResponse(_message.Message):
    __slots__ = ("items",)
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[CartProductSummary]
    def __init__(self, items: _Optional[_Iterable[_Union[CartProductSummary, _Mapping]]] = ...) -> None: ...
