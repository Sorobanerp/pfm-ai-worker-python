from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class AccountHolderType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    ACCOUNT_HOLDER_TYPE_UNSPECIFIED: _ClassVar[AccountHolderType]
    ACCOUNT_HOLDER_TYPE_PF: _ClassVar[AccountHolderType]
    ACCOUNT_HOLDER_TYPE_PJ: _ClassVar[AccountHolderType]
ACCOUNT_HOLDER_TYPE_UNSPECIFIED: AccountHolderType
ACCOUNT_HOLDER_TYPE_PF: AccountHolderType
ACCOUNT_HOLDER_TYPE_PJ: AccountHolderType

class UserProfile(_message.Message):
    __slots__ = ("tenant_id", "owner_user_id", "holder_type", "document_hash", "display_name", "email", "plan", "status", "created_at", "updated_at")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_USER_ID_FIELD_NUMBER: _ClassVar[int]
    HOLDER_TYPE_FIELD_NUMBER: _ClassVar[int]
    DOCUMENT_HASH_FIELD_NUMBER: _ClassVar[int]
    DISPLAY_NAME_FIELD_NUMBER: _ClassVar[int]
    EMAIL_FIELD_NUMBER: _ClassVar[int]
    PLAN_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    owner_user_id: str
    holder_type: AccountHolderType
    document_hash: str
    display_name: str
    email: str
    plan: str
    status: str
    created_at: str
    updated_at: str
    def __init__(self, tenant_id: _Optional[str] = ..., owner_user_id: _Optional[str] = ..., holder_type: _Optional[_Union[AccountHolderType, str]] = ..., document_hash: _Optional[str] = ..., display_name: _Optional[str] = ..., email: _Optional[str] = ..., plan: _Optional[str] = ..., status: _Optional[str] = ..., created_at: _Optional[str] = ..., updated_at: _Optional[str] = ...) -> None: ...

class GetUserProfileRequest(_message.Message):
    __slots__ = ("tenant_id", "owner_user_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_USER_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    owner_user_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., owner_user_id: _Optional[str] = ...) -> None: ...

class GetUserProfileResponse(_message.Message):
    __slots__ = ("profile",)
    PROFILE_FIELD_NUMBER: _ClassVar[int]
    profile: UserProfile
    def __init__(self, profile: _Optional[_Union[UserProfile, _Mapping]] = ...) -> None: ...

class UpdateUserProfileRequest(_message.Message):
    __slots__ = ("tenant_id", "owner_user_id", "display_name", "holder_type")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_USER_ID_FIELD_NUMBER: _ClassVar[int]
    DISPLAY_NAME_FIELD_NUMBER: _ClassVar[int]
    HOLDER_TYPE_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    owner_user_id: str
    display_name: str
    holder_type: AccountHolderType
    def __init__(self, tenant_id: _Optional[str] = ..., owner_user_id: _Optional[str] = ..., display_name: _Optional[str] = ..., holder_type: _Optional[_Union[AccountHolderType, str]] = ...) -> None: ...

class UpdateUserProfileResponse(_message.Message):
    __slots__ = ("profile",)
    PROFILE_FIELD_NUMBER: _ClassVar[int]
    profile: UserProfile
    def __init__(self, profile: _Optional[_Union[UserProfile, _Mapping]] = ...) -> None: ...

class CategoryBudget(_message.Message):
    __slots__ = ("category_id", "category_name", "monthly_cap", "alert_threshold_percentage")
    CATEGORY_ID_FIELD_NUMBER: _ClassVar[int]
    CATEGORY_NAME_FIELD_NUMBER: _ClassVar[int]
    MONTHLY_CAP_FIELD_NUMBER: _ClassVar[int]
    ALERT_THRESHOLD_PERCENTAGE_FIELD_NUMBER: _ClassVar[int]
    category_id: str
    category_name: str
    monthly_cap: str
    alert_threshold_percentage: int
    def __init__(self, category_id: _Optional[str] = ..., category_name: _Optional[str] = ..., monthly_cap: _Optional[str] = ..., alert_threshold_percentage: _Optional[int] = ...) -> None: ...

class GetCategoryBudgetsRequest(_message.Message):
    __slots__ = ("tenant_id",)
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    def __init__(self, tenant_id: _Optional[str] = ...) -> None: ...

class GetCategoryBudgetsResponse(_message.Message):
    __slots__ = ("budgets",)
    BUDGETS_FIELD_NUMBER: _ClassVar[int]
    budgets: _containers.RepeatedCompositeFieldContainer[CategoryBudget]
    def __init__(self, budgets: _Optional[_Iterable[_Union[CategoryBudget, _Mapping]]] = ...) -> None: ...

class SetCategoryBudgetRequest(_message.Message):
    __slots__ = ("tenant_id", "category_id", "category_name", "monthly_cap", "alert_threshold_percentage")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    CATEGORY_ID_FIELD_NUMBER: _ClassVar[int]
    CATEGORY_NAME_FIELD_NUMBER: _ClassVar[int]
    MONTHLY_CAP_FIELD_NUMBER: _ClassVar[int]
    ALERT_THRESHOLD_PERCENTAGE_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    category_id: str
    category_name: str
    monthly_cap: str
    alert_threshold_percentage: int
    def __init__(self, tenant_id: _Optional[str] = ..., category_id: _Optional[str] = ..., category_name: _Optional[str] = ..., monthly_cap: _Optional[str] = ..., alert_threshold_percentage: _Optional[int] = ...) -> None: ...

class SetCategoryBudgetResponse(_message.Message):
    __slots__ = ("budget",)
    BUDGET_FIELD_NUMBER: _ClassVar[int]
    budget: CategoryBudget
    def __init__(self, budget: _Optional[_Union[CategoryBudget, _Mapping]] = ...) -> None: ...

class SetCardPdfPasswordRequest(_message.Message):
    __slots__ = ("tenant_id", "card_id", "password")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    CARD_ID_FIELD_NUMBER: _ClassVar[int]
    PASSWORD_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    card_id: str
    password: str
    def __init__(self, tenant_id: _Optional[str] = ..., card_id: _Optional[str] = ..., password: _Optional[str] = ...) -> None: ...

class SetCardPdfPasswordResponse(_message.Message):
    __slots__ = ("tenant_id", "card_id", "stored", "key_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    CARD_ID_FIELD_NUMBER: _ClassVar[int]
    STORED_FIELD_NUMBER: _ClassVar[int]
    KEY_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    card_id: str
    stored: bool
    key_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., card_id: _Optional[str] = ..., stored: _Optional[bool] = ..., key_id: _Optional[str] = ...) -> None: ...

class ExportUserDataRequest(_message.Message):
    __slots__ = ("tenant_id", "owner_user_id", "format")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_USER_ID_FIELD_NUMBER: _ClassVar[int]
    FORMAT_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    owner_user_id: str
    format: str
    def __init__(self, tenant_id: _Optional[str] = ..., owner_user_id: _Optional[str] = ..., format: _Optional[str] = ...) -> None: ...

class ExportUserDataResponse(_message.Message):
    __slots__ = ("tenant_id", "export_id", "download_url", "expires_at", "checksum_sha256")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    EXPORT_ID_FIELD_NUMBER: _ClassVar[int]
    DOWNLOAD_URL_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_FIELD_NUMBER: _ClassVar[int]
    CHECKSUM_SHA256_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    export_id: str
    download_url: str
    expires_at: str
    checksum_sha256: str
    def __init__(self, tenant_id: _Optional[str] = ..., export_id: _Optional[str] = ..., download_url: _Optional[str] = ..., expires_at: _Optional[str] = ..., checksum_sha256: _Optional[str] = ...) -> None: ...

class RequestCryptoShreddingRequest(_message.Message):
    __slots__ = ("tenant_id", "owner_user_id", "confirmation_phrase", "mfa_token")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_USER_ID_FIELD_NUMBER: _ClassVar[int]
    CONFIRMATION_PHRASE_FIELD_NUMBER: _ClassVar[int]
    MFA_TOKEN_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    owner_user_id: str
    confirmation_phrase: str
    mfa_token: str
    def __init__(self, tenant_id: _Optional[str] = ..., owner_user_id: _Optional[str] = ..., confirmation_phrase: _Optional[str] = ..., mfa_token: _Optional[str] = ...) -> None: ...

class RequestCryptoShreddingResponse(_message.Message):
    __slots__ = ("tenant_id", "request_id", "status", "destroyed_key_id", "shredded_at")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    DESTROYED_KEY_ID_FIELD_NUMBER: _ClassVar[int]
    SHREDDED_AT_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    request_id: str
    status: str
    destroyed_key_id: str
    shredded_at: str
    def __init__(self, tenant_id: _Optional[str] = ..., request_id: _Optional[str] = ..., status: _Optional[str] = ..., destroyed_key_id: _Optional[str] = ..., shredded_at: _Optional[str] = ...) -> None: ...
